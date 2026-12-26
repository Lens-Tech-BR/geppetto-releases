"""
Usage e id de conversa do Antigravity CLI (agy), lidos dos bancos locais que ele mesmo grava.

O agy não tem hook nem statusLine, mas guarda cada conversa num SQLite:
- `conversation_summaries.db`: uma linha por conversa, com as pastas do workspace e a prévia do 1º prompt
  — é assim que o app descobre qual conversa pertence a qual painel (e retoma com --conversation <id>);
- `conversations/<id>.db`, tabela `gen_metadata`: um protobuf por chamada ao modelo. Campos medidos no
  agy 1.2: 1.4.2 = tokens de entrada, 1.4.3 = tokens de saída, 1.9.10.1 / 1.9.10.4 = contexto usado / janela.
Tudo é lido em modo somente leitura; se o formato mudar, o usage só deixa de aparecer.

Cota (limites semanal e de 5 horas por grupo de modelos): não está em disco — o agy a busca no servidor e
guarda em memória. O app executa o próprio `/usage` do agy em print mode (`agy -p /usage --output-format
json`), que no agy 1.5.3 é expandido localmente: não dispara turno do modelo, não gasta tokens nem cria
conversa (`conversation_id` vazio, `num_turns` 0) e leva ~4 s. Roda numa pasta temporária neutra, para que
nada seja associado a um painel por `find_conversation`. `parse_quota` aceita o JSON (`command.data.groups[]
.buckets[]` com `window`, `remaining_fraction`, `reset_time`) ou o texto tabulado do formato `text`.

MCP: o agy não aceita configuração MCP por sessão (só `agy mcp add`, global). Para ele poder orquestrar,
o app registra uma única entrada `geppetto` sem dados de sessão; o agy repassa o próprio ambiente ao
servidor MCP (medido no agy 1.2), então o auxiliar lê URL, token, agente e workspace de GEPPETTO_*.
"""

import json
import os
import re
import sqlite3
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from .catalog import command_stem
from .proc import run_hidden, shim_argv


def data_dir() -> Path:
    override = os.environ.get("GEPPETTO_AGY_DIR")
    return Path(override) if override else Path.home() / ".gemini" / "antigravity-cli"


def is_agy(command: str) -> bool:
    return command_stem(command) == "agy"


MCP_SERVER_NAME = "geppetto"
_registered: set[tuple[str, ...]] = set()


def register_mcp(agy_path: str, helper_argv: list[str], env: dict[str, str]) -> None:
    """
    Cria ou atualiza a entrada global `geppetto` do agy apontando para o auxiliar deste app.
    Idempotente (`mcp add` também atualiza); repete só se o caminho do auxiliar mudar.
    """
    from .terminal import build_env

    flags = [f for key, value in sorted(env.items()) for f in ("--env", f"{key}={value}")]
    args = ["mcp", "add", *flags, MCP_SERVER_NAME, "--", *helper_argv, "mcp"]
    key = (agy_path, *args)
    if key in _registered:
        return
    try:
        proc = run_hidden(
            shim_argv(agy_path, args), capture_output=True, text=True, timeout=30, check=False,
            encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
            env=build_env({}),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"Não foi possível registrar o MCP do geppetto no agy: {exc}") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"`agy mcp add` falhou ao registrar o MCP do geppetto: {detail}")
    _registered.add(key)


def _connect(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=2)


def _epoch(text: str) -> float:
    # '2026-09-16 12:26:49.0760607+00:00': o Go grava 7 casas decimais; o Python aceita até 6.
    return datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", text)).timestamp()


def _strip_verbatim(path: str) -> str:
    for prefix, repl in (("\\\\?\\UNC\\", "\\\\"), ("//?/UNC/", "\\\\"), ("\\\\?\\", ""), ("//?/", ""), ("\\??\\", "")):
        if path.upper().startswith(prefix.upper()):
            return repl + path[len(prefix):]
    return path


def _norm_dir(path: str) -> str:
    cleaned = (path or "").strip()
    if cleaned.startswith("file:"):
        cleaned = unquote(cleaned.removeprefix("file://").removeprefix("file:"))
        if re.match(r"^/[A-Za-z]:", cleaned):
            cleaned = cleaned[1:]
    cleaned = _strip_verbatim(cleaned)
    try:
        if cleaned and os.path.exists(cleaned):
            cleaned = _strip_verbatim(os.path.realpath(cleaned))
    except OSError:
        pass
    return cleaned.replace("\\", "/").strip("/").lower()


