"""
Pseudo-terminal real para cada CLI de IA: ConPTY (pywinpty) no Windows, PTY POSIX (ptyprocess) no
macOS/Linux — as duas bibliotecas expõem a mesma API (spawn/read/write/setwinsize/isalive/wait).

O processo do CLI roda exatamente como rodaria num terminal — TUI completa, cores, entrada do
teclado. Uma thread por terminal faz a leitura bloqueante e entrega a saída ao loop asyncio por
callback; nada aqui conhece agentes ou workspaces. No Windows só o backend ConPTY é usado: o
winpty-agent.exe (backend WinPTY legado, sem assinatura) não é empacotado.
"""

import codecs
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from typing import Any, Protocol

from . import winconsole, winjob
from .proc import run_hidden, shim_argv

log = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"

OutputCallback = Callable[[str], None]
ExitCallback = Callable[[int | None], None]


class Terminal(Protocol):
    pid: int | None

    def write(self, data: str) -> None: ...
    def resize(self, rows: int, cols: int) -> None: ...
    def kill(self) -> None: ...


def wrap_for_windows(path: str, args: list[str]) -> list[str]:
    """ConPTY não executa .cmd/.bat diretamente (shims do npm): passa pelo cmd.exe."""
    return shim_argv(path, args)


def _registry_env_names() -> set[str]:
    """Variáveis que o usuário definiu de propósito no Windows (usuário + máquina), em maiúsculas."""
    names: set[str] = set()
    try:
        import winreg
    except ImportError:
        return names
    keys = [
        (winreg.HKEY_CURRENT_USER, r"Environment"),
        (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
    ]
    for root, path in keys:
        try:
            with winreg.OpenKey(root, path) as key:
                i = 0
                while True:
                    try:
                        names.add(winreg.EnumValue(key, i)[0].upper())
                    except OSError:
                        break
                    i += 1
        except OSError:
            continue
    return names


def _registry_value(root: Any, path: str, name: str) -> str:
    try:
        import winreg

        with winreg.OpenKey(root, path) as key:
            value, kind = winreg.QueryValueEx(key, name)
            return os.path.expandvars(value) if kind == winreg.REG_EXPAND_SZ else str(value)
    except (ImportError, OSError):
        return ""


def merge_path(entries: list[str], fold_case: bool) -> list[str]:
    """Entradas de PATH sem vazias nem duplicatas (barra final ignorada), na ordem dada."""
    seen: set[str] = set()
    parts: list[str] = []
    for entry in entries:
        entry = entry.strip()
        key = entry.rstrip("\\/") or entry
        key = key.lower() if fold_case else key
        if entry and key not in seen:
            seen.add(key)
            parts.append(entry)
    return parts


# ------------------------------------------------------------ ambiente do shell de login (POSIX)
_ENV_MARK = b"__GEPPETTO_ENV__"
# O marcador é montado pelo printf: o texto literal dele não aparece no próprio comando.
_ENV_PROBE = "printf '__GEPPETTO_%s__' ENV; env -0; printf '__GEPPETTO_%s__' ENV"
_VOLATILE_ENV = {"PWD", "OLDPWD", "SHLVL", "_"}
_KNOWN_BIN_DIRS = ("/opt/homebrew/bin", "/usr/local/bin", "~/.local/bin")
_login_env: dict[str, str] | None = None
_login_env_lock = threading.Lock()


def parse_env_dump(output: bytes) -> dict[str, str]:
    """
    Variáveis de um `env -0` entre dois marcadores. O que o ~/.zshrc imprimir antes (banners,
    avisos) ou depois (zlogout) fica fora dos marcadores e é ignorado.
    """
    start = output.find(_ENV_MARK)
    end = output.rfind(_ENV_MARK)
    if start < 0 or end <= start:
        return {}
    env: dict[str, str] = {}
    for item in output[start + len(_ENV_MARK):end].split(b"\0"):
        key, sep, value = item.decode("utf-8", "replace").partition("=")
        if sep and key:
            env[key] = value
    return env


def login_shell_env() -> dict[str, str]:
    """
    Ambiente do shell de login interativo do usuário (POSIX), lido uma vez e cacheado.

    Um .app aberto pelo Finder/Dock herda só PATH=/usr/bin:/bin:/usr/sbin:/sbin, sem LANG e sem o
    que o ~/.zshrc define: claude (~/.local/bin), node do Homebrew/nvm etc. ficariam invisíveis.
    Falha ou timeout → {} (com log); nunca derruba o app. No Windows, sempre {}.
    """
    global _login_env
    if IS_WINDOWS:
        return {}
    with _login_env_lock:
        if _login_env is None:
            shell = os.environ.get("SHELL") or "/bin/zsh"
            # Sem marcadores de uma sessão Claude pai: o que vier com CLAUDE* foi definido no rc.
            env = {k: v for k, v in os.environ.items() if not k.upper().startswith("CLAUDE")}
            try:
                proc = run_hidden(
                    [shell, "-l", "-i", "-c", _ENV_PROBE], stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, timeout=10, check=False,
                )
                _login_env = parse_env_dump(proc.stdout)
                if not _login_env:
                    log.warning("Ambiente do shell de login vazio (%s, código %s)", shell, proc.returncode)
            except (OSError, subprocess.TimeoutExpired) as exc:
                log.warning("Não foi possível ler o ambiente do shell de login (%s): %s", shell, exc)
                _login_env = {}
        return dict(_login_env)


def fresh_path() -> str:
    """PATH atual para achar e rodar os CLIs (Windows: registro; macOS/Linux: shell de login)."""
    if IS_WINDOWS:
        return _windows_fresh_path()
    known = [d for d in map(os.path.expanduser, _KNOWN_BIN_DIRS) if os.path.isdir(d)]
    login = login_shell_env().get("PATH", "").split(":")
    return ":".join(merge_path([*login, *os.environ.get("PATH", "").split(":"), *known], fold_case=False))


def _windows_fresh_path() -> str:
    """
    PATH atual do Windows (máquina + usuário, lido do registro) somado ao herdado.

    Um processo só recebe o PATH que existia quando o *pai* foi iniciado: CLIs instalados depois
    (ex.: claude em ~/.local/bin, agy em %LOCALAPPDATA%/agy/bin) ficariam invisíveis até reiniciar
    a sessão do Windows. Lendo o registro, o app os encontra na hora.
    """
    inherited = os.environ.get("PATH", "")
    try:
        import winreg
    except ImportError:
        return inherited
    machine = _registry_value(
        winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment", "Path"
    )
    user = _registry_value(winreg.HKEY_CURRENT_USER, r"Environment", "Path")
    entries = (inherited + os.pathsep + machine + os.pathsep + user).split(os.pathsep)
    appdata = os.environ.get("APPDATA")
    if appdata:
        npm = os.path.join(appdata, "npm")
        if os.path.isdir(npm):
            entries.append(npm)
    return os.pathsep.join(merge_path(entries, fold_case=True))


def inherited_session_markers(environ: dict[str, str], persistent: set[str]) -> list[str]:
    """
    Marcadores de uma sessão Claude Code *pai* (CLAUDECODE, CLAUDE_CODE_CHILD_SESSION,
    CLAUDE_CODE_SESSION_ID…), herdados quando o app é aberto de dentro de outra sessão. Nos agentes
    eles desligam o transcript (quebra o --resume) e confundem o CLI. Variáveis CLAUDE* que o
    usuário definiu de propósito (registro no Windows, shell de login no macOS/Linux) ficam.
    """
    return [k for k in environ if k.upper().startswith("CLAUDE") and k.upper() not in persistent]


def build_env(extra: dict[str, str | None]) -> dict[str, str]:
    """
    Ambiente herdado (sem marcadores de sessão pai) + extras; valor None remove a variável. Fora do
    Windows, completa com o ambiente do shell de login e garante um locale UTF-8.
    """
    env = dict(os.environ)
    login = login_shell_env()
    persistent = _registry_env_names() if IS_WINDOWS else {k.upper() for k in login}
    for key in inherited_session_markers(env, persistent):
        env.pop(key, None)
    for key, value in login.items():  # vazio no Windows
        if key not in _VOLATILE_ENV:
            env.setdefault(key, value)
    if not IS_WINDOWS and not any(env.get(k) for k in ("LANG", "LC_ALL", "LC_CTYPE")):
        env["LANG"] = "en_US.UTF-8"
    env["PATH"] = fresh_path()  # os CLIs também precisam achar as próprias dependências (node, git…)
    env.update({"TERM": "xterm-256color", "COLORTERM": "truecolor"})
    for key, value in extra.items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    return env


class PtyTerminal:
    """Um processo dentro de um ConPTY (Windows) ou de um PTY POSIX (macOS/Linux)."""

    def __init__(
        self,
        argv: list[str],
        cwd: str,
        env: dict[str, str],
        rows: int,
        cols: int,
        on_output: OutputCallback,
        on_exit: ExitCallback,
    ):
        self._job: winjob.Job | None = None
        # waitpid só numa thread por vez: a de leitura (wait) e a do kill POSIX (close) colheriam o
        # mesmo filho, e a perdedora levaria ECHILD (código de saída perdido).
        self._reap_lock = threading.Lock()
        if IS_WINDOWS:
            self._spawn_windows(argv, cwd, env, rows, cols)
        else:
            from ptyprocess import PtyProcessUnicode  # import tardio: só existe fora do Windows

            self._proc = PtyProcessUnicode.spawn(argv, cwd=cwd, env=env, dimensions=(rows, cols))
            # O decoder padrão é 'strict': um byte inválido derrubaria a thread de leitura.
            self._proc.decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
            self.pid = self._proc.pid  # líder de sessão (pty.fork faz setsid): pgid == pid
        self._on_output = on_output
        self._on_exit = on_exit
        self._write_lock = threading.Lock()
        self._thread = threading.Thread(target=self._read_loop, name=f"pty-{self.pid}", daemon=True)
        self._thread.start()

    def _spawn_windows(self, argv: list[str], cwd: str, env: dict[str, str], rows: int, cols: int) -> None:
        from winpty import Backend, PtyProcess  # import tardio: os testes usam um terminal falso

        # O FreeConsole do pywinpty ao fechar um terminal pode ter desanexado o app do console oculto:
        # sem console, o AllocConsole deste spawn abriria (e piscaria) uma janela.
        winconsole.hide_console()

        # Backend.ConPTY == 0 e o pywinpty faz `backend or os.environ[...]`: o int 0 viraria o modo
        # automático (que pode cair no WinPTY). A string "0" é truthy, força o ConPTY e ignora
        # PYWINPTY_BACKEND do ambiente. O winpty-agent.exe não é empacotado.
        for attempt in range(2):
            try:
                self._proc = PtyProcess.spawn(
                    argv, cwd=cwd, env=env, dimensions=(rows, cols), backend=str(Backend.ConPTY)
                )
                break
            except BaseException as exc:
                # O pywinpty pode falhar na primeira abertura com um panic fora de Exception.
                if type(exc).__name__ != "PanicException":
                    raise
                if attempt:
                    raise RuntimeError(f"Falha ao abrir o terminal ConPTY: {exc}") from exc
        self.pid = getattr(self._proc, "pid", None)
        # Job aninhado: a árvore do agente (node dos shims, MCPs, git, shells) morre junto. Corrida
        # aceita: o que o CLI abrir antes da atribuição fica só no job do app (morre com o app).
        try:
            job = winjob.Job()
            if self.pid and job.assign(self.pid):
                self._job = job
            else:
                job.close()
        except OSError:  # Windows < 8 (sem jobs aninhados): kill() cai no taskkill
            pass

    def _alive(self) -> bool:
        try:
            with self._reap_lock:
                return self._proc.isalive()
        except Exception:  # noqa: BLE001 - filho já colhido pelo kill (ECHILD)
            return False

    def _read_loop(self) -> None:
        while True:
            try:
                data = self._proc.read(65536)
            except EOFError:
                break
            except Exception:  # noqa: BLE001 - handle fechado durante kill
                break
            if data:
                self._on_output(data)
            elif not self._alive():  # POSIX: '' também é um caractere UTF-8 ainda incompleto
                break
        code = None
        try:
            with self._reap_lock:
                self._proc.wait()
                code = self._proc.exitstatus  # None se morreu por sinal (POSIX)
                if not IS_WINDOWS:
                    self._proc.close(force=True)  # libera o master do PTY
        except Exception:  # noqa: BLE001
            pass
        if self._job:
            self._job.close()  # KILL_ON_JOB_CLOSE: nada que o CLI deixou para trás sobrevive
        self._on_exit(code)

    def write(self, data: str) -> None:
        with self._write_lock:
            try:
                self._proc.write(data)
            except Exception:  # noqa: BLE001 - processo já saiu
                pass

    def resize(self, rows: int, cols: int) -> None:
        try:
            self._proc.setwinsize(max(2, rows), max(10, cols))
        except Exception:  # noqa: BLE001
            pass

    def kill(self) -> None:
        """Mata a árvore inteira do CLI e fecha o pseudo-console (o OpenConsole.exe sai junto)."""
        if not IS_WINDOWS:
            self._kill_posix()
            return
        try:
            if self._job:
                self._job.terminate()
                self._job.close()
            elif self.pid and self._proc.isalive():
                winjob.kill_tree(self.pid)
        except Exception:  # noqa: BLE001
            pass
        try:
            # cancel_io destrava a thread de leitura do pywinpty, que segura o PTY nativo; sem isso
            # o pseudo-console nunca é fechado e o OpenConsole.exe fica vivo.
            self._proc.pty.cancel_io()
            self._proc.close(force=True)
        except Exception:  # noqa: BLE001
            pass

    def _kill_posix(self) -> None:
        """
        SIGTERM ao grupo do CLI (líder de sessão: pgid == pid) já; SIGKILL e fechamento do PTY numa
        thread após até ~1 s, porque kill() roda no loop asyncio (Manager) e não pode esperar.

        Equivalente best-effort ao Job Object: um descendente que crie a própria sessão/grupo
        (setsid, daemons) escapa do killpg. Quando o app morre, o kernel fecha o master do PTY e
        manda SIGHUP à sessão inteira.
        """
        if not self.pid or self._proc.terminated:  # já colhido (e PTY fechado) pela thread de leitura
            return
        _signal_group(self.pid, signal.SIGTERM)
        threading.Thread(target=self._finish_kill, name=f"pty-kill-{self.pid}", daemon=True).start()

    def _finish_kill(self) -> None:
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline and _signal_group(self.pid, 0):
            time.sleep(0.05)
        _signal_group(self.pid, signal.SIGKILL)
        try:
            with self._reap_lock:
                self._proc.close(force=True)
        except Exception:  # noqa: BLE001
            pass


def _signal_group(pgid: int, sig: int) -> bool:
    """Sinal ao grupo de processos; False se o grupo não existe mais (ou não é nosso)."""
    try:
        os.killpg(pgid, sig)
        return True
    except (ProcessLookupError, PermissionError):
        return False
