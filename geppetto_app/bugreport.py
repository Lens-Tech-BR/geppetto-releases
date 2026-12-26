"""Relatório de problema para os devs ("Enviar para os devs").

Fluxo: a UI pede `capture` (captura silenciosa só da janela do Geppetto, feita pelo desktop via
`manager.capture_window`), o usuário revisa no diálogo e `send` monta o relatório e envia por
`POST {API_BASE}/v1/reports` (multipart, `Authorization: Bearer <token GEP1>`). Sem sucesso (404 porque o
endpoint ainda não existe, rede, 5xx…) o relatório fica em `~/.geppetto/reports/<id>/` (0700/0600 via
`secure_fs`) e é reenviado depois, com limite de tentativas e de pendentes. Contrato: `docs/bug-reports-api.md`.

Com `features.REMOTE_API_ENABLED` False nada é enviado nem enfileirado: `send` levanta `ReportsDisabled`, o
reenvio não roda e os pendentes já guardados ficam no disco, intactos.

Privacidade: o log passa por `redact` (tokens, nonce/mid, home, e-mails); nunca saem tokens de agente,
`license.json` (além do Bearer), `env` de provedores nem variáveis de ambiente.
"""

from __future__ import annotations

import asyncio
import json
import logging
import platform
import re
import shutil
import sys
import struct
import time
import uuid
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import httpx

from . import __version__, features, licensing
from .paths import home_dir
from .secure_fs import ensure_private_dir, write_private_bytes, write_private_text

logger = logging.getLogger(__name__)

KINDS = ("error", "manual")
SOURCES = ("notice", "agent", "ui", "backend", "manual")
DESCRIPTION_MAX = 4000
MESSAGE_MAX = 2000
CODE_MAX = 64
SCREENSHOT_MAX_BYTES = 5 * 1024 * 1024
LOG_MAX_BYTES = 200 * 1024
CAPTURE_WIDTH = 1600  # largura-alvo do snapshot (macOS escala nativamente)
CAPTURE_TIMEOUT = 8.0
UPLOAD_TIMEOUT = httpx.Timeout(30.0, connect=5.0)
RESPONSE_LIMIT = 16 * 1024
ATTACHMENT_MAX_BYTES = 5 * 1024 * 1024
ATTACHMENT_MAX_COUNT = 3
ATTACHMENT_TYPES = {"image/png": "png", "image/jpeg": "jpg"}
MAX_PENDING = 20
MAX_ATTEMPTS = 5
MAX_DRAFTS = 5
DRAFT_TTL = 3600.0
RESEND_INTERVAL = 600.0
_ATTACHMENT_FILE_RE = re.compile(r"^attachment-([1-3])\.(png|jpg)$")
_ID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

REDACTED = "[redacted]"
_TOKEN_RE = re.compile(r"GEPR?1\.[A-Za-z0-9_\-.=]+")
_MACHINE_RE = re.compile(r"\bGEP-[A-Z2-7]{4}(?:-[A-Z2-7]{4}){3}\b")
_BEARER_RE = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=\-]+")
_ENV_TOKEN_RE = re.compile(r"(?i)\b(GEPPETTO_TOKEN|X-Geppetto-Token)(\s*[=:]\s*)[^\s\"',;]+")
_QUERY_RE = re.compile(r"(?i)\b(nonce|mid|token|ui_token)=[^&\s\"'#]+")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+")
_HOME_RES = (
    re.compile(r"/Users/[^/\s\"']+"),
    re.compile(r"/home/[^/\s\"']+"),
    re.compile(r"(?i)[A-Z]:[\\/]+Users[\\/]+[^\\/\s\"']+"),
)


