"""
Usage, id de conversa e cota do Codex CLI, lidos do que ele grava em `~/.codex` (somente leitura).

- `state_5.sqlite`, tabela `threads` (`id`, `cwd`, `created_at`, `first_user_message`, `rollout_path`,
  `tokens_used`): é assim que o app descobre a conversa de cada painel;
- o `rollout` (`.jsonl`) de cada conversa tem eventos `event_msg` com `payload.type == "token_count"`, que trazem
  `total_token_usage`, a janela de contexto e `rate_limits` (`primary` = 5 h, `secondary` = semanal).
Se o formato mudar, o usage e a cota só deixam de aparecer.
"""

import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from .agy import _compact, _norm_dir
from .catalog import command_stem

QUOTA_SOURCE = "Codex rollout"
# Marcas novas ("agente") e antigas ("executor", sessões gravadas antes da troca de termo), pt-BR e en.
_EXECUTOR_PREVIEW = ("vocêéumagentedogeppetto", "youareageppettoagent", "vocêéumexecutordogeppetto", "youareageppettoexecutor")
_STATE_DB_RE = re.compile(r"^state_(\d+)\.sqlite$")
_SCREEN_LEFT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%\s*context\s+left", re.IGNORECASE)
_SCREEN_USED_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%\s*context\s+used", re.IGNORECASE)


def is_codex(command: str) -> bool:
    return command_stem(command) == "codex"


def data_dir() -> Path:
    override = os.environ.get("GEPPETTO_CODEX_DIR") or os.environ.get("CODEX_HOME")
    return Path(override) if override else Path.home() / ".codex"


def _state_db_paths() -> list[Path]:
    root = data_dir()
    if not root.is_dir():
        return []
    versioned: list[tuple[int, Path]] = []
    try:
        for p in root.iterdir():
            if not p.is_file():
                continue
            match = _STATE_DB_RE.match(p.name)
            if match:
                versioned.append((int(match.group(1)), p))
    except OSError:
        return []
    versioned.sort(key=lambda item: item[0], reverse=True)
    paths = [p for _, p in versioned]
    plain = root / "state.sqlite"
    if plain.is_file():
        paths.append(plain)
    return paths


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
        with tempfile.TemporaryDirectory(prefix="geppetto-codex-db-") as tmp_dir:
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


def _seconds(value: Any) -> float | None:
    if isinstance(value, str) and value.strip():
        try:
            number = float(value)
            return number / 1000 if number > 1e11 else number
        except ValueError:
            try:
                iso = re.sub(r"(\.\d{6})\d+", r"\1", value.strip().replace("Z", "+00:00"))
                return datetime.fromisoformat(iso).timestamp()
            except ValueError:
                return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number / 1000 if number > 1e11 else number


def _int(value: Any) -> int | None:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _rollout_summary(path: Path) -> dict[str, Any] | None:
    """Lê `session_meta` e a primeira mensagem do usuário diretamente de um rollout `.jsonl`."""
    thread_id: str | None = None
    cwd: str | None = None
    when: float | None = None
    first_user: str = ""
    context_window: int | None = None
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            for idx, line in enumerate(handle):
                if idx > 120 and thread_id and first_user:
                    break
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(item, dict):
                    continue
                kind = item.get("type")
                payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
                if kind == "session_meta" and thread_id is None:
                    raw_id = payload.get("id") or payload.get("session_id") or item.get("id")
                    if isinstance(raw_id, str) and raw_id.strip():
                        thread_id = raw_id.strip()
                    raw_cwd = payload.get("cwd") or item.get("cwd")
                    if isinstance(raw_cwd, str) and raw_cwd.strip():
                        cwd = raw_cwd.strip()
                    when = _seconds(payload.get("timestamp") or item.get("timestamp"))
                    context_window = _int(payload.get("context_window")) or _int(payload.get("model_context_window"))
                elif not first_user:
                    if kind == "event_msg" and payload.get("type") == "user_message":
                        msg = payload.get("message") or payload.get("text")
                        if isinstance(msg, str) and msg.strip():
                            first_user = msg.strip()
                    elif kind == "response_item" and payload.get("type") == "message" and payload.get("role") == "user":
                        content = payload.get("content")
                        if isinstance(content, list):
                            parts = [c.get("text", "") for c in content if isinstance(c, dict) and isinstance(c.get("text"), str)]
                            joined = " ".join(p for p in parts if p).strip()
                            if joined:
                                first_user = joined
                        elif isinstance(content, str) and content.strip():
                            first_user = content.strip()
    except OSError:
        return None
    if when is None:
        try:
            when = path.stat().st_mtime
        except OSError:
            when = None
    return {
        "id": thread_id,
        "cwd": cwd,
        "created_at": when,
        "first_user_message": first_user,
        "context_window": context_window,
    }


