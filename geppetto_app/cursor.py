"""
Usage, id de conversa e cota do Cursor CLI (`cursor-agent` / `agent`).

Tudo é somente leitura:
- `~/.cursor/chats/<hash>/<chat_id>/meta.json` identifica a conversa (pasta, criação, `hasConversation`);
- `store.db` (SQLite: `meta` e `blobs`) guarda a conversa em blobs protobuf. A chave '0' de `meta` é um JSON em
  hexadecimal com `latestRootBlobId`; no blob raiz o campo 5 traz f1 = contexto usado e f2 = janela;
- se o `store.db` ainda não trouxer o contexto, o rodapé do Cursor na tela (`NN%`, opcionalmente `NNK ·`) serve de reserva;
- a cota vem da API do painel (`DashboardService`), autenticada pelo token do próprio usuário.

NUNCA registre nem grave tokens de autenticação: eles só vivem na memória, no cabeçalho da requisição.
"""

import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx

from .agy import _compact, _fields, _get, _norm_dir, _strip_verbatim
from .catalog import command_stem
from .proc import run_hidden

QUOTA_SOURCE = "Cursor /usage"
DEFAULT_ENDPOINT = "https://api2.cursor.sh"
_SERVICE = "aiserver.v1.DashboardService"
# Marcas novas ("agente") e antigas ("executor", sessões gravadas antes da troca de termo), pt-BR e en.
_EXECUTOR_PREVIEW = ("vocêéumagentedogeppetto", "youareageppettoagent", "vocêéumexecutordogeppetto", "youareageppettoexecutor")


def is_cursor(command: str) -> bool:
    return command_stem(command) in {"cursor-agent", "agent"}


def data_dir() -> Path:
    override = os.environ.get("GEPPETTO_CURSOR_DIR")
    return Path(override) if override else Path.home() / ".cursor"


def _data_roots() -> list[Path]:
    override = os.environ.get("GEPPETTO_CURSOR_DIR")
    if override:
        return [Path(override)]
    roots = [Path.home() / ".cursor"]
    if sys.platform == "win32":
        local_appdata = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        appdata = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
        roots.extend([
            local_appdata / "cursor-agent",
            local_appdata / "Cursor",
            appdata / "Cursor",
        ])
    seen: set[Path] = set()
    unique: list[Path] = []
    for r in roots:
        if r not in seen:
            seen.add(r)
            unique.append(r)
    return unique


@contextmanager
def _open_db(path: Path) -> Iterator[sqlite3.Connection]:
    uri = path.resolve().as_uri()
    wal = Path(f"{path}-wal")
    shm = Path(f"{path}-shm")
    has_wal = False
    try:
        has_wal = wal.exists() and wal.stat().st_size > 0
    except OSError:
        pass
    conn: sqlite3.Connection | None = None
    if not (has_wal and (sys.platform == "win32" or not shm.exists())):
        try:
            conn = sqlite3.connect(f"{uri}?mode=ro", uri=True, timeout=2)
            conn.execute("SELECT 1 FROM sqlite_master LIMIT 1")
        except sqlite3.Error:
            if conn is not None:
                conn.close()
                conn = None
    if conn is not None:
        try:
            yield conn
        finally:
            conn.close()
        return
    try:
        with tempfile.TemporaryDirectory(prefix="geppetto-cursor-db-") as tmp_dir:
            copy_path = Path(tmp_dir) / path.name
            shutil.copy2(path, copy_path)
            if wal.exists():
                shutil.copy2(wal, Path(f"{copy_path}-wal"))
            conn = sqlite3.connect(copy_path, timeout=2)
            try:
                yield conn
            finally:
                conn.close()
            return
    except (OSError, sqlite3.Error):
        if conn is not None:
            conn.close()
            conn = None
    conn = sqlite3.connect(f"{uri}?immutable=1", uri=True, timeout=2)
    try:
        yield conn
    finally:
        conn.close()