def redact(text: str, home: str | Path | None = None) -> str:
    """Remove segredos e dados pessoais de um texto (função pura; `home` default = home do usuário)."""
    if not text:
        return text
    out = _TOKEN_RE.sub("[redacted-token]", text)
    out = _MACHINE_RE.sub("[redacted-machine-id]", out)
    out = _BEARER_RE.sub("Bearer " + REDACTED, out)
    out = _ENV_TOKEN_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", out)
    out = _QUERY_RE.sub(lambda m: f"{m.group(1).lower()}={REDACTED}", out)
    out = _EMAIL_RE.sub("[redacted-email]", out)
    try:
        base = str(home if home is not None else Path.home())
    except RuntimeError:
        base = ""
    if len(base) > 3:  # nunca troca "/" ou "C:\" por "~"
        for variant in {base, base.replace("\\", "/"), base.replace("/", "\\")}:
            out = out.replace(variant, "~")
    for rx in _HOME_RES:
        out = rx.sub("~", out)
    return out


def tail_log(path: Path, limit: int = LOG_MAX_BYTES) -> str:
    """Final do `app.log` já redigido, com no máximo `limit` bytes (corta em início de linha)."""
    try:
        size = path.stat().st_size
        with path.open("rb") as fh:
            fh.seek(max(0, size - limit * 2))  # folga: a redação pode encolher/alongar o texto
            raw = fh.read()
    except OSError:
        return ""
    text = redact(raw.decode("utf-8", errors="replace"))
    data = text.encode("utf-8")
    if len(data) > limit:
        data = data[-limit:]
        text = data.decode("utf-8", errors="ignore")
    nl = text.find("\n")
    if nl != -1 and (size > limit or len(data) >= limit):
        text = text[nl + 1:]  # a primeira linha pode estar cortada ao meio
    return text


def os_version() -> str:
    if sys.platform == "darwin":
        return f"macOS {platform.mac_ver()[0] or platform.release()}"
    return f"{platform.system()} {platform.version() or platform.release()}".strip()


def platform_tag() -> str:
    from .update import platform_tag as tag

    return tag() or f"{sys.platform}-{platform.machine().lower()}"


def clean_error(raw: Any) -> dict[str, Any] | None:
    """Normaliza o erro vindo da UI: `{message ≤ 2000, source, code?}` ou None."""
    if not isinstance(raw, dict):
        return None
    message = redact(str(raw.get("message") or ""))[:MESSAGE_MAX]
    source = raw.get("source") if raw.get("source") in SOURCES else "ui"
    out: dict[str, Any] = {"message": message, "source": source}
    code = raw.get("code")
    if isinstance(code, str) and code.strip():
        out["code"] = code.strip()[:CODE_MAX]
    return out


# ------------------------------------------------------------------ anexos (imagens)
class AttachmentError(Exception):
    """Anexo recusado; `status` é o código HTTP da rota local (404/409/413/415/422)."""

    def __init__(self, status: int, reason: str) -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason


_PNG_SIG = b"\x89PNG\r\n\x1a\n"
_PNG_DROP = frozenset({b"eXIf", b"tEXt", b"iTXt", b"zTXt", b"tIME"})
_JPEG_DROP = frozenset({0xE1, 0xED, 0xFE})  # APP1 (EXIF/XMP), APP13 (Photoshop/IPTC), COM


def sniff_image(data: bytes) -> str | None:
    """Tipo pelo magic byte: `image/png`, `image/jpeg` ou None."""
    if data.startswith(_PNG_SIG):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    return None


def strip_png(data: bytes) -> bytes:
    """Remove `eXIf`, `tEXt`, `iTXt`, `zTXt` e `tIME`; os demais chunks seguem byte a byte (CRC incluso)."""
    if not data.startswith(_PNG_SIG):
        raise ValueError("not a png")
    out = bytearray(_PNG_SIG)
    pos, first, ended = len(_PNG_SIG), True, False
    while pos < len(data):
        if pos + 12 > len(data):
            raise ValueError("truncated png chunk")
        (length,) = struct.unpack(">I", data[pos:pos + 4])
        kind = data[pos + 4:pos + 8]
        end = pos + 12 + length
        if end > len(data):
            raise ValueError("truncated png chunk")
        if first and kind != b"IHDR":
            raise ValueError("png must start with IHDR")
        first = False
        if zlib.crc32(data[pos + 4:end - 4]) != struct.unpack(">I", data[end - 4:end])[0]:
            raise ValueError("bad png crc")
        if kind not in _PNG_DROP:
            out += data[pos:end]
        pos = end
        if kind == b"IEND":
            ended = True
            break
    if not ended:
        raise ValueError("png without IEND")
    return bytes(out)