def _recent_rollout_files(since: float | None = None, limit: int = 50) -> list[Path]:
    sessions_dir = data_dir() / "sessions"
    if not sessions_dir.is_dir():
        return []
    found: list[tuple[float, Path]] = []
    try:
        for p in sessions_dir.rglob("*.jsonl"):
            try:
                mtime = p.stat().st_mtime
            except OSError:
                continue
            if since is not None and mtime < since - 15:
                continue
            found.append((mtime, p))
    except OSError:
        return []
    found.sort(key=lambda item: item[0], reverse=True)
    return [p for _, p in found[:limit]]


def find_conversation(cwd: str, since: float, hint: str | None, exclude: set[str]) -> str | None:
    """A conversa do Codex aberta nesta pasta depois de `since`, preferindo a que ecoa o prompt (`hint`)."""
    rows: list[tuple[str, str, float | None, str]] = []
    seen_ids: set[str] = set()
    for db in _state_db_paths():
        try:
            with _open_db(db) as conn:
                db_rows = conn.execute("SELECT id, cwd, created_at, first_user_message FROM threads").fetchall()
        except sqlite3.Error:
            continue
        for thread_id, thread_cwd, created, first in db_rows:
            tid = str(thread_id) if thread_id is not None else ""
            if not tid or tid in seen_ids:
                continue
            seen_ids.add(tid)
            rows.append((tid, thread_cwd, _seconds(created), first or ""))
    for rollout in _recent_rollout_files(since=since, limit=50):
        summary = _rollout_summary(rollout)
        if not summary:
            continue
        tid = summary.get("id")
        if not tid or tid in seen_ids:
            continue
        seen_ids.add(tid)
        rows.append((tid, summary.get("cwd") or "", summary.get("created_at"), summary.get("first_user_message") or ""))
    if not rows:
        return None
    target = _norm_dir(cwd)
    wanted = _compact(hint)[:40]
    candidates = []
    for thread_id, thread_cwd, when, first in rows:
        if thread_id in exclude or not isinstance(thread_cwd, str) or _norm_dir(thread_cwd) != target:
            continue
        if when is None or when < since - 5:
            continue
        text = _compact(first or "")
        if not wanted and text.startswith(_EXECUTOR_PREVIEW):
            continue
        match = bool(wanted) and text.startswith(wanted[:20])
        candidates.append((not match, when, str(thread_id)))
    return min(candidates)[2] if candidates else None


def _thread(session_id: str) -> tuple[str | None, int | None] | None:
    for db in _state_db_paths():
        try:
            with _open_db(db) as conn:
                row = conn.execute(
                    "SELECT rollout_path, tokens_used FROM threads WHERE id = ?", (session_id,)
                ).fetchone()
        except sqlite3.Error:
            continue
        if row:
            return (row[0], row[1])
    return None