def _compact(text: str) -> str:
    return "".join((text or "").split()).lower()


# Marcas novas ("agente") e antigas ("executor", sessões gravadas antes da troca de termo), pt-BR e en.
_EXECUTOR_PREVIEW = ("vocêéumagentedogeppetto", "youareageppettoagent", "vocêéumexecutordogeppetto", "youareageppettoexecutor")


def find_conversation(cwd: str, since: float, hint: str | None, exclude: set[str]) -> str | None:
    """A conversa do agy aberta nesta pasta depois de `since`, preferindo a que ecoa o prompt (`hint`)."""
    db = data_dir() / "conversation_summaries.db"
    if not db.exists():
        return None
    try:
        with _connect(db) as conn:
            rows = conn.execute(
                "SELECT conversation_id, workspace_uris, preview, last_user_input_time"
                " FROM conversation_summaries"
            ).fetchall()
    except sqlite3.Error:
        return None
    target = _norm_dir(cwd)
    wanted = _compact(hint)[:40]
    candidates = []
    for conv_id, uris, preview, started in rows:
        if conv_id in exclude:
            continue
        try:
            dirs = {_norm_dir(u) for u in json.loads(uris or "[]")}
            when = _epoch(started)
        except (ValueError, TypeError):
            continue
        if not wanted and _compact(preview).startswith(_EXECUTOR_PREVIEW):
            continue  # a conversa de um executor na mesma pasta nunca é a do orquestrador
        if target in dirs and when >= since - 5:
            match = bool(wanted) and _compact(preview).startswith(wanted[:20])
            candidates.append((not match, when, conv_id))
    return min(candidates)[2] if candidates else None


def _varint(buf: bytes, i: int) -> tuple[int, int]:
    result = shift = 0
    while True:
        byte = buf[i]
        i += 1
        result |= (byte & 0x7F) << shift
        shift += 7
        if byte < 0x80:
            return result, i


def _fields(buf: bytes) -> dict[int, list[Any]]:
    """Decodifica um nível de protobuf (sem esquema): número do campo → valores (int ou bytes)."""
    out: dict[int, list[Any]] = {}
    i = 0
    while i < len(buf):
        key, i = _varint(buf, i)
        wire = key & 7
        if wire == 0:
            value, i = _varint(buf, i)
        elif wire == 2:
            size, i = _varint(buf, i)
            value, i = buf[i:i + size], i + size
        elif wire in (1, 5):
            size = 8 if wire == 1 else 4
            value, i = buf[i:i + size], i + size
        else:
            raise ValueError("wire type não suportado")
        out.setdefault(key >> 3, []).append(value)
    return out


def _get(buf: bytes, *path: int) -> Any:
    value: Any = buf
    for number in path:
        if not isinstance(value, bytes):
            return None
        found = _fields(value).get(number)
        if not found:
            return None
        value = found[0]
    return value


def read_usage(conversation_id: str) -> dict[str, Any] | None:
    """Tokens somados de todas as chamadas da conversa e o contexto da última."""
    db = data_dir() / "conversations" / f"{conversation_id}.db"
    if not db.exists():
        return None
    try:
        with _connect(db) as conn:
            rows = [r[0] for r in conn.execute("SELECT data FROM gen_metadata ORDER BY idx")]
    except sqlite3.Error:
        return None
    tokens_in = tokens_out = calls = 0
    context_used = context_size = None
    for data in rows:
        try:
            usage = _get(data, 1, 4)
            if not isinstance(usage, bytes):
                continue
            fields = _fields(usage)
            tokens_in += int((fields.get(2) or [0])[0])
            tokens_out += int((fields.get(3) or [0])[0])
            calls += 1
            used, size = _get(data, 1, 9, 10, 1), _get(data, 1, 9, 10, 4)
            if isinstance(used, int) and isinstance(size, int) and size:
                context_used, context_size = used, size
        except (ValueError, IndexError):
            continue
    if not calls:
        return None
    return {
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "calls": calls,
        "context_size": context_size,
        "context_pct": round(100 * context_used / context_size, 1) if context_size else None,
    }