def strip_jpeg(data: bytes) -> bytes:
    """Remove os segmentos APP1 (EXIF/XMP), APP13 e COM; o resto do stream (inclusive os dados da imagem) é mantido."""
    if not data.startswith(b"\xff\xd8\xff"):
        raise ValueError("not a jpeg")
    out = bytearray(b"\xff\xd8")
    pos, n = 2, len(data)
    while True:
        if pos + 2 > n:
            raise ValueError("truncated jpeg")
        if data[pos] != 0xFF:
            raise ValueError("bad jpeg marker")
        marker = data[pos + 1]
        if marker == 0xFF:  # preenchimento
            pos += 1
            continue
        if marker == 0xD9 or marker == 0xDA or marker == 0x00:
            if marker == 0x00:
                raise ValueError("bad jpeg marker")
            break
        if marker == 0x01 or 0xD0 <= marker <= 0xD8:
            out += data[pos:pos + 2]
            pos += 2
            continue
        if pos + 4 > n:
            raise ValueError("truncated jpeg")
        (length,) = struct.unpack(">H", data[pos + 2:pos + 4])
        end = pos + 2 + length
        if length < 2 or end > n:
            raise ValueError("bad jpeg segment")
        if marker not in _JPEG_DROP:
            out += data[pos:end]
        pos = end
    if b"\xff\xd9" not in data[pos:]:
        raise ValueError("jpeg without EOI")
    out += data[pos:]  # SOS + dados da imagem (ou EOI) intactos
    return bytes(out)


def sanitize_image(content_type: str, data: bytes) -> tuple[str, bytes]:
    """Valida tipo/tamanho/magic e remove metadados. Levanta `AttachmentError` (415/413/422)."""
    ctype = (content_type or "").split(";")[0].strip().lower()
    if ctype not in ATTACHMENT_TYPES:
        raise AttachmentError(415, "unsupported_type")
    if not data:
        raise AttachmentError(422, "empty")
    if len(data) > ATTACHMENT_MAX_BYTES:
        raise AttachmentError(413, "too_large")
    if sniff_image(data) != ctype:
        raise AttachmentError(422, "magic_mismatch")
    try:
        clean = strip_png(data) if ctype == "image/png" else strip_jpeg(data)
    except ValueError as exc:
        raise AttachmentError(422, f"invalid_image: {exc}") from exc
    return ctype, clean


@dataclass
class Attachment:
    id: str
    content_type: str
    data: bytes


def attachment_filename(index: int, content_type: str) -> str:
    return f"attachment-{index}.{ATTACHMENT_TYPES[content_type]}"


def attachment_entries(attachments: list[Attachment]) -> list[tuple[str, str, bytes]]:
    """`(filename, content_type, bytes)` com nomes `attachment-<n>.png|jpg` (n = 1..3, na ordem)."""
    return [(attachment_filename(i, a.content_type), a.content_type, a.data) for i, a in enumerate(attachments, 1)]



def build_context(manager: Any) -> dict[str, Any]:
    """Resumo sem segredos: contagens de sessões/agentes por status, CLIs/modelos em uso e canal de update."""
    by_status: dict[str, int] = {}
    clis: set[str] = set()
    models: set[str] = set()
    for agent in list(manager.agents.values()):
        by_status[agent.status] = by_status.get(agent.status, 0) + 1
        if agent.adapter:
            clis.add(str(agent.adapter))
        if agent.model and agent.model != "default":
            models.add(str(agent.model))
    workspaces = list(manager.workspaces.values())
    return {
        "sessions": {"total": len(workspaces), "open": sum(1 for w in workspaces if w.open)},
        "agents": {"total": sum(by_status.values()), "by_status": dict(sorted(by_status.items()))},
        "clis": sorted(clis),
        "models": sorted(models),
        "update_channel": manager.settings.general.update_channel,
    }