def _find_rollout_file(session_id: str) -> Path | None:
    sessions_dir = data_dir() / "sessions"
    if not sessions_dir.is_dir():
        return None
    try:
        by_name = sorted(
            sessions_dir.rglob(f"*{session_id}*.jsonl"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if by_name:
            return by_name[0]
    except OSError:
        pass
    for candidate in _recent_rollout_files(limit=50):
        summary = _rollout_summary(candidate)
        if summary and summary.get("id") == session_id:
            return candidate
    return None


def _token_events(path: Path) -> list[dict[str, Any]]:
    """Payloads `token_count` do rollout, em ordem."""
    events = []
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if '"token_count"' not in line:
                    continue
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                payload = item.get("payload") if isinstance(item, dict) else None
                if (isinstance(item, dict) and item.get("type") == "event_msg" and isinstance(payload, dict)
                        and payload.get("type") == "token_count"):
                    events.append(payload)
    except OSError:
        return []
    return events


def parse_screen_usage(screen_lines: list[str] | None) -> dict[str, Any] | None:
    """Contexto lido do rodapé da TUI do Codex (`NN% context left` ou `NN% context used`)."""
    for line in reversed([ln for ln in (screen_lines or []) if ln.strip()][-8:]):
        left = _SCREEN_LEFT_RE.search(line)
        if left:
            pct_left = float(left.group(1))
            if 0 <= pct_left <= 100:
                return {"context_pct": round(100.0 - pct_left, 1)}
        used = _SCREEN_USED_RE.search(line)
        if used:
            pct_used = float(used.group(1))
            if 0 <= pct_used <= 100:
                return {"context_pct": round(pct_used, 1)}
    return None


def read_usage(session_id: str, cwd: str | None = None,
               screen_lines: list[str] | None = None) -> dict[str, Any] | None:
    """Tokens acumulados e contexto da conversa (rollout `.jsonl`), com `tokens_used` e tela como reserva."""
    if session_id:
        thread = _thread(session_id)
        rollout_path = thread[0] if thread else None
        tokens_used = thread[1] if thread else None
        rollout_file = Path(rollout_path) if rollout_path and Path(rollout_path).is_file() else _find_rollout_file(session_id)
        if rollout_file is not None:
            events = _token_events(rollout_file)
            if events:
                meta = _rollout_summary(rollout_file) or {}
                info = events[-1].get("info") if isinstance(events[-1].get("info"), dict) else events[-1]
                total = info.get("total_token_usage") if isinstance(info.get("total_token_usage"), dict) else {}
                last = info.get("last_token_usage") if isinstance(info.get("last_token_usage"), dict) else total
                size = (
                    _int(info.get("model_context_window"))
                    or _int(total.get("model_context_window"))
                    or _int(meta.get("context_window"))
                )
                in_context = _int(last.get("total_tokens")) or _int(last.get("input_tokens"))
                return {
                    "tokens_in": _int(total.get("input_tokens")),
                    "tokens_out": _int(total.get("output_tokens")),
                    "calls": len(events),
                    "context_size": size,
                    "context_pct": round(100 * in_context / size, 1) if size and in_context is not None else None,
                }
        if isinstance(tokens_used, int) and tokens_used > 0:
            screen = parse_screen_usage(screen_lines)
            return {
                "tokens_in": tokens_used,
                "tokens_out": None,
                "calls": 1,
                "context_size": None,
                "context_pct": screen["context_pct"] if screen else None,
            }
    screen = parse_screen_usage(screen_lines)
    if screen:
        return {
            "tokens_in": None,
            "tokens_out": None,
            "calls": 1,
            "context_size": None,
            "context_pct": screen["context_pct"],
        }
    return None


# ---------------------------------------------------------------------------------- cota
def _latest_rollout() -> Path | None:
    for db in _state_db_paths():
        try:
            with _open_db(db) as conn:
                rows = conn.execute(
                    "SELECT rollout_path FROM threads WHERE rollout_path IS NOT NULL"
                    " ORDER BY created_at DESC LIMIT 20"
                ).fetchall()
        except sqlite3.Error:
            rows = []
        for (path,) in rows:
            if path and Path(path).is_file() and _last_rate_limits(Path(path)):
                return Path(path)
    try:
        files = sorted((data_dir() / "sessions").rglob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return None
    return next((f for f in files[:20] if _last_rate_limits(f)), None)


def _last_rate_limits(path: Path) -> dict[str, Any] | None:
    for payload in reversed(_token_events(path)):
        limits = payload.get("rate_limits")
        if isinstance(limits, dict) and (limits.get("primary") or limits.get("secondary")):
            return limits
    return None


def _window(kind: str, label: str, data: Any) -> dict[str, Any] | None:
    if not isinstance(data, dict):
        return None
    used = data.get("used_percent")
    if not isinstance(used, (int, float)):
        return None
    reset = data.get("resets_at")
    return {
        "key": kind, "label": label, "used_percentage": round(float(used), 1),
        "resets_at": _seconds(reset) if reset is not None else None, "detail": f"{label}: {float(used):g}%",
    }


def read_quota(command: str = "", env: dict[str, str] | None = None) -> dict[str, Any]:
    """Cota do Codex a partir do último `rate_limits` gravado nos rollouts. Nunca lança."""
    try:
        path = _latest_rollout()
        limits = _last_rate_limits(path) if path else None
        if not limits:
            return {"windows": [], "error": "O Codex ainda não gravou nenhuma sessão com limites de uso."}
        windows = [w for w in (
            _window("5h", "Limite de 5 horas", limits.get("primary")),
            _window("weekly", "Limite semanal", limits.get("secondary")),
        ) if w]
        if not windows:
            return {"windows": [], "error": "Limites de uso do Codex não reconhecidos."}
        return {"windows": windows, "error": None}
    except Exception as exc:  # noqa: BLE001 - nunca lança
        return {"windows": [], "error": f"Falha lendo a cota do Codex: {type(exc).__name__}"}