# ---------------------------------------------------------------------------------- cota (/usage)
QUOTA_SOURCE = "agy /usage"
QUOTA_TIMEOUT = 30  # segundos; uma leitura leva ~4 s

_WINDOW_LABELS = {"weekly": "Limite semanal", "daily": "Limite diário", "5h": "Limite de 5 horas"}


def _window_of(window: str, name: str) -> str:
    """'weekly' / '5h' / 'daily' a partir do campo `window` (JSON) ou do nome do bucket (texto)."""
    text = f"{window} {name}".lower()
    if "week" in text:
        return "weekly"
    if "5h" in text or "five hour" in text or "5-hour" in text or "5 hour" in text:
        return "5h"
    if "daily" in text or "day" in text:
        return "daily"
    return re.sub(r"[^a-z0-9]+", "-", (window or name).lower()).strip("-") or "limit"


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _iso_epoch(text: Any) -> float | None:
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        return datetime.fromisoformat(text.strip().replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


_MODELS_PREFIX = re.compile(r"models?\s+within\s+this\s+group\s*:\s*(.+)", re.IGNORECASE | re.DOTALL)


def group_models(group: str, description: str = "") -> list[str]:
    """
    Modelos de um grupo do /usage: a lista de "Models within this group: A, B, C" na descrição; sem lista
    (ex.: "For paid Pro plans, Argon quota is separate."), o próprio nome do grupo (grupo de um modelo só).
    """
    found = _MODELS_PREFIX.search(description or "")
    if found:
        parts = [p.strip().rstrip(".").strip() for p in found.group(1).replace("\n", " ").split(",")]
        models = [p for p in parts if p]
        if models:
            return models
    return [group] if group else []


def _window(group: str, name: str, window: str, remaining: float | None, reset: Any,
            description: str = "") -> dict[str, Any]:
    kind = _window_of(window, name)
    label = _WINDOW_LABELS.get(kind, name or kind)
    used = None if remaining is None else round(max(0.0, min(100.0, 100.0 - remaining)), 1)
    left = "" if remaining is None else f": {remaining:g}%"
    out = {
        "key": f"{kind}:{_slug(group)}" if group else kind,
        "group": group,
        "kind": kind,
        "label": f"{label} · {group}" if group else label,
        "used_percentage": used,
        "resets_at": _iso_epoch(reset),
        "detail": " · ".join(x for x in (group, name) if x) + left,  # linha original: grupo · bucket: NN%
    }
    if description:  # só no JSON do /usage; o texto tabulado não traz descrição
        out["group_description"] = description
    return out


def _quota_from_json(data: dict[str, Any]) -> list[dict[str, Any]] | None:
    command = data.get("command") if isinstance(data.get("command"), dict) else {}
    payload = command.get("data") if isinstance(command.get("data"), dict) else {}
    groups = payload.get("groups")
    if not isinstance(groups, list):
        # Sem o bloco estruturado, vale a resposta em texto (mesmo formato do print mode text).
        response = data.get("response")
        return _quota_from_text(response) if isinstance(response, str) else None
    windows = []
    for group in groups:
        if not isinstance(group, dict):
            continue
        for bucket in group.get("buckets") or []:
            if not isinstance(bucket, dict):
                continue
            fraction = bucket.get("remaining_fraction")
            remaining = round(100 * float(fraction), 1) if isinstance(fraction, (int, float)) else None
            windows.append(_window(str(group.get("name") or ""), str(bucket.get("name") or ""),
                                   str(bucket.get("window") or ""), remaining, bucket.get("reset_time"),
                                   str(group.get("description") or "")))
    return windows


def _quota_from_text(text: str) -> list[dict[str, Any]] | None:
    """Uma linha por bucket: grupo<TAB>nome<TAB>NN%<TAB>reset ISO (saída `agy -p /usage`)."""
    windows = []
    for line in text.splitlines():
        cols = [c.strip() for c in line.split("\t")]
        if len(cols) < 3:
            continue
        match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*%", cols[2])
        if not match:
            continue
        windows.append(_window(cols[0], cols[1], "", float(match.group(1)), cols[3] if len(cols) > 3 else None))
    return windows


def parse_quota(text: str) -> dict[str, Any] | None:
    """
    Janelas de cota da saída do `/usage` do agy (JSON de `--output-format json` ou o texto tabulado).
    `used_percentage` = 100 − restante. None se a saída não tiver nenhuma janela reconhecível.
    """
    text = (text or "").strip()
    windows: list[dict[str, Any]] | None = None
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        if isinstance(data, dict):
            windows = _quota_from_json(data)
    if windows is None:
        windows = _quota_from_text(text)
    return {"windows": windows, **summarize_quota(windows)} if windows else None


def summarize_quota(windows: list[dict[str, Any]]) -> dict[str, Any]:
    """
    Detalhe por grupo de modelos e resumo (`weekly`, `5h`) a partir das janelas. O /usage do agy NÃO traz
    um limite agregado da conta: só grupos, cada um com seu semanal/5 h. O resumo é o grupo mais consumido
    (o que de fato limita), sempre com o nome do grupo. Grupos "completos" (com semanal E 5 h, os pools de
    modelos da conta) têm prioridade; um grupo só com semanal (ex.: Argon, cota separada por modelo) só
    entra no resumo se não houver nenhum completo. Sem `kind` (formato antigo): não resume.
    Cada grupo guarda `description` e `models` (os modelos que dividem a cota do grupo; `quota.py` casa o
    modelo de cada executor com o grupo certo).
    """
    groups: dict[str, dict[str, Any]] = {}
    for w in windows:
        kind, name = w.get("kind"), w.get("group") or ""
        if not kind:
            continue
        g = groups.setdefault(name, {"name": name, "description": "", "models": group_models(name),
                                     "weekly": None, "5h": None, "resets_at": None})
        if w.get("group_description") and not g["description"]:
            g["description"] = w["group_description"]
            g["models"] = group_models(name, g["description"])
        if kind in ("weekly", "5h") and g[kind] is None:
            g[kind] = {"used_percentage": w.get("used_percentage"), "resets_at": w.get("resets_at")}
    ordered = list(groups.values())
    full = [g for g in ordered if g["weekly"] and g["5h"]]

    def worst(pool: list[dict[str, Any]], kind: str) -> dict[str, Any] | None:
        cands = [g for g in pool if g[kind] and g[kind]["used_percentage"] is not None]
        if not cands:
            return None
        g = max(cands, key=lambda c: c[kind]["used_percentage"])
        return {"group": g["name"], **g[kind]}

    summary: dict[str, Any] = {}
    for kind in ("weekly", "5h"):
        pick = worst(full, kind) or worst(ordered, kind)
        if pick:
            summary[kind] = pick
    for g in ordered:
        g["resets_at"] = (g["weekly"] or g["5h"] or {}).get("resets_at")
    return {"groups": ordered, "summary": summary}


def quota_cwd() -> Path:
    """
    Pasta neutra para rodar o `/usage`: fora de qualquer projeto, para que uma eventual conversa do agy
    nunca seja associada a um painel aberto (`find_conversation` casa conversas pela pasta).
    """
    path = Path(tempfile.gettempdir()) / "geppetto-agy-quota"
    path.mkdir(parents=True, exist_ok=True)
    return path


def read_quota(agy_command: str) -> dict[str, Any]:
    """
    Executa `agy -p /usage --output-format json` (slash command no print mode: não chama o modelo nem
    cria conversa, medido no agy 1.5.3) e interpreta a cota. Nunca lança: falhas voltam em `error`.
    """
    args = ["-p", "/usage", "--output-format", "json", "--print-timeout", f"{QUOTA_TIMEOUT - 5}s"]
    try:
        proc = run_hidden(
            shim_argv(agy_command, args), cwd=quota_cwd(), capture_output=True, text=True,
            timeout=QUOTA_TIMEOUT, check=False, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return {"windows": [], "error": f"O agy não respondeu ao /usage em {QUOTA_TIMEOUT} s."}
    except OSError as exc:
        return {"windows": [], "error": f"Não foi possível executar o agy: {exc}"}
    out = (proc.stdout or "").strip()
    parsed = parse_quota(out)
    if parsed:
        return {**parsed, "error": None}
    detail = (proc.stderr or out or "").strip().splitlines()
    tail = detail[-1][:200] if detail else ""
    if proc.returncode != 0:
        return {"windows": [], "error": f"`agy /usage` falhou (código {proc.returncode}). {tail}".strip()}
    return {"windows": [], "error": "Formato do /usage do agy não reconhecido."}