def build_meta(manager: Any, *, report_id: str, kind: str, description: str, error: dict[str, Any] | None,
               created_at: int | None = None,
               attachments: list[tuple[str, str, bytes]] | None = None) -> dict[str, Any]:
    return {
        "report_id": report_id,
        "kind": kind if kind in KINDS else "manual",
        "app_version": __version__,
        "platform": platform_tag(),
        "os_version": os_version(),
        "lang": manager._lang(),
        "created_at": int(created_at if created_at is not None else time.time()),
        "description": redact(description or "")[:DESCRIPTION_MAX],
        "error": error,
        "context": build_context(manager),
        "attachments": [{"filename": f, "content_type": c, "bytes": len(d)} for f, c, d in attachments or []],
    }


def build_files(meta: dict[str, Any], screenshot: bytes | None, log: str | None,
                attachments: list[tuple[str, str, bytes]] | None = None) -> list[tuple[str, tuple]]:
    """Partes do multipart como o contrato: `meta` (JSON), `screenshot` (PNG), `log` (texto) e 0..3 `attachments`
    (mesmo nome de campo repetido, `attachment-<n>.png|jpg`). Lista de pares porque o campo se repete."""
    entries = list(attachments or [])[:ATTACHMENT_MAX_COUNT]
    meta = {**meta, "attachments": [{"filename": f, "content_type": c, "bytes": len(d)} for f, c, d in entries]}
    files: list[tuple[str, tuple]] = [
        ("meta", (None, json.dumps(meta, ensure_ascii=False).encode("utf-8"), "application/json")),
    ]
    if screenshot and len(screenshot) <= SCREENSHOT_MAX_BYTES:
        files.append(("screenshot", ("screenshot.png", screenshot, "image/png")))
    if log:
        files.append(("log", ("app.log", log.encode("utf-8")[-LOG_MAX_BYTES:], "text/plain")))
    for filename, ctype, data in entries:
        files.append(("attachments", (filename, data, ctype)))
    return files


def active_token(lic: Any) -> str | None:
    """Token GEP1 da licença ativa (só leitura; None sem licença válida)."""
    try:
        if not lic.status().get("valid"):
            return None
        token = lic._load().get("token")
    except Exception:
        return None
    return token if isinstance(token, str) and token else None


# 413/422: o servidor recusou o conteúdo; reenviar o mesmo relatório nunca passa.
REJECTED_STATUSES = frozenset({413, 422})


async def post_report(files: list[tuple[str, tuple]], token: str, *,
                      client_factory: Callable[[], httpx.AsyncClient] | None = None) -> str | None:
    """`POST /v1/reports`. Devolve o id em 201; qualquer outra coisa levanta `ReportFailed`."""
    try:
        url = licensing.api_base() + "/v1/reports"
        async with (client_factory or licensing.new_client)() as client:
            async with client.stream("POST", url, files=files, headers={"Authorization": f"Bearer {token}"},
                                     timeout=UPLOAD_TIMEOUT, follow_redirects=False) as resp:
                status = resp.status_code
                body = await licensing.read_limited(resp, RESPONSE_LIMIT)
    except licensing.LicenseError as exc:
        raise ReportFailed(exc.code) from exc
    except (httpx.HTTPError, OSError, asyncio.TimeoutError) as exc:
        raise ReportFailed(type(exc).__name__) from exc
    if status != 201:
        if status in REJECTED_STATUSES:
            raise ReportRejected(f"http_{status}")
        raise ReportFailed(f"http_{status}")
    try:
        data = licensing.loads_strict(body)
        rid = data.get("id") if isinstance(data, dict) else None
    except (ValueError, UnicodeDecodeError, RecursionError):
        rid = None
    return rid if isinstance(rid, str) else ""


