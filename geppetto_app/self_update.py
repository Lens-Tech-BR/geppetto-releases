"""
Update dentro do app: baixa o pacote do update VERIFICADO, confere o SHA-256 assinado e o instala.

- Download em streaming para `~/.geppetto/updates/<versão>/` (`.part` + rename), limite de 1 GiB, no
  máximo 5 redirecionamentos (cada salto https/443/sem userinfo e com host na lista) e SHA-256 igual
  ao do evento verificado (`update.validate_update`).
- macOS: monta o DMG (somente leitura), copia o `.app` com `ditto` para ao lado do bundle atual
  (mesmo volume = rename atômico), valida bundle id/versão/`codesign` e desmonta. Quem troca os
  bundles é o `geppetto-helper apply-update` (`apply_staged_update`), iniciado DESANEXADO do app: ele
  espera o app sair, faz `rename` (com rollback), reabre o app e registra `updates/last.json`.
- Windows: confere Authenticode (se o app atual for assinado) e roda `Geppetto-Setup-<v>.exe` silencioso,
  fora do Job Object do app (`CREATE_BREAKAWAY_FROM_JOB`; o job do app já tem `BREAKAWAY_OK`, os CLIs
  não fazem breakaway). O Inno reabre o app com `/RELAUNCH=1`.
- Depois de lançar o aplicador o app sai pelo caminho normal de encerramento (`manager.request_exit`):
  as sessões são persistidas em `workspaces.json` e voltam a ser retomadas depois do reinício.

Sem as condições de `install_capability` a interface cai no link manual de download.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from . import __version__, paths, update
from .proc import popen_hidden, run_hidden
from .secure_fs import ensure_private_dir, write_private_text

logger = logging.getLogger(__name__)

MAX_DOWNLOAD_BYTES = 1024 * 1024 * 1024  # 1 GiB
MAX_REDIRECTS = 5
PROGRESS_INTERVAL = 0.25
APPLY_WAIT_SECONDS = 120.0
EXIT_DELAY = 1.0  # o app responde ao HTTP e sai logo depois
CHUNK = 256 * 1024

# Flags do Win32 (valores fixos para os testes rodarem fora do Windows).
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
DETACHED_PROCESS = 0x00000008

# Hosts de CDN para onde os releases do GitHub redirecionam (só como saltos de redirecionamento).
REDIRECT_CDN_HOSTS = frozenset({
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "github-releases.githubusercontent.com",
})

ERROR_CODES = ("network", "too_large", "bad_redirect", "checksum_mismatch", "bad_package",
               "not_writable", "apply_failed", "cancelled")
REASONS = ("dev_mode", "unverified", "platform", "unsupported_package", "not_writable", "translocated")


class UpdateError(Exception):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


class UpdateConflict(Exception):
    """Operação inválida para o estado atual (a rota responde 409)."""


# ------------------------------------------------------------------ caminhos
def updates_dir() -> Path:
    return ensure_private_dir(paths.home_dir() / "updates")


def current_bundle(exe: Path | None = None) -> Path | None:
    """`Geppetto.app` que contém o executável (`…/X.app/Contents/MacOS/Geppetto`); None se não for bundle."""
    exe = Path(exe or sys.executable)
    for parent in exe.parents:
        if parent.suffix == ".app":
            return parent
    return None


def _read_only_volume(path: Path) -> bool:
    try:
        return bool(os.statvfs(path).f_flag & getattr(os, "ST_RDONLY", 1))
    except (OSError, AttributeError):
        return False


def install_capability(event: dict[str, Any] | None, *, frozen: bool | None = None,
                       platform: str | None = None, exe: Path | None = None) -> tuple[bool, str | None]:
    """(`can_install_in_app`, `reason`). `reason` fica em REASONS quando não dá para instalar no app."""
    frozen = paths.is_frozen() if frozen is None else frozen
    platform = platform or sys.platform
    exe = Path(exe or sys.executable)
    if not frozen:
        return False, "dev_mode"
    if not event:
        return False, None  # sem update não há motivo a mostrar
    if event.get("verified") is not True:
        return False, "unverified"
    if platform not in ("darwin", "win32"):
        return False, "platform"
    suffix = ".dmg" if platform == "darwin" else ".exe"
    if not urlsplit(str(event.get("download_url") or "")).path.lower().endswith(suffix):
        return False, "unsupported_package"
    if platform == "darwin":
        bundle = current_bundle(exe)
        if bundle is None:
            return False, "unsupported_package"
        if "/AppTranslocation/" in str(bundle):
            return False, "translocated"
        if (not os.access(bundle.parent, os.W_OK) or not os.access(bundle, os.W_OK)
                or _read_only_volume(bundle.parent)):
            return False, "not_writable"
    else:
        if not os.access(exe.parent, os.W_OK):
            return False, "not_writable"
    return True, None


def redirect_hosts() -> set[str]:
    """Hosts aceitos em cada salto: os de `update._allowed_download_url` + CDNs dos releases do GitHub."""
    hosts = set(REDIRECT_CDN_HOSTS)
    hosts.add((urlsplit(update.GITHUB_RELEASES).hostname or "").lower())
    try:
        from . import licensing
        hosts.add((urlsplit(licensing.api_base()).hostname or "").lower().rstrip("."))
    except Exception:
        pass
    hosts.discard("")
    return hosts


def _hop_ok(url: str, first: bool, hosts: set[str]) -> bool:
    if first:
        return update._allowed_download_url(url)
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    if parts.scheme != "https" or parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return False
    if port not in (None, 443):
        return False
    return (parts.hostname or "").lower().rstrip(".") in hosts


def _safe_filename(url: str, version: str) -> str:
    name = os.path.basename(urlsplit(url).path)
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,120}", name or ""):
        return name
    return f"Geppetto-{version}" + (".dmg" if sys.platform == "darwin" else ".exe")


def _is_inside(child: Path, base: Path) -> bool:
    try:
        return child.resolve().is_relative_to(base.resolve())
    except OSError:
        return False


# ------------------------------------------------------------------ download
async def download_file(
    client: httpx.AsyncClient, url: str, dest: Path, sha256: str, *,
    progress: Callable[[int, int | None], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    max_bytes: int = MAX_DOWNLOAD_BYTES,
) -> Path:
    """Baixa `url` para `dest` (via `dest.part`). Levanta UpdateError; o `.part` nunca fica para trás."""
    hosts = redirect_hosts()
    part = dest.with_name(dest.name + ".part")
    ensure_private_dir(dest.parent)
    current = url
    try:
        for hop in range(MAX_REDIRECTS + 1):
            if not _hop_ok(current, hop == 0, hosts):
                raise UpdateError("bad_redirect" if hop else "network", "url fora da lista permitida")
            try:
                async with client.stream("GET", current, follow_redirects=False) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308):
                        location = resp.headers.get("location")
                        if not location:
                            raise UpdateError("network", "redirecionamento sem destino")
                        if hop >= MAX_REDIRECTS:
                            raise UpdateError("bad_redirect", "redirecionamentos demais")
                        current = urljoin(current, location)
                        continue
                    if resp.status_code != 200:
                        raise UpdateError("network", f"status {resp.status_code}")
                    total: int | None = None
                    try:
                        total = int(resp.headers["content-length"])
                    except (KeyError, ValueError):
                        pass
                    if total is not None and total > max_bytes:
                        raise UpdateError("too_large")
                    digest = hashlib.sha256()
                    received = 0
                    with open(part, "wb") as fh:
                        if sys.platform != "win32":
                            os.fchmod(fh.fileno(), 0o600)
                        async for chunk in resp.aiter_bytes(CHUNK):
                            if is_cancelled and is_cancelled():
                                raise UpdateError("cancelled")
                            received += len(chunk)
                            if received > max_bytes:
                                raise UpdateError("too_large")
                            digest.update(chunk)
                            fh.write(chunk)
                            if progress:
                                progress(received, total)
                    if is_cancelled and is_cancelled():
                        raise UpdateError("cancelled")
                    if digest.hexdigest() != sha256.lower():
                        raise UpdateError("checksum_mismatch")
                    os.replace(part, dest)
                    return dest
            except httpx.HTTPError as exc:
                raise UpdateError("network", type(exc).__name__) from exc
            except OSError as exc:
                raise UpdateError("not_writable", type(exc).__name__) from exc
        raise UpdateError("bad_redirect", "redirecionamentos demais")
    except BaseException:
        part.unlink(missing_ok=True)
        raise


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


# ------------------------------------------------------------------ macOS: preparação
def _plist(app: Path) -> dict[str, Any]:
    with open(app / "Contents" / "Info.plist", "rb") as fh:
        data = plistlib.load(fh)
    return data if isinstance(data, dict) else {}


def bundle_version(info: dict[str, Any]) -> str:
    """Versão completa do app (`GeppettoVersion`, com sufixo beta); `CFBundleShortVersionString` é só numérica."""
    return str(info.get("GeppettoVersion") or info.get("CFBundleShortVersionString") or "")


def staged_path(bundle: Path, version: str) -> Path:
    return bundle.parent / f".{bundle.name}.update-{version}"


def prepare_macos(dmg: Path, version: str, bundle: Path, *, current_version: str | None = None,
                  current_bundle_id: str | None = None) -> Path:
    """DMG -> `.app` validado ao lado do bundle atual. Levanta UpdateError (`bad_package`/`not_writable`)."""
    current_version = current_version or __version__
    staged = staged_path(bundle, version)
    mount = Path(tempfile.mkdtemp(prefix="mnt-", dir=updates_dir()))
    attached = False
    try:
        res = run_hidden(
            ["hdiutil", "attach", "-nobrowse", "-readonly", "-noautoopen", "-mountpoint", str(mount), str(dmg)],
            capture_output=True, timeout=180, stdin=subprocess.DEVNULL)
        if res.returncode != 0:
            raise UpdateError("bad_package", "hdiutil attach")
        attached = True
        apps = [p for p in mount.iterdir() if p.suffix == ".app" and p.is_dir() and not p.is_symlink()]
        if len(apps) != 1:
            raise UpdateError("bad_package", "o DMG precisa ter exatamente um .app na raiz")
        if staged.exists():
            shutil.rmtree(staged, ignore_errors=True)
        try:
            res = run_hidden(["ditto", str(apps[0]), str(staged)], capture_output=True, timeout=600,
                             stdin=subprocess.DEVNULL)
        except OSError as exc:
            raise UpdateError("not_writable", type(exc).__name__) from exc
        if res.returncode != 0:
            err = (res.stderr or b"").decode("utf-8", "replace") if isinstance(res.stderr, bytes) else str(res.stderr)
            raise UpdateError("not_writable" if "ermission" in err or "read-only" in err else "bad_package", "ditto")
    finally:
        if attached:
            res = run_hidden(["hdiutil", "detach", str(mount)], capture_output=True, timeout=60,
                             stdin=subprocess.DEVNULL)
            if res.returncode != 0:
                run_hidden(["hdiutil", "detach", "-force", str(mount)], capture_output=True, timeout=60,
                           stdin=subprocess.DEVNULL)
        try:
            mount.rmdir()
        except OSError:
            pass
    try:
        res = run_hidden(["codesign", "--verify", "--deep", "--strict", str(staged)], capture_output=True,
                         timeout=300, stdin=subprocess.DEVNULL)
        if res.returncode != 0:
            raise UpdateError("bad_package", "codesign")
        try:
            info = _plist(staged)
            if current_bundle_id is None:
                current_bundle_id = _plist(bundle).get("CFBundleIdentifier")
        except (OSError, plistlib.InvalidFileException, ValueError) as exc:
            raise UpdateError("bad_package", "Info.plist") from exc
        if info.get("CFBundleIdentifier") != current_bundle_id:
            raise UpdateError("bad_package", "bundle id diferente")
        new_version = bundle_version(info)
        if new_version != version or not update.is_newer(new_version, current_version):
            raise UpdateError("bad_package", "versão do pacote não confere")
        run_hidden(["xattr", "-dr", "com.apple.quarantine", str(staged)], capture_output=True, timeout=120,
                   stdin=subprocess.DEVNULL)
    except BaseException:
        shutil.rmtree(staged, ignore_errors=True)
        raise
    return staged


# ------------------------------------------------------------------ macOS: aplicação (auxiliar desanexado)
def last_path() -> Path:
    return updates_dir() / "last.json"


def _write_last(from_v: str | None, to_v: str | None, ok: bool, error: str | None) -> None:
    try:
        write_private_text(last_path(), json.dumps(
            {"from": from_v, "to": to_v, "ok": ok, "error": error, "at": int(time.time())}))
    except OSError:
        logger.warning("não foi possível gravar updates/last.json")


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _version_of(app: Path) -> str | None:
    try:
        return bundle_version(_plist(app)) or None
    except Exception:
        return None


def apply_staged_update(pid: int, staged: Path, target: Path, relaunch: bool = True, *,
                        wait_seconds: float = APPLY_WAIT_SECONDS, poll: float = 0.2,
                        pid_alive: Callable[[int], bool] = _pid_alive,
                        opener: Callable[[Path], None] | None = None,
                        now: Callable[[], float] = time.time) -> int:
    """Troca `target` por `staged` depois que o PID sair. 0 = ok; 1 = falhou (alvo intacto ou revertido)."""
    staged, target = Path(staged), Path(target)
    from_v, to_v = _version_of(target), _version_of(staged)
    deadline = time.monotonic() + wait_seconds
    while pid_alive(pid):
        if time.monotonic() >= deadline:
            shutil.rmtree(staged, ignore_errors=True)
            _write_last(from_v, to_v, False, "apply_failed")
            return 1
        time.sleep(poll)
    old = target.with_name(f".{target.name}.old-{int(now())}")
    try:
        os.rename(target, old)
    except OSError:
        shutil.rmtree(staged, ignore_errors=True)
        _write_last(from_v, to_v, False, "apply_failed")
        return 1
    try:
        os.rename(staged, target)
    except OSError:
        try:
            os.rename(old, target)  # rollback
        except OSError:
            logger.error("rollback do update falhou: %s", old)
        shutil.rmtree(staged, ignore_errors=True)
        _write_last(from_v, to_v, False, "apply_failed")
        return 1
    _write_last(from_v, to_v, True, None)  # antes de reabrir: o app novo já encontra o resultado
    if relaunch:
        try:
            (opener or _open_app)(target)
        except Exception:
            logger.warning("não foi possível reabrir o app")
    shutil.rmtree(old, ignore_errors=True)
    return 0


def _open_app(target: Path) -> None:
    popen_hidden(["open", str(target)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                 stderr=subprocess.DEVNULL, start_new_session=True)


def run_apply_update_cli(args: list[str]) -> int:
    """`geppetto-helper apply-update --pid N --staged P --target P [--no-relaunch]`."""
    opts: dict[str, str] = {}
    relaunch = True
    it = iter(args)
    for arg in it:
        if arg == "--no-relaunch":
            relaunch = False
        elif arg in ("--pid", "--staged", "--target"):
            opts[arg] = next(it, "")
        else:
            sys.stderr.write(f"argumento desconhecido: {arg}\n")
            return 2
    if not opts.get("--pid", "").isdigit() or not opts.get("--staged") or not opts.get("--target"):
        sys.stderr.write("uso: geppetto-helper apply-update --pid <pid> --staged <path> --target <bundle> [--no-relaunch]\n")
        return 2
    return apply_staged_update(int(opts["--pid"]), Path(opts["--staged"]), Path(opts["--target"]), relaunch)


def launch_applier_macos(staged: Path, target: Path, *, relaunch: bool = True) -> subprocess.Popen:
    """Inicia o auxiliar numa sessão nova (fora do grupo de processos do app).

    O auxiliar vive DENTRO do bundle que será renomeado. Em POSIX o processo segue rodando (o inode
    não muda no rename) e `apply-update` já tem todos os módulos importados antes de esperar o app
    sair; por isso não há cópia do executável (um onedir do PyInstaller não roda fora da sua pasta).
    """
    argv = [*paths.helper_argv(), "apply-update", "--pid", str(os.getpid()),
            "--staged", str(staged), "--target", str(target)]
    if not relaunch:
        argv.append("--no-relaunch")
    env = {**os.environ, **paths.helper_env()}
    return popen_hidden(argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)


# ------------------------------------------------------------------ Windows
def authenticode(path: Path) -> tuple[str, str] | None:
    """(Status, Subject) da assinatura Authenticode; None se não deu para consultar."""
    script = ("$s = Get-AuthenticodeSignature -LiteralPath $env:GEPPETTO_SIG_PATH; "
              "[pscustomobject]@{Status=[string]$s.Status; Subject=[string]$s.SignerCertificate.Subject} "
              "| ConvertTo-Json -Compress")
    try:
        res = run_hidden(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                          "-Command", script],
                         capture_output=True, timeout=60, stdin=subprocess.DEVNULL, text=True,
                         env={**os.environ, "GEPPETTO_SIG_PATH": str(path)})
        data = json.loads(res.stdout or "{}")
        return str(data.get("Status") or ""), str(data.get("Subject") or "")
    except Exception:
        return None


def verify_windows_installer(installer: Path, current_exe: Path | None = None) -> None:
    """Se o Geppetto.exe atual tem assinatura válida, o instalador precisa ter uma válida e do mesmo Subject."""
    cur = authenticode(Path(current_exe or sys.executable))
    if cur is None or cur[0] != "Valid":
        return  # app atual não assinado: vale só o SHA-256
    new = authenticode(installer)
    if new is None or new[0] != "Valid" or new[1] != cur[1]:
        raise UpdateError("bad_package", "assinatura do instalador não confere")


def installer_argv(installer: Path, log: Path) -> list[str]:
    return [str(installer), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS",
            "/RELAUNCH=1", f"/LOG={log}"]


def launch_installer_windows(installer: Path) -> subprocess.Popen:
    """Instalador silencioso DESANEXADO e fora do Job Object do app (que mata a árvore ao sair)."""
    argv = installer_argv(installer, installer.parent / "install.log")
    base = DETACHED_PROCESS
    common: dict[str, Any] = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, close_fds=True)
    try:
        return popen_hidden(argv, creationflags=base | CREATE_BREAKAWAY_FROM_JOB, **common)
    except OSError:
        # app dentro de um job externo sem BREAKAWAY_OK: segue sem breakaway (o instalador ainda
        # fecha o app pelo Restart Manager; só não sobrevive a um kill do job).
        return popen_hidden(argv, creationflags=base, **common)


# ------------------------------------------------------------------ resultado do último update
def stale_staged(bundle: Path) -> list[Path]:
    prefix = f".{bundle.name}."
    try:
        return [p for p in bundle.parent.iterdir()
                if p.name.startswith(prefix) and (".update-" in p.name or ".old-" in p.name)]
    except OSError:
        return []


def consume_last_result(manager: Any) -> None:
    """No boot: avisa o resultado de `updates/last.json`, apaga o arquivo e limpa `updates/`."""
    try:
        root = paths.home_dir() / "updates"
        if not root.is_dir():
            return
        last = root / "last.json"
        data: dict[str, Any] | None = None
        if last.is_file() and not last.is_symlink():
            try:
                loaded = json.loads(last.read_text(encoding="utf-8"))
                data = loaded if isinstance(loaded, dict) else None
            except (OSError, ValueError):
                data = None
        if data is not None:
            to_v = str(data.get("to") or "?")
            if data.get("ok"):
                text = manager._t(f"Geppetto atualizado para v{to_v}", f"Geppetto updated to v{to_v}")
                level = "info"
            else:
                code = str(data.get("error") or "apply_failed")
                text = manager._t(f"A atualização para v{to_v} falhou ({code})",
                                  f"The update to v{to_v} failed ({code})")
                level = "error"
            manager.pending_notices.append({"type": "notice", "level": level, "text": text})
        for entry in list(root.iterdir()):
            if entry.is_symlink() or (entry.is_file() and _is_inside(entry, root)):
                entry.unlink(missing_ok=True)
            elif entry.is_dir() and _is_inside(entry, root):
                shutil.rmtree(entry, ignore_errors=True)
        bundle = current_bundle() if (paths.is_frozen() and sys.platform == "darwin") else None
        if bundle is not None:
            for extra in stale_staged(bundle):
                shutil.rmtree(extra, ignore_errors=True)
    except Exception as exc:  # nunca derruba o boot
        logger.debug("limpeza de updates falhou: %s", type(exc).__name__)


# ------------------------------------------------------------------ máquina de estados
ClientFactory = Callable[[], httpx.AsyncClient]


def _default_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=httpx.Timeout(30.0, read=60.0), follow_redirects=False,
                             headers={"User-Agent": f"Geppetto/{__version__}", "Accept-Encoding": "identity"})


class SelfUpdater:
    """Estado do update in-app (um por Manager). Todas as chamadas rodam no event loop do servidor."""

    def __init__(self, manager: Any, *, client_factory: ClientFactory | None = None,
                 launcher: Callable[[Path | None, Path | None], None] | None = None) -> None:
        self.manager = manager
        self.client_factory = client_factory or _default_client
        self.launcher = launcher  # teste: substitui o lançamento do aplicador/instalador
        self.state = "idle"
        self.version: str | None = None
        self.received = 0
        self.total: int | None = None
        self.error: str | None = None
        self._task: asyncio.Task | None = None
        self._cancel = False
        self._file: Path | None = None  # DMG/EXE baixado
        self._staged: Path | None = None  # macOS: .app pronto
        self._last_emit = 0.0

    # --- consulta
    def capability(self, event: dict[str, Any] | None) -> tuple[bool, str | None]:
        return install_capability(event)

    def running_agents(self) -> int:
        from .manager import ACTIVE
        return sum(1 for a in self.manager.agents.values() if a.status in ACTIVE)

    def state_dict(self) -> dict[str, Any]:
        can, reason = self.capability(self.manager.latest_update)
        return {
            "state": self.state, "version": self.version, "received": self.received, "total": self.total,
            "error": {"code": self.error} if self.error else None,
            "can_install_in_app": can, "reason": reason, "running_agents": self.running_agents(),
        }

    def emit_state(self) -> None:
        """Reemite `update_progress` com a capacidade atual (o update pode chegar depois da UI)."""
        self._emit()

    def _emit(self, force: bool = True) -> None:
        now = time.monotonic()
        if not force and now - self._last_emit < PROGRESS_INTERVAL:
            return
        self._last_emit = now
        self.manager.broadcast({"type": "update_progress", **self.state_dict()})

    # --- eventos de update
    def enrich(self, event: dict[str, Any]) -> dict[str, Any]:
        """Acrescenta `can_install_in_app`/`reason` ao evento `update_available` e zera estado de versão antiga."""
        can, reason = self.capability(event)
        event["can_install_in_app"], event["reason"] = can, reason
        if self.version and event.get("version") != self.version and self.state != "installing":
            self._reset_for_new_version()
        return event

    def _reset_for_new_version(self) -> None:
        if self._task and not self._task.done():
            self._cancel = True
            self._task.cancel()
        self._cleanup_files()
        self._set_idle()
        self._emit()

    # --- ações
    async def start_download(self) -> dict[str, Any]:
        event = self.manager.latest_update
        can, reason = self.capability(event)
        if not event or not can:
            raise UpdateConflict(reason or "no_update")
        version = str(event["version"])
        if self.state in ("downloading", "verifying", "ready", "installing") and self.version == version:
            return self.state_dict()
        if self.state != "idle":
            self._cleanup_files()
        self._set_idle()
        self.version = version
        self.state = "downloading"
        self._cancel = False
        self._task = asyncio.create_task(self._run_download(dict(event)))
        self._emit()
        return self.state_dict()

    async def cancel(self) -> dict[str, Any]:
        if self.state == "installing":
            raise UpdateConflict("installing")
        self._cancel = True
        task = self._task
        if task and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        self._cleanup_files()
        self._set_idle()
        self._emit()
        return self.state_dict()

    async def install(self, confirm: Any) -> dict[str, Any]:
        if confirm is not True or self.state != "ready":
            raise UpdateConflict("not_ready")
        self.state = "installing"
        self._emit()
        try:
            await asyncio.to_thread(self._launch)
        except UpdateError as exc:
            self._fail(exc.code)
            return self.state_dict()
        except Exception:
            logger.exception("falha ao lançar o aplicador de update")
            self._fail("apply_failed")
            return self.state_dict()
        request_exit = getattr(self.manager, "request_exit", None)
        if request_exit:
            asyncio.get_running_loop().call_later(EXIT_DELAY, request_exit)
        return self.state_dict()

    # --- internos
    def _set_idle(self) -> None:
        self.state, self.version, self.received, self.total, self.error = "idle", None, 0, None, None
        self._file = self._staged = None

    def _fail(self, code: str) -> None:
        self._cleanup_files()
        self.state, self.error = "error", code
        self._file = self._staged = None
        self._emit()

    def _cleanup_files(self) -> None:
        try:
            if self.version:
                folder = updates_dir() / self.version
                if folder.is_dir() and _is_inside(folder, updates_dir()):
                    shutil.rmtree(folder, ignore_errors=True)
            if self._staged is not None:
                shutil.rmtree(self._staged, ignore_errors=True)
        except Exception:
            pass

    def _progress(self, received: int, total: int | None) -> None:
        self.received, self.total = received, total
        self._emit(force=False)

    async def _run_download(self, event: dict[str, Any]) -> None:
        version = event["version"]
        try:
            folder = ensure_private_dir(updates_dir() / version)
            dest = folder / _safe_filename(event["download_url"], version)
            async with self.client_factory() as client:
                await download_file(client, event["download_url"], dest, event["sha256"],
                                    progress=self._progress, is_cancelled=lambda: self._cancel)
            self._file = dest
            self.state = "verifying"
            self._emit()
            await asyncio.to_thread(self._prepare, dest, version)
            if self._cancel:
                raise UpdateError("cancelled")
            self.state = "ready"
            self._emit()
        except asyncio.CancelledError:
            raise
        except UpdateError as exc:
            if exc.code == "cancelled":
                return  # `cancel()` volta a idle
            self._fail(exc.code)
        except Exception as exc:
            logger.warning("update: falha inesperada (%s)", type(exc).__name__)
            self._fail("network")

    def _prepare(self, dest: Path, version: str) -> None:
        if sys.platform == "darwin":
            bundle = current_bundle()
            if bundle is None:
                raise UpdateError("bad_package", "sem bundle")
            self._staged = prepare_macos(dest, version, bundle)
        elif sys.platform == "win32":
            verify_windows_installer(dest)

    def _launch(self) -> None:
        if self.launcher is not None:
            self.launcher(self._file, self._staged)
            return
        event = self.manager.latest_update or {}
        if sys.platform == "darwin":
            bundle = current_bundle()
            if bundle is None or self._staged is None or not self._staged.exists():
                raise UpdateError("apply_failed", "pacote preparado sumiu")
            launch_applier_macos(self._staged, bundle)
        elif sys.platform == "win32":
            if self._file is None or not self._file.is_file() or sha256_file(self._file) != str(event.get("sha256", "")).lower():
                raise UpdateError("checksum_mismatch")
            launch_installer_windows(self._file)
        else:
            raise UpdateError("apply_failed", "plataforma")