def _chat_dirs() -> list[Path]:
    chats: list[Path] = []
    seen: set[Path] = set()
    for base in _data_roots():
        root = base / "chats"
        try:
            for group in root.iterdir():
                if not group.is_dir():
                    continue
                for chat in group.iterdir():
                    if chat.is_dir() and chat not in seen:
                        seen.add(chat)
                        chats.append(chat)
        except OSError:
            continue
    return chats


def _meta(chat: Path) -> dict[str, Any] | None:
    try:
        data = json.loads((chat / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _meta_dirs(meta: dict[str, Any]) -> set[str]:
    found: set[str] = set()
    for key in ("cwd", "workspacePath", "workspace", "projectPath", "projectDir", "folder", "path"):
        value = meta.get(key)
        if isinstance(value, str) and value:
            found.add(_norm_dir(value))
        elif isinstance(value, list):
            found |= {_norm_dir(v) for v in value if isinstance(v, str) and v}
    return found


def _ms(value: Any) -> float | None:
    try:
        return float(value) / 1000
    except (TypeError, ValueError):
        return None


def _first_user_text(chat: Path, limit: int = 40) -> str:
    """Texto dos primeiros blobs da conversa (onde está o prompt inicial), compactado."""
    db = chat / "store.db"
    if not db.exists():
        return ""
    try:
        with _open_db(db) as conn:
            rows = conn.execute("SELECT data FROM blobs ORDER BY rowid LIMIT ?", (limit,)).fetchall()
    except sqlite3.Error:
        return ""
    return _compact(" ".join(bytes(r[0]).decode("utf-8", "ignore") for r in rows if r[0] is not None))


def _cwd_hashes(cwd: str) -> set[str]:
    cleaned = _strip_verbatim((cwd or "").strip())
    seeds = {cwd, cleaned, cleaned.rstrip("/\\")}
    try:
        if cleaned and os.path.exists(cleaned):
            real = _strip_verbatim(os.path.realpath(cleaned))
            seeds.add(real)
            seeds.add(real.rstrip("/\\"))
    except OSError:
        pass
    variants: set[str] = set()
    for item in seeds:
        if not item:
            continue
        for slashed in (item, item.replace("\\", "/"), item.replace("/", "\\")):
            variants.add(slashed)
            variants.add(slashed.lower())
            if len(slashed) >= 2 and slashed[1] == ":" and slashed[0].isalpha():
                variants.add(slashed[0].upper() + slashed[1:])
                variants.add(slashed[0].lower() + slashed[1:])
    return {hashlib.md5(v.encode("utf-8")).hexdigest() for v in variants}  # noqa: S324 - só nome de pasta do Cursor


def find_conversation(cwd: str, since: float, hint: str | None, exclude: set[str]) -> str | None:
    """A conversa do Cursor aberta nesta pasta depois de `since`, preferindo a que ecoa o prompt (`hint`)."""
    target = _norm_dir(cwd)
    cwd_hashes = _cwd_hashes(cwd)
    wanted = _compact(hint)[:40]
    candidates = []
    for chat in _chat_dirs():
        chat_id = chat.name
        if chat_id in exclude:
            continue
        meta = _meta(chat)
        if not meta or not meta.get("hasConversation"):
            continue
        dirs = _meta_dirs(meta)
        if dirs:
            if target not in dirs:
                continue
        elif chat.parent.name not in cwd_hashes:
            continue
        when = _ms(meta.get("createdAtMs")) or _ms(meta.get("updatedAtMs"))
        if when is None or when < since - 5:
            continue
        text = _first_user_text(chat)
        if not wanted and any(mark in text for mark in _EXECUTOR_PREVIEW):
            continue  # a conversa de um executor na mesma pasta nunca é a do orquestrador
        match = bool(wanted) and wanted[:20] in text
        candidates.append((not match, when, chat_id))
    return min(candidates)[2] if candidates else None


def _find_chat(session_id: str) -> Path | None:
    for chat in _chat_dirs():
        if chat.name == session_id:
            return chat
    return None


_SCREEN_PCT = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_SCREEN_WINDOW = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*([KkMm])\b")


def parse_screen_usage(screen_lines: list[str] | None) -> dict[str, Any] | None:
    """Contexto lido do rodapé da tela do Cursor: `NN%` e, se houver, janela (`NNK` ou `NNM`)."""
    for line in reversed([ln for ln in (screen_lines or []) if ln.strip()][-8:]):
        match = _SCREEN_PCT.search(line)
        if not match:
            continue
        pct = float(match.group(1))
        if not 0 <= pct <= 100:
            continue
        win = _SCREEN_WINDOW.search(line)
        size = None
        if win:
            mult = 1_000_000 if win.group(2).upper() == "M" else 1_000
            size = int(float(win.group(1)) * mult)
        return {"context_pct": round(pct, 1), "context_size": size}
    return None


def _root_blob_id(conn: sqlite3.Connection) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = '0'").fetchone()
    if not row:
        return None
    raw = row[0]
    try:
        text = bytes.fromhex(raw.decode() if isinstance(raw, bytes) else str(raw)).decode("utf-8")
        data = json.loads(text)
    except (ValueError, UnicodeDecodeError):
        try:
            data = json.loads(raw if isinstance(raw, str) else bytes(raw).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
    blob_id = data.get("latestRootBlobId") if isinstance(data, dict) else None
    return str(blob_id) if blob_id else None


def _blob(conn: sqlite3.Connection, blob_id: str) -> bytes | None:
    row = conn.execute("SELECT data FROM blobs WHERE id = ?", (blob_id,)).fetchone()
    if not row:
        try:
            row = conn.execute("SELECT data FROM blobs WHERE id = ?", (bytes.fromhex(blob_id),)).fetchone()
        except ValueError:
            row = None
    return bytes(row[0]) if row and row[0] is not None else None


def _store_usage(chat: Path) -> dict[str, Any] | None:
    db = chat / "store.db"
    if not db.exists():
        return None
    try:
        with _open_db(db) as conn:
            blob_id = _root_blob_id(conn)
            root = _blob(conn, blob_id) if blob_id else None
            calls = 0
            for (data,) in conn.execute("SELECT data FROM blobs"):
                try:
                    if data is not None and 5 in _fields(bytes(data)):
                        calls += 1
                except (ValueError, IndexError):
                    continue
    except sqlite3.Error:
        return None
    used = size = None
    if root:
        try:
            used, size = _get(root, 5, 1), _get(root, 5, 2)
        except (ValueError, IndexError):
            pass
    if not (isinstance(used, int) and isinstance(size, int) and size):
        return {"calls": calls} if calls else None
    return {"context_used": used, "context_size": size, "calls": max(calls, 1)}


def read_usage(session_id: str, cwd: str | None = None,
               screen_lines: list[str] | None = None) -> dict[str, Any] | None:
    """Contexto da conversa (`store.db`), com a tela como reserva. Os tokens de saída não são expostos."""
    if not session_id:
        screen = parse_screen_usage(screen_lines)
        return {"calls": 1, **screen} if screen else None
    chat = _find_chat(session_id)
    stored = _store_usage(chat) if chat else None
    if stored and "context_used" in stored:
        used, size = stored["context_used"], stored["context_size"]
        return {"tokens_in": used, "tokens_out": None, "calls": stored["calls"],
                "context_size": size, "context_pct": round(100 * used / size, 1)}
    screen = parse_screen_usage(screen_lines)
    if screen:
        return {"calls": (stored or {}).get("calls", 1), **screen}
    return None


# ---------------------------------------------------------------------------------- cota
def _auth_file() -> Path:
    override = os.environ.get("GEPPETTO_CURSOR_AUTH_FILE")
    if override:
        return Path(override)
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "Cursor" / "auth.json"
    if sys.platform == "darwin":
        return Path.home() / ".cursor" / "auth.json"
    return Path.home() / ".config" / "cursor" / "auth.json"


def _read_token(env: dict[str, str] | None) -> str | None:
    token = (env or {}).get("CURSOR_API_KEY") or os.environ.get("CURSOR_API_KEY")
    if token:
        return token.strip()
    try:
        data = json.loads(_auth_file().read_text(encoding="utf-8"))
        token = data.get("accessToken") or data.get("apiKey") if isinstance(data, dict) else None
        if isinstance(token, str) and token.strip():
            return token.strip()
    except (OSError, ValueError):
        pass
    if sys.platform == "darwin":
        try:
            proc = run_hidden(
                ["/usr/bin/security", "find-generic-password", "-a", "cursor-user", "-s", "cursor-access-token", "-w"],
                capture_output=True, text=True, timeout=10, check=False, encoding="utf-8", errors="replace",
            )
        except Exception:  # noqa: BLE001 - chaveiro indisponível: segue sem token
            return None
        if proc.returncode == 0 and (proc.stdout or "").strip():
            return proc.stdout.strip()
    return None


def _num(value: Any) -> float | None:
    try:
        return None if value is None or value == "" else float(value)
    except (TypeError, ValueError):
        return None


def parse_quota(usage_data: dict, plan_data: dict | None = None,
                hard_limit_data: dict | None = None) -> dict[str, Any] | None:
    """Janelas de cota das respostas `GetCurrentPeriodUsage`, `GetPlanInfo` e `GetHardLimit` (`*PercentUsed` já em 0..100)."""
    if not isinstance(usage_data, dict):
        return None
    end = _num(usage_data.get("billingCycleEnd"))
    resets = end / 1000 if end else None
    plan_info = (plan_data or {}).get("planInfo") if isinstance(plan_data, dict) else None
    plan = (plan_info or {}).get("planName") if isinstance(plan_info, dict) else None
    plan = str(plan or "Plano")
    usage = usage_data.get("planUsage")
    windows: list[dict[str, Any]] = []
    if isinstance(usage, dict):
        total = _num(usage.get("totalPercentUsed"))
        if total is not None:
            windows.append({
                "key": "monthly:included", "label": f"Incluído · {plan}", "used_percentage": round(total, 1),
                "resets_at": resets, "detail": usage.get("displayMessage") or f"Incluído: {total:.1f}%",
            })
        for field, key, name in (("apiPercentUsed", "monthly:api", "API"), ("autoPercentUsed", "monthly:auto", "Auto")):
            pct = _num(usage.get(field))
            if pct is not None:
                windows.append({"key": key, "label": f"{name} · {plan}", "used_percentage": round(pct, 1),
                                "resets_at": resets, "detail": f"{name}: {pct:.1f}%"})
    limit = used = None
    spend = usage_data.get("spendLimitUsage")
    if isinstance(spend, dict):
        cents = _num(spend.get("individualLimit"))
        if cents and cents > 0:
            limit = cents / 100
            used = (_num(spend.get("individualUsed")) or 0.0) / 100
    hard = hard_limit_data if isinstance(hard_limit_data, dict) else {}
    if limit is None and not hard.get("noUsageBasedAllowed"):
        dollars = _num(hard.get("hardLimit"))
        if dollars and dollars > 0:
            limit = dollars
            used = (_num(spend.get("individualUsed")) or 0.0) / 100 if isinstance(spend, dict) else 0.0
    if limit and limit > 0:
        windows.append({
            "key": "monthly:on-demand", "label": f"On-demand · {plan}",
            "used_percentage": round(max(0.0, min(100.0, 100 * (used or 0.0) / limit)), 1),
            "resets_at": resets, "detail": f"${used or 0.0:.2f} / ${limit:.2f}",
        })
    return {"windows": windows} if windows else None


def read_quota(command: str = "", env: dict[str, str] | None = None) -> dict[str, Any]:
    """Cota do plano pela API do painel do Cursor. Nunca lança: falhas voltam em `error`."""
    try:
        token = _read_token(env)
        if not token:
            return {"windows": [], "error": "Cursor sem login: defina CURSOR_API_KEY ou entre com `cursor-agent login`."}
        base = (os.environ.get("CURSOR_API_ENDPOINT") or DEFAULT_ENDPOINT).rstrip("/")
        headers = {"Content-Type": "application/json", "x-cursor-client-type": "cli",
                   "Authorization": f"Bearer {token}"}
        with httpx.Client(timeout=10.0) as client:
            resp = client.post(f"{base}/{_SERVICE}/GetCurrentPeriodUsage", headers=headers, json={})
            if resp.status_code in (401, 403):
                return {"windows": [], "error": "O Cursor recusou o login (token inválido ou expirado)."}
            if resp.status_code != 200:
                return {"windows": [], "error": f"A API do Cursor respondeu HTTP {resp.status_code}."}
            usage = resp.json()
            extra: list[dict | None] = []
            for method in ("GetPlanInfo", "GetHardLimit"):
                try:
                    other = client.post(f"{base}/{_SERVICE}/{method}", headers=headers, json={})
                    extra.append(other.json() if other.status_code == 200 else None)
                except (httpx.HTTPError, ValueError):
                    extra.append(None)
        parsed = parse_quota(usage, extra[0], extra[1])
        if parsed:
            return {"windows": parsed["windows"], "error": None}
        return {"windows": [], "error": "Resposta de uso do Cursor não reconhecida."}
    except httpx.HTTPError as exc:
        return {"windows": [], "error": f"Não foi possível consultar o Cursor: {type(exc).__name__}"}
    except Exception as exc:  # noqa: BLE001 - nunca lança; a mensagem não inclui o token
        return {"windows": [], "error": f"Falha lendo a cota do Cursor: {type(exc).__name__}"}


MCP_SERVER_NAME = "geppetto"
_ENV_KEYS = ("GEPPETTO_URL", "GEPPETTO_TOKEN", "GEPPETTO_AGENT_ID", "GEPPETTO_WORKSPACE_ID", "GEPPETTO_ROLE")


def mcp_config_path() -> Path:
    """Registro global de MCP do Cursor (`~/.cursor/mcp.json`); respeita `Path.home()` (testes trocam por monkeypatch)."""
    return Path.home() / ".cursor" / "mcp.json"


def register_mcp(helper_argv: list[str], env: dict[str, str]) -> bool:
    """
    Mescla só a entrada `geppetto` em `~/.cursor/mcp.json`, preservando as demais, de forma atômica
    (mkstemp + os.replace). Idempotente: não regrava se a entrada já for igual. Devolve True se gravou.

    A entrada é global e vale para todo Cursor: o auxiliar só expõe ferramentas ao orquestrador do app
    (GEPPETTO_ROLE). Os GEPPETTO_* variam por sessão, então vão por interpolação `${env:NAME}` (ESTIMADO:
    segundo a doc do Cursor, mas não confirmado nesta versão do CLI); `env` leva só as estáticas.
    """
    entry: dict[str, Any] = {
        "command": helper_argv[0],
        "args": [*helper_argv[1:], "mcp"],
        "env": {**env, **{k: "${env:%s}" % k for k in _ENV_KEYS}},
    }
    path = mcp_config_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"Não foi possível ler {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise RuntimeError(f"{path} não contém um objeto JSON; o MCP do geppetto não foi registrado.")
    servers = data.get("mcpServers")
    if servers is None:
        servers = data["mcpServers"] = {}
    if not isinstance(servers, dict):
        raise RuntimeError(f"'mcpServers' em {path} não é um objeto; o MCP do geppetto não foi registrado.")
    if servers.get(MCP_SERVER_NAME) == entry:
        return False
    servers[MCP_SERVER_NAME] = entry
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".mcp-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return True