class ReportFailed(Exception):
    """Envio sem 201 (rede, 401/404/413/422/429/5xx…); o relatório vai para a fila."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class ReportRejected(ReportFailed):
    """413/422: relatório recusado de forma definitiva; é descartado, sem fila nem nova tentativa."""


class ReportsDisabled(Exception):
    """A API remota está desligada (`features.REMOTE_API_ENABLED`): não há para onde enviar."""

    code = "reports_disabled"

    def to_dict(self, lang: str) -> dict[str, str]:
        return {"code": self.code, "message":
                "Sending reports is turned off in this version of Geppetto. Nothing was sent." if lang == "en"
                else "O envio de relatórios está desligado nesta versão do Geppetto. Nada foi enviado."}


class ReportQueue:
    """Relatórios pendentes em `~/.geppetto/reports/<id>/` (`meta.json`, `screenshot.png`, `log.txt`, `attachment-<n>.png|jpg`, `state.json`)."""

    def __init__(self, root: Path | None = None) -> None:
        self._root = root

    @property
    def root(self) -> Path:
        return ensure_private_dir(self._root or home_dir() / "reports")

    def dir_of(self, report_id: str) -> Path:
        if not _ID_RE.match(report_id):
            raise ValueError("invalid report id")
        return self.root / report_id

    def save(self, meta: dict[str, Any], screenshot: bytes | None, log: str | None, attempts: int = 1,
             attachments: list[tuple[str, str, bytes]] | None = None) -> None:
        folder = ensure_private_dir(self.dir_of(meta["report_id"]))
        for filename, _ctype, data in attachments or []:
            if _ATTACHMENT_FILE_RE.match(filename):
                write_private_bytes(folder / filename, data)
        write_private_text(folder / "meta.json", json.dumps(meta, ensure_ascii=False))
        if screenshot:
            write_private_bytes(folder / "screenshot.png", screenshot)
        if log:
            write_private_text(folder / "log.txt", log)
        write_private_text(folder / "state.json", json.dumps({"attempts": attempts}))
        self.prune()

    def ids(self) -> list[str]:
        """Pendentes do mais antigo ao mais novo."""
        items: list[tuple[int, str]] = []
        for entry in self.root.iterdir():
            if entry.is_dir() and _ID_RE.match(entry.name):
                try:
                    created = int(json.loads((entry / "meta.json").read_text("utf-8")).get("created_at", 0))
                except (OSError, ValueError, AttributeError):
                    created = 0
                items.append((created, entry.name))
        return [name for _created, name in sorted(items)]

    def load(self, report_id: str) -> tuple[dict[str, Any], bytes | None, str | None, int] | None:
        folder = self.dir_of(report_id)
        try:
            meta = json.loads((folder / "meta.json").read_text("utf-8"))
            if not isinstance(meta, dict):
                return None
        except (OSError, ValueError):
            return None
        shot = log = None
        try:
            shot = (folder / "screenshot.png").read_bytes()
        except OSError:
            pass
        try:
            log = (folder / "log.txt").read_text("utf-8")
        except OSError:
            pass
        try:
            attempts = int(json.loads((folder / "state.json").read_text("utf-8")).get("attempts", 0))
        except (OSError, ValueError, AttributeError):
            attempts = 0
        return meta, shot, log, attempts

    def load_attachments(self, report_id: str, meta: dict[str, Any]) -> list[tuple[str, str, bytes]]:
        """Anexos gravados do relatório, na ordem de `meta["attachments"]` (arquivos ausentes/inválidos saem)."""
        folder = self.dir_of(report_id)
        out: list[tuple[str, str, bytes]] = []
        listed = meta.get("attachments")
        for item in (listed if isinstance(listed, list) else [])[:ATTACHMENT_MAX_COUNT]:
            name = item.get("filename") if isinstance(item, dict) else None
            if not isinstance(name, str) or not _ATTACHMENT_FILE_RE.match(name):
                continue
            try:
                data = (folder / name).read_bytes()
            except OSError:
                continue
            ctype = sniff_image(data)
            if ctype and len(data) <= ATTACHMENT_MAX_BYTES and name.endswith(ATTACHMENT_TYPES[ctype]):
                out.append((name, ctype, data))
        return out

    def set_attempts(self, report_id: str, attempts: int) -> None:
        write_private_text(self.dir_of(report_id) / "state.json", json.dumps({"attempts": attempts}))

    def delete(self, report_id: str) -> None:
        shutil.rmtree(self.dir_of(report_id), ignore_errors=True)

    def prune(self) -> None:
        ids = self.ids()
        for old in ids[:-MAX_PENDING] if len(ids) > MAX_PENDING else []:
            self.delete(old)


@dataclass
class Draft:
    id: str
    kind: str
    error: dict[str, Any] | None
    screenshot: bytes | None
    created_at: float
    attachments: list[Attachment] = field(default_factory=list)


class BugReportService:
    """Rascunhos em memória (a captura só vira arquivo se o envio falhar) + fila + reenvio."""

    def __init__(self, manager: Any, license_manager: Any, queue: ReportQueue | None = None,
                 client_factory: Callable[[], httpx.AsyncClient] | None = None) -> None:
        self.manager = manager
        self.lic = license_manager
        self.queue = queue or ReportQueue()
        self.client_factory = client_factory
        self._drafts: dict[str, Draft] = {}
        self._resend_lock = asyncio.Lock()

    # ------------------------------------------------------------------ captura
    async def _grab(self) -> bytes | None:
        capture = getattr(self.manager, "capture_window", None)
        if capture is None:
            return None  # sem webview nativo (dev no navegador / headless)
        try:
            png = await asyncio.to_thread(capture, CAPTURE_WIDTH)
        except Exception:
            logger.warning("captura da janela falhou", exc_info=True)
            return None
        if png and len(png) > SCREENSHOT_MAX_BYTES:
            try:  # reduz a escala quando o desktop sabe fazê-lo (macOS); senão segue sem imagem
                png = await asyncio.to_thread(capture, CAPTURE_WIDTH // 2)
            except Exception:
                png = None
        if not png or not png.startswith(b"\x89PNG") or len(png) > SCREENSHOT_MAX_BYTES:
            return None
        return png

    def _expire(self) -> None:
        now = time.time()
        for rid in [r for r, d in self._drafts.items() if now - d.created_at > DRAFT_TTL]:
            del self._drafts[rid]
        while len(self._drafts) >= MAX_DRAFTS:
            del self._drafts[min(self._drafts, key=lambda r: self._drafts[r].created_at)]

    async def capture(self, kind: str, error: Any) -> dict[str, Any]:
        png = await self._grab()
        self._expire()
        draft = Draft(str(uuid.uuid4()), kind if kind in KINDS else "manual", clean_error(error), png, time.time())
        self._drafts[draft.id] = draft
        return {"id": draft.id, "has_screenshot": png is not None}

    def screenshot(self, report_id: str) -> bytes | None:
        draft = self._drafts.get(report_id)
        return draft.screenshot if draft else None

    def has(self, report_id: str) -> bool:
        return report_id in self._drafts

    def add_attachment(self, report_id: str, content_type: str, data: bytes) -> dict[str, Any]:
        draft = self._drafts.get(report_id)
        if draft is None:
            raise KeyError("report not found")
        if len(draft.attachments) >= ATTACHMENT_MAX_COUNT:
            raise AttachmentError(409, "too_many")
        ctype, clean = sanitize_image(content_type, data)
        att = Attachment(uuid.uuid4().hex, ctype, clean)
        draft.attachments.append(att)
        return {"attachment_id": att.id, "content_type": ctype, "bytes": len(clean)}

    def remove_attachment(self, report_id: str, attachment_id: str) -> bool:
        draft = self._drafts.get(report_id)
        if draft is None:
            raise KeyError("report not found")
        before = len(draft.attachments)
        draft.attachments = [a for a in draft.attachments if a.id != attachment_id]
        return len(draft.attachments) != before

    def discard(self, report_id: str) -> None:
        self._drafts.pop(report_id, None)

    # ------------------------------------------------------------------ envio
    async def send(self, report_id: str, description: str = "", include_log: bool = True,
                   include_screenshot: bool = True) -> dict[str, Any]:
        if not features.REMOTE_API_ENABLED:
            raise ReportsDisabled
        draft = self._drafts.get(report_id)
        if draft is None:
            raise KeyError("report not found")
        entries = attachment_entries(draft.attachments)
        meta = build_meta(self.manager, report_id=draft.id, kind=draft.kind, description=description,
                          error=draft.error, created_at=int(draft.created_at), attachments=entries)
        shot = draft.screenshot if include_screenshot else None
        log = await asyncio.to_thread(tail_log, home_dir() / "app.log") if include_log else None
        self._drafts.pop(report_id, None)
        token = await asyncio.to_thread(active_token, self.lic)
        if token:
            try:
                rid = await post_report(build_files(meta, shot, log, entries), token,
                                     client_factory=self.client_factory)
                return {"status": "sent", "id": rid or None}
            except ReportRejected as exc:
                logger.warning("relatório descartado: servidor recusou (%s)", exc.reason)
                await asyncio.to_thread(self.queue.delete, report_id)
                return {"status": "rejected"}
            except ReportFailed as exc:
                logger.info("envio do relatório falhou (%s); guardado para reenvio", exc.reason)
        await asyncio.to_thread(self.queue.save, meta, shot, log, 1, entries)
        return {"status": "queued"}

    async def resend_pending(self) -> int:
        """Reenvia os pendentes (precisa de licença ativa). Devolve quantos foram aceitos (201)."""
        if not features.REMOTE_API_ENABLED:
            return 0  # sai antes da fila: as tentativas falhas acabariam apagando os pendentes
        async with self._resend_lock:
            token = await asyncio.to_thread(active_token, self.lic)
            if not token:
                return 0
            sent = 0
            for rid in await asyncio.to_thread(self.queue.ids):
                loaded = await asyncio.to_thread(self.queue.load, rid)
                if loaded is None:
                    await asyncio.to_thread(self.queue.delete, rid)
                    continue
                meta, shot, log, attempts = loaded
                entries = await asyncio.to_thread(self.queue.load_attachments, rid, meta)
                if attempts >= MAX_ATTEMPTS:
                    await asyncio.to_thread(self.queue.delete, rid)
                    continue
                try:
                    await post_report(build_files(meta, shot, log, entries), token,
                                      client_factory=self.client_factory)
                except ReportRejected as exc:
                    logger.warning("relatório pendente %s descartado: servidor recusou (%s)", rid, exc.reason)
                    await asyncio.to_thread(self.queue.delete, rid)
                    continue
                except ReportFailed as exc:
                    await asyncio.to_thread(self.queue.set_attempts, rid, attempts + 1)
                    if attempts + 1 >= MAX_ATTEMPTS:
                        await asyncio.to_thread(self.queue.delete, rid)
                    if exc.reason in ("ConnectError", "ConnectTimeout", "http_401", "http_429"):
                        break  # sem rede/licença/limite: não adianta insistir nos demais agora
                    continue
                await asyncio.to_thread(self.queue.delete, rid)
                sent += 1
            return sent

    async def resend_forever(self) -> None:
        await asyncio.sleep(30)
        while True:
            try:
                await self.resend_pending()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.debug("reenvio de relatórios falhou", exc_info=True)
            await asyncio.sleep(RESEND_INTERVAL)
