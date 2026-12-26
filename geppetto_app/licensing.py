"""
Licenciamento comercial do Geppetto Desktop (lado cliente).

Só vale com `features.REMOTE_API_ENABLED = True`. Com False (padrão da base aberta) o app usa `OpenLicense`:
tudo licenciado, `license.json` intocado e `api_base()` recusando, então nenhuma requisição sai para a API.

Modelo (decisões fechadas):

- A licença é um token assinado offline com Ed25519 e verificado localmente com as chaves públicas
  embutidas, indexadas por `kid` para permitir rotação. São DOIS chaveiros separados: `LICENSE_KEYS`
  (só tokens GEP1) e `RESPONSE_KEYS` (só envelopes GEPR1); cada verificação aceita apenas o seu, então
  a chave que assina respostas da API não emite licença e vice-versa. Não há segredo no app.
- O token é emitido para UM machine id (`mid`). O cliente ativa num portal web: cola o machine id que
  o app mostra (`GEP-XXXX-XXXX-XXXX-XXXX`) e baixa o token, que cola de volta no app.
- A API remota é SÓ GET (o app nunca faz POST/PUT/DELETE nela). Aqui ela só serve para revalidar o
  status (`GET /v1/licenses/{lid}/status`) a cada 24 h, em background. Offline, o token vale até `exp`.
  Toda GET leva `nonce` aleatório na query, que o payload assinado precisa ecoar (anti-replay), e o
  `iat` da resposta precisa estar entre 3600 s no passado e 600 s no futuro.

Formato do token: ``GEP1.<payload_b64url>.<sig_b64url>`` (base64url sem padding). A assinatura cobre os
bytes ASCII de ``GEP1.<payload_b64url>``. Payload JSON: ``v`` (=1), ``kid``, ``lid`` (ULID), ``plan``
("trial"|"pro"), ``email``, ``mid``, ``seats``, ``iat``, ``nbf``, ``exp`` (epoch s), ``ent`` (lista de str).
O ``lid`` é um ULID (Crockford base32, 26 caracteres). JSON com chaves duplicadas é rejeitado em todo lugar.

Respostas da API: envelope ``{"payload": b64url(json), "kid": str, "sig": b64url}`` com assinatura sobre
``GEPR1.<payload b64url>`` (prefixo de domínio diferente do token: uma assinatura não serve no outro
contexto). Todo payload tem ``iat``, ``type`` e ``nonce`` (eco do pedido).

Sem licença ativa o app não abre nenhum CLI (nem Remote Control): `server.create_app` confere o estado
antes de restaurar as sessões e responde 403 nas rotas de sessões/agentes e na ponte MCP (`spawn`/`send`);
`/api/license*`, configurações e detecção seguem abertas. O estado também é exposto em `GET /api/license`.

Segurança: a verificação de assinatura é só da biblioteca `cryptography` (sem comparação manual); o token
e o e-mail nunca vão para log nem para URL; o id bruto de hardware nunca sai da máquina (só o hash).
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, urlsplit

import httpx

from . import __version__, features
from .paths import home_dir

try:  # a dependência está no requirements; sem ela o app abre, mas nenhuma licença é aceita
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
except ImportError:  # pragma: no cover - ambiente sem a dependência
    InvalidSignature = None  # type: ignore[assignment,misc]
    Ed25519PublicKey = None  # type: ignore[assignment,misc]

logger = logging.getLogger(__name__)

# ------------------------------------------------------------------ configuração
#: Base da API pública (só GET). Sobreposta por GEPPETTO_API_URL (https; http só em 127.0.0.1/localhost),
#: que é ignorada em build congelado, a não ser com GEPPETTO_DEV=1.
API_BASE = "https://api.lenstech.com.br"

#: Chaves públicas Ed25519, {kid: base64 padrão dos 32 bytes crus}. As reais serão coladas aqui quando
#: forem geradas (as privadas ficam só no servidor; NUNCA comitar chave privada). Entradas que não
#: decodificam para 32 bytes são ignoradas, então os placeholders abaixo não aceitam nada.
#: `LICENSE_KEYS` só verifica tokens GEP1; `RESPONSE_KEYS` só verifica envelopes GEPR1 da API.
LICENSE_KEYS: dict[str, str] = {
    "l1": "EazZAuW1ImvLr0fmquNqXn_kZpVd7NQwLC0OGO819ws",
}
RESPONSE_KEYS: dict[str, str] = {
    "r1": "2QYYS1ToQOsUC1vgl7TykfBNb4MYfJ82G_aYr2des2U",
}

TOKEN_PREFIX = "GEP1"
RESPONSE_PREFIX = "GEPR1"
TOKEN_VERSION = 1
MAX_TOKEN_BYTES = 4096
MAX_RESPONSE_BYTES = 64 * 1024
CLOCK_SKEW = 300  # tolerância de relógio no nbf
CLOCK_ROLLBACK_TOLERANCE = 600  # tolerância para recuo do relógio do sistema
#: Prazo máximo sem contato online válido. Fixo no código: sem override por env, settings, arquivo ou DEV.
MAX_OFFLINE_SECONDS = 7 * 86400
MAX_IAT_FUTURE = 600  # resposta com iat mais de 10 min no futuro é rejeitada
MAX_IAT_AGE = 3600  # resposta com iat mais de 1 h no passado é rejeitada
HTTP_TIMEOUT = 5.0  # por operação (conectar, ler um bloco…)
REQUEST_DEADLINE = 15.0  # prazo total de uma GET, do envio ao último byte
NONCE_BYTES = 16
MACHINE_ID_RETRY = 300  # após falha do id de hardware, tenta de novo só depois disso (s)
RECHECK_INTERVAL = 30  # short-polling de status/revogação/liberação (s)
RECHECK_POLL = 30
RECHECK_BACKOFF_MAX = 300  # teto do recuo enquanto a API está inalcançável (s); online segue em RECHECK_POLL
TELEMETRY_INTERVAL = 3600  # v/platform/uptime_s só vão ao servidor a cada 1 h
PLANS = ("trial", "pro")
REMOTE_STATUSES = ("active", "revoked", "expired", "released")
MACHINE_ID_DOMAIN = "geppetto-mid-v1:"

_B64URL = re.compile(r"[A-Za-z0-9_-]*")
_LID = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}\Z")
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "geppetto-api.test"}
#: Erros que contam como "a API não respondeu" (rede/DNS/timeout): só eles permitem fallback.
NETWORK_ERRORS = (httpx.ConnectError, httpx.TimeoutException)

#: Serializa toda gravação de license.json (install, remove e o reler→comparar→salvar do refresh).
_FILE_LOCK = threading.Lock()


class LicenseError(Exception):
    """Falha de verificação com `code` estável (exposto na API local e usado pela interface)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message}


_EN_MESSAGES = {
    "base64url inválido": "invalid base64url",
    "base64url não canônico": "non-canonical base64url",
    "biblioteca de criptografia ausente": "cryptography library missing",
    "chave de assinatura desconhecida": "unknown signing key",
    "assinatura inválida": "invalid signature",
    "JSON inválido": "invalid JSON",
    "token ausente ou inválido": "missing or invalid token",
    "token ausente": "missing token",
    "token com caracteres inválidos": "token has invalid characters",
    "formato de token inválido": "invalid token format",
    "prefixo de token desconhecido": "unknown token prefix",
    "versão de token não suportada": "unsupported token version",
    "claims ausentes ou com tipo inválido": "claims missing or of invalid type",
    "plano desconhecido": "unknown plan",
    "lid inválido": "invalid lid",
    "licença ainda não é válida": "license is not valid yet",
    "licença expirada": "license expired",
    "licença emitida para outra máquina": "license issued for another machine",
    "resposta inválida": "invalid response",
    "envelope incompleto": "incomplete envelope",
    "tipo de resposta inesperado": "unexpected response type",
    "iat ausente": "missing iat",
    "resposta emitida no futuro": "response issued in the future",
    "resposta antiga demais": "response too old",
    "a resposta não corresponde ao pedido": "the response does not match the request",
    "a API remota está desligada nesta versão": "the remote API is turned off in this version",
    "URL da API inválida": "invalid API URL",
    "URL da API não pode ter usuário, query ou fragmento": "API URL cannot have user, query or fragment",
    "URL da API precisa ser https": "API URL must be https",
    "resposta comprimida não é aceita": "compressed response is not accepted",
    "resposta grande demais": "response too large",
    "licença revogada": "license revoked",
    "licença expirada no servidor": "license expired on the server",
    "Este dispositivo foi liberado no portal. Reative esta máquina para continuar.":
        "This device was released in the portal. Reactivate this machine to continue.",
    "Relógio do sistema recuou. Conecte-se à internet para sincronizar.":
        "The system clock went back. Connect to the internet to sync.",
    "Relógio do sistema recuou. Conecte-se à internet para revalidar a licença.":
        "The system clock went back. Connect to the internet to revalidate the license.",
    "não foi possível ler o identificador desta máquina": "could not read this machine's identifier",
    "Conecte-se à internet para revalidar a licença.": "Connect to the internet to revalidate the license.",
}


def localize_message(message: str, lang: str) -> str:
    """Texto de erro de licença no idioma efetivo (`en`); pt-BR devolve o original."""
    if lang != "en":
        return message
    if message in _EN_MESSAGES:
        return _EN_MESSAGES[message]
    m = re.fullmatch(r"token maior que (\d+) bytes", message)
    return f"token larger than {m.group(1)} bytes" if m else message


def localize_error(err: Any, lang: str) -> Any:
    """Copia `{"code","message"}` com a mensagem traduzida; outros valores passam intactos."""
    if isinstance(err, dict) and isinstance(err.get("message"), str):
        return {**err, "message": localize_message(err["message"], lang)}
    return err


def localize_status(status: dict, lang: str) -> dict:
    """Resposta de `LicenseManager.status` com `error`/`machine_id_error` no idioma efetivo."""
    if lang != "en" or not isinstance(status, dict):
        return status
    out = dict(status)
    for key in ("error", "machine_id_error"):
        if key in out:
            out[key] = localize_error(out[key], lang)
    return out


class MachineIdError(LicenseError):
    """O id de hardware não pôde ser lido (macOS/Windows não caem no arquivo de fallback)."""

    def __init__(self, message: str = "não foi possível ler o identificador desta máquina") -> None:
        super().__init__("machine_id_unavailable", message)


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"chave duplicada: {key!r}")
        out[key] = value
    return out


def loads_strict(raw: bytes) -> Any:
    """`json.loads` que rejeita chaves duplicadas (ValueError), para não haver duas leituras do mesmo JSON."""
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_no_duplicates)


# ------------------------------------------------------------------ base64url e chaves
def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(text: str, code: str = "bad_format") -> bytes:
    """base64url canônico, sem padding; qualquer desvio (inclusive bits de sobra) vira `LicenseError(code)`."""
    if not isinstance(text, str) or not _B64URL.fullmatch(text) or len(text) % 4 == 1:
        raise LicenseError(code, "base64url inválido")
    try:
        data = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (binascii.Error, ValueError) as exc:
        raise LicenseError(code, "base64url inválido") from exc
    if b64url_encode(data) != text:  # bits de sobra no último caractere: duas grafias do mesmo dado
        raise LicenseError(code, "base64url não canônico")
    return data


def load_public_keys(raw: dict[str, str]) -> dict[str, Any]:
    """{kid: Ed25519PublicKey} de um chaveiro; entradas inválidas (placeholder) são descartadas.

    Aceita base64url sem padding (43 chars) ou base64 padrão (com =, +, /), exigindo exatamente 32 bytes.
    """
    if Ed25519PublicKey is None or not isinstance(raw, dict):
        return {}
    out: dict[str, Any] = {}
    for kid, value in raw.items():
        if not isinstance(value, str):
            continue
        v = value.strip()
        key_bytes: bytes | None = None
        try:
            pad = "=" * (-len(v) % 4)
            b = base64.urlsafe_b64decode((v + pad).encode("ascii"))
            if len(b) == 32:
                key_bytes = b
        except (binascii.Error, ValueError):
            pass
        if key_bytes is None:
            try:
                b = base64.b64decode(v, validate=True)
                if len(b) == 32:
                    key_bytes = b
            except (binascii.Error, ValueError):
                pass
        if key_bytes is not None:
            try:
                out[str(kid)] = Ed25519PublicKey.from_public_bytes(key_bytes)
            except Exception:
                continue
    return out


def _verify_sig(keys: dict[str, Any], kid: Any, signed: bytes, sig: bytes) -> None:
    if Ed25519PublicKey is None:
        raise LicenseError("crypto_unavailable", "biblioteca de criptografia ausente")
    if not isinstance(kid, str) or kid not in keys:
        raise LicenseError("unknown_kid", "chave de assinatura desconhecida")
    if len(sig) != 64:
        raise LicenseError("bad_signature", "assinatura inválida")
    try:
        keys[kid].verify(sig, signed)  # comparação feita só pela biblioteca
    except InvalidSignature as exc:
        raise LicenseError("bad_signature", "assinatura inválida") from exc


def _is_int(value: Any) -> bool:
    return type(value) is int  # bool não conta


def _json_object(raw: bytes, code: str) -> dict[str, Any]:
    try:
        data = loads_strict(raw)
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise LicenseError(code, "JSON inválido") from exc
    if not isinstance(data, dict):
        raise LicenseError(code, "JSON inválido")
    return data


# ------------------------------------------------------------------ token de licença
@dataclass(frozen=True)
class License:
    kid: str
    lid: str
    plan: str
    email: str
    mid: str
    seats: int
    iat: int
    nbf: int
    exp: int
    ent: list[str] = field(default_factory=list)


def normalize_machine_id(value: str) -> str:
    return str(value or "").strip().upper()


def verify_token(token: Any, machine_id: str, *, keys: dict[str, Any] | None = None,
                 now: float | None = None) -> License:
    """Valida o token e devolve as claims; `LicenseError` com código estável se inválido.

    `keys` (padrão: `LICENSE_KEYS`) é o chaveiro de licenças; o de respostas nunca vale aqui.
    """
    if not isinstance(token, str):
        raise LicenseError("bad_format", "token ausente ou inválido")
    token = token.strip()
    if not token:
        raise LicenseError("bad_format", "token ausente")
    if len(token.encode("utf-8")) > MAX_TOKEN_BYTES:  # antes de qualquer decodificação
        raise LicenseError("too_large", f"token maior que {MAX_TOKEN_BYTES} bytes")
    if not token.isascii():
        raise LicenseError("bad_format", "token com caracteres inválidos")
    parts = token.split(".")
    if len(parts) != 3:
        raise LicenseError("bad_format", "formato de token inválido")
    prefix, payload_b64, sig_b64 = parts
    if prefix != TOKEN_PREFIX:
        raise LicenseError("bad_format", "prefixo de token desconhecido")
    claims = _json_object(b64url_decode(payload_b64), "bad_format")
    sig = b64url_decode(sig_b64, "bad_signature")
    _verify_sig(load_public_keys(LICENSE_KEYS) if keys is None else keys, claims.get("kid"),
                f"{TOKEN_PREFIX}.{payload_b64}".encode("ascii"), sig)

    if claims.get("v") != TOKEN_VERSION or not _is_int(claims.get("v")):
        raise LicenseError("unsupported_version", "versão de token não suportada")
    str_fields = ("kid", "lid", "plan", "email", "mid")
    int_fields = ("seats", "iat", "nbf", "exp")
    ent = claims.get("ent")
    if (any(not isinstance(claims.get(k), str) for k in str_fields)
            or any(not _is_int(claims.get(k)) for k in int_fields)
            or not isinstance(ent, list) or any(not isinstance(e, str) for e in ent)):
        raise LicenseError("bad_format", "claims ausentes ou com tipo inválido")
    if claims["plan"] not in PLANS:
        raise LicenseError("bad_format", "plano desconhecido")
    if not _LID.match(claims["lid"]):
        raise LicenseError("bad_format", "lid inválido")

    current = time.time() if now is None else now
    if current < claims["nbf"] - CLOCK_SKEW:
        raise LicenseError("not_yet_valid", "licença ainda não é válida")
    if current >= claims["exp"]:
        raise LicenseError("expired", "licença expirada")
    if normalize_machine_id(claims["mid"]) != normalize_machine_id(machine_id):
        raise LicenseError("wrong_machine", "licença emitida para outra máquina")
    return License(kid=claims["kid"], lid=claims["lid"], plan=claims["plan"], email=claims["email"],
                   mid=claims["mid"], seats=claims["seats"], iat=claims["iat"], nbf=claims["nbf"],
                   exp=claims["exp"], ent=list(ent))


# ------------------------------------------------------------------ envelope assinado da API
def verify_envelope(data: Any, expected_type: str | tuple[str, ...], *, nonce: str | None,
                    keys: dict[str, Any] | None = None, now: float | None = None,
                    check_nonce: bool = True, check_iat: bool = True) -> dict[str, Any]:
    """Valida `{"payload","kid","sig"}` e devolve o payload; `LicenseError` se algo não confere.

    `keys` (padrão: `RESPONSE_KEYS`) é o chaveiro de respostas. O payload precisa ecoar o `nonce` enviado
    e ter `iat` entre `MAX_IAT_AGE` s no passado e `MAX_IAT_FUTURE` s no futuro.
    `check_nonce=False`/`check_iat=False` só servem para reverificar um envelope JÁ aceito e guardado em disco
    (nonce e janela de `iat` foram conferidos no recebimento); a assinatura e o tipo seguem obrigatórios.
    """
    if not isinstance(data, dict):
        raise LicenseError("bad_response", "resposta inválida")
    payload_b64, kid, sig_b64 = data.get("payload"), data.get("kid"), data.get("sig")
    if not isinstance(payload_b64, str) or not isinstance(sig_b64, str) or not payload_b64.isascii():
        raise LicenseError("bad_response", "envelope incompleto")
    raw = b64url_decode(payload_b64, "bad_response")
    sig = b64url_decode(sig_b64, "bad_signature")
    _verify_sig(load_public_keys(RESPONSE_KEYS) if keys is None else keys, kid,
                f"{RESPONSE_PREFIX}.{payload_b64}".encode("ascii"), sig)
    payload = _json_object(raw, "bad_response")
    expected = (expected_type,) if isinstance(expected_type, str) else tuple(expected_type)
    if payload.get("type") not in expected:
        raise LicenseError("bad_type", "tipo de resposta inesperado")
    iat = payload.get("iat")
    if not _is_int(iat):
        raise LicenseError("bad_response", "iat ausente")
    current = time.time() if now is None else now
    if check_iat and iat > current + MAX_IAT_FUTURE:
        raise LicenseError("iat_in_future", "resposta emitida no futuro")
    if check_iat and iat < current - MAX_IAT_AGE:
        raise LicenseError("stale_response", "resposta antiga demais")
    if not check_nonce:
        return payload
    echoed = payload.get("nonce")
    if not isinstance(nonce, str) or not nonce or not isinstance(echoed, str) \
            or not hmac.compare_digest(echoed.encode("utf-8"), nonce.encode("utf-8")):
        raise LicenseError("bad_nonce", "a resposta não corresponde ao pedido")
    return payload


def api_base() -> str:
    """Base da API: `GEPPETTO_API_URL` ou `API_BASE`.

    A variável é ignorada em build congelado (`sys.frozen`), a não ser com `GEPPETTO_DEV=1`. Exige https
    (http só em 127.0.0.1/localhost) e recusa usuário/senha, query e fragmento.

    Todo acesso à API passa por aqui: com `features.REMOTE_API_ENABLED` False levanta `remote_api_disabled`.
    """
    if not features.REMOTE_API_ENABLED:
        raise LicenseError("remote_api_disabled", "a API remota está desligada nesta versão")
    override = os.environ.get("GEPPETTO_API_URL")
    if getattr(sys, "frozen", False) and os.environ.get("GEPPETTO_DEV") != "1":
        override = None
    base = (override or API_BASE).strip().rstrip("/")
    try:
        parts = urlsplit(base)
        parts.port  # noqa: B018 - valida a porta (ValueError se inválida)
    except ValueError as exc:
        raise LicenseError("bad_api_url", "URL da API inválida") from exc
    if parts.username is not None or parts.password is not None or "@" in parts.netloc \
            or parts.query or parts.fragment or "?" in base or "#" in base:
        raise LicenseError("bad_api_url", "URL da API não pode ter usuário, query ou fragmento")
    if parts.scheme == "https" and parts.hostname:
        return base
    if parts.scheme == "http" and parts.hostname in _LOCAL_HOSTS:
        return base
    raise LicenseError("bad_api_url", "URL da API precisa ser https")


def new_client(**kwargs: Any) -> httpx.AsyncClient:
    """Cliente da API: timeout curto, sem redirecionamentos, TLS verificado (padrão) e sem compressão
    (`Accept-Encoding: identity`: o limite de tamanho vale sobre os bytes que chegam, sem bomba de gzip)."""
    return httpx.AsyncClient(timeout=HTTP_TIMEOUT, follow_redirects=False,
                             headers={"User-Agent": f"Geppetto/{__version__}", "Accept-Encoding": "identity"},
                             **kwargs)


class Unreachable(Exception):
    """A API não respondeu (rede, DNS, timeout ou prazo total): o chamador pode usar fallback.

    Status HTTP diferente de 200 NÃO é isto: vira `LicenseError("http_status")`, sem fallback.
    """


def new_nonce() -> str:
    return b64url_encode(secrets.token_bytes(NONCE_BYTES))


async def read_limited(response: httpx.Response, limit: int = MAX_RESPONSE_BYTES) -> bytes:
    """Corpo cru (sem descompressão) até `limit` bytes; compressão é recusada, não decodificada."""
    encoding = response.headers.get("content-encoding", "").strip().lower()
    if encoding not in ("", "identity"):
        raise LicenseError("bad_encoding", "resposta comprimida não é aceita")
    declared = response.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise LicenseError("too_large", "resposta grande demais")
    if response.is_stream_consumed:  # corpo já em memória (transporte em memória): sem codificação, é o bruto
        if len(response.content) > limit:
            raise LicenseError("too_large", "resposta grande demais")
        return response.content
    body = bytearray()
    async for chunk in response.aiter_raw():
        body.extend(chunk)
        if len(body) > limit:
            raise LicenseError("too_large", "resposta grande demais")
    return bytes(body)


async def fetch_json(client: httpx.AsyncClient, url: str, *, params: dict[str, str] | None = None,
                     limit: int = MAX_RESPONSE_BYTES, headers: dict[str, str] | None = None,
                     deadline: float | None = None) -> Any:
    """GET limitado em tamanho e em tempo total (`REQUEST_DEADLINE`).

    `Unreachable` só para rede/DNS/timeout/prazo estourado; `LicenseError` para status != 200, outros erros
    de transporte, compressão, tamanho, JSON inválido ou com chaves duplicadas.
    """
    async def get() -> bytes:
        async with client.stream("GET", url, params=params, headers=headers, follow_redirects=False) as resp:
            if resp.status_code != 200:
                raise LicenseError("http_status", f"HTTP {resp.status_code}")
            return await read_limited(resp, limit)

    try:
        raw = await asyncio.wait_for(get(), REQUEST_DEADLINE if deadline is None else deadline)
    except asyncio.TimeoutError as exc:
        raise Unreachable("prazo total esgotado") from exc
    except NETWORK_ERRORS as exc:
        raise Unreachable(type(exc).__name__) from exc
    except httpx.HTTPError as exc:  # resposta truncada, protocolo inválido…: não é "sem rede"
        raise LicenseError("transport_error", type(exc).__name__) from exc
    try:
        return loads_strict(raw)
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise LicenseError("bad_response", "JSON inválido") from exc


async def fetch_signed_raw(client: httpx.AsyncClient, path: str, expected_type: str | tuple[str, ...], *,
                           params: dict[str, str] | None = None, keys: dict[str, Any] | None = None,
                           now: float | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """Como `fetch_signed`, mas devolve também o envelope `GEPR1` bruto `{payload, kid, sig}` já aceito."""
    nonce = new_nonce()
    data = await fetch_json(client, api_base() + path, params={**(params or {}), "nonce": nonce})
    payload = verify_envelope(data, expected_type, nonce=nonce, keys=keys, now=now)
    return payload, {k: data[k] for k in ("payload", "kid", "sig")}


async def fetch_signed(client: httpx.AsyncClient, path: str, expected_type: str | tuple[str, ...], *,
                       params: dict[str, str] | None = None, keys: dict[str, Any] | None = None,
                       now: float | None = None) -> dict[str, Any]:
    """GET na API com `nonce` novo na query + verificação do envelope assinado (que precisa ecoá-lo)."""
    payload, _ = await fetch_signed_raw(client, path, expected_type, params=params, keys=keys, now=now)
    return payload


# ------------------------------------------------------------------ machine id
IOREG = "/usr/sbin/ioreg"  # caminho absoluto: nada do PATH do usuário


def _macos_platform_uuid() -> str | None:
    from .proc import run_hidden

    try:
        out = run_hidden([IOREG, "-rd1", "-c", "IOPlatformExpertDevice"],
                         capture_output=True, text=True, timeout=5)
    except Exception as exc:  # OSError, subprocess.TimeoutExpired…
        logger.debug("ioreg falhou: %s", type(exc).__name__)
        return None
    match = re.search(r'"IOPlatformUUID"\s*=\s*"([^"]+)"', out.stdout or "")
    return match.group(1) if match else None


def _windows_machine_guid() -> str | None:
    try:
        import winreg  # type: ignore[import-not-found]

        flags = winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0)
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0, flags) as key:
            value, _ = winreg.QueryValueEx(key, "MachineGuid")
        return str(value)
    except (ImportError, OSError):
        return None


def _linux_machine_id() -> str | None:
    for path in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        try:
            value = Path(path).read_text(encoding="ascii").strip()
        except (OSError, UnicodeDecodeError):
            continue
        if value:
            return value
    return None


def _fallback_id() -> str:
    """Último recurso: um UUID aleatório gravado em ~/.geppetto/machine-id.

    É estável enquanto esse arquivo existir; apagar a pasta ~/.geppetto gera outro id e exige
    reemitir a licença no portal.
    """
    path = home_dir() / "machine-id"
    try:
        value = path.read_text(encoding="ascii").strip()
        if value:
            return value
    except (OSError, UnicodeDecodeError):
        pass
    value = str(uuid.uuid4())
    try:
        _write_private(path, value)
    except OSError:
        logger.warning("não foi possível gravar o machine id de fallback")
    return value


def raw_machine_id() -> str:
    """Id bruto do hardware/SO. NUNCA sai da máquina: use só `machine_id()` (hash).

    No macOS e no Windows a falha vira `MachineIdError` (sem cair no arquivo: um id aleatório trocaria a
    máquina da licença sem ninguém saber). Só Linux/outros usam o fallback em ~/.geppetto/machine-id.
    """
    if sys.platform in ("darwin", "win32"):
        value = _macos_platform_uuid() if sys.platform == "darwin" else _windows_machine_guid()
        value = (value or "").strip()
        if not value:
            raise MachineIdError()
        return value
    value = (_linux_machine_id() if sys.platform.startswith("linux") else None) or ""
    return value.strip() or _fallback_id()


def format_machine_id(raw: str) -> str:
    """`GEP-XXXX-XXXX-XXXX-XXXX`: base32 dos 10 primeiros bytes de sha256("geppetto-mid-v1:" + id)."""
    digest = hashlib.sha256((MACHINE_ID_DOMAIN + raw).encode("utf-8")).digest()
    text = base64.b32encode(digest[:10]).decode("ascii")  # 80 bits = 16 caracteres, sem padding
    return "GEP-" + "-".join(text[i:i + 4] for i in range(0, 16, 4))


_MACHINE_ID: str | None = None
_MACHINE_ID_FAILED_AT: float | None = None
_MACHINE_ID_LOCK = threading.Lock()


def machine_id() -> str:
    """`GEP-…` desta máquina (cacheado). Bloqueante na 1ª vez (ioreg): nunca chame no event loop.

    `MachineIdError` se o id de hardware falhar; a falha fica em cache por `MACHINE_ID_RETRY` s.
    """
    global _MACHINE_ID, _MACHINE_ID_FAILED_AT
    with _MACHINE_ID_LOCK:
        if _MACHINE_ID is not None:
            return _MACHINE_ID
        if _MACHINE_ID_FAILED_AT is not None and time.monotonic() - _MACHINE_ID_FAILED_AT < MACHINE_ID_RETRY:
            raise MachineIdError()
        try:
            _MACHINE_ID = format_machine_id(raw_machine_id())
        except MachineIdError:
            _MACHINE_ID_FAILED_AT = time.monotonic()
            logger.warning("identificador de hardware indisponível")
            raise
        _MACHINE_ID_FAILED_AT = None
        return _MACHINE_ID


# ------------------------------------------------------------------ persistência
def _write_private(path: Path, text: str) -> None:
    """Gravação atômica com permissão 0600 em POSIX (o arquivo nunca existe com outra permissão).

    O temporário tem nome único (`mkstemp`, já 0600, no mesmo diretório) e entra no lugar com `os.replace`:
    gravações concorrentes não disputam o mesmo temporário e o leitor nunca vê um arquivo pela metade.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        if os.name == "posix":
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def license_path() -> Path:
    return home_dir() / "license.json"


class LicenseManager:
    """Estado local da licença (`~/.geppetto/license.json`) e revalidação remota em background.

    Arquivo: ``{"token": str, "installed_at": int, "remote_envelope": {payload, kid, sig} | null,
    "remote": {"lid", "status", "exp", "iat"} | null (cache SEM autoridade), "checked_at": int | null}``.
    A autoridade do estado remoto (status e `iat` = último contato online) é só o `remote_envelope`
    (`GEPR1` bruto da última resposta válida), reverificado com `RESPONSE_KEYS` a cada leitura. Toda gravação passa por `_FILE_LOCK`. Nada aqui roda trabalho bloqueante
    (machine id, disco) no event loop: os métodos síncronos são chamados via `asyncio.to_thread`.
    """

    def __init__(self, path: Path | None = None, *, keys: dict[str, Any] | None = None,
                 response_keys: dict[str, Any] | None = None,
                 machine_id_fn: Callable[[], str] | None = None,
                 client_factory: Callable[[], httpx.AsyncClient] | None = None) -> None:
        self._path = path
        self._keys = keys  # chaveiro de licenças (None = LICENSE_KEYS)
        self._response_keys = response_keys  # chaveiro de respostas (None = RESPONSE_KEYS)
        self._machine_id_fn = machine_id_fn or machine_id
        self._client_factory = client_factory or new_client
        self._lock = asyncio.Lock()
        self._started_monotonic = time.monotonic()
        self._consecutive_unreachable = 0  # falhas `Unreachable` seguidas (base do recuo offline)
        self._failures = 0  # falhas seguidas de qualquer tipo (para o log de restabelecimento)
        self._last_failure: str | None = None  # chave da última falha logada (dedup de log na transição)

    def _note_failure(self, key: str, level: int, message: str, *args: Any) -> None:
        """Conta a falha e loga só quando o tipo/código muda (ou na primeira ocorrência)."""
        self._failures += 1
        if key != self._last_failure:
            logger.log(level, message, *args)
        self._last_failure = key

    def _note_response(self) -> None:
        """A API respondeu com status válido: zera o recuo e loga a volta, se vinha falhando."""
        if self._failures:
            logger.info("status da licença restabelecido após %d falhas", self._failures)
        self._consecutive_unreachable = 0
        self._failures = 0
        self._last_failure = None

    def next_delay(self, poll: float = RECHECK_POLL, *, blocked: bool = False) -> float:
        """Intervalo até a próxima revalidação: `poll` online; dobra a cada `Unreachable` seguido até 300 s.

        Licença local bloqueada (`blocked`) não recua, para liberar rápido quando a API voltar.
        """
        if blocked or self._consecutive_unreachable <= 0:
            return poll
        return min(RECHECK_BACKOFF_MAX, poll * (2 ** self._consecutive_unreachable))

    @property
    def path(self) -> Path:
        return self._path or license_path()

    # --------------------------------------------------------------- arquivo
    def _load(self) -> dict[str, Any]:
        try:
            raw = self.path.read_bytes()
        except OSError:
            return {}
        if len(raw) > 64 * 1024:
            return {}
        try:
            data = loads_strict(raw)
        except (UnicodeDecodeError, ValueError, RecursionError):
            logger.warning("license.json ilegível; ignorado")
            return {}
        return data if isinstance(data, dict) else {}

    def _save(self, data: dict[str, Any]) -> None:
        _write_private(self.path, json.dumps(data, ensure_ascii=False, indent=2))

    def _verified_remote(self, raw: Any, lid: str, mid: str | None = None) -> dict[str, Any] | None:
        """Payload do `remote_envelope` guardado se a assinatura (RESPONSE_KEYS), o tipo e o vínculo
        (`lid`, e `mid` quando o payload o traz) conferem; senão None. Nonce e janela de `iat` já foram
        conferidos no recebimento. Campos não assinados do arquivo nunca entram aqui."""
        if not isinstance(raw, dict):
            return None
        envelope = {k: raw.get(k) for k in ("payload", "kid", "sig")}
        try:
            payload = verify_envelope(envelope, "license_status", nonce=None, keys=self._response_keys,
                                      check_nonce=False, check_iat=False)
        except LicenseError:
            return None
        if payload.get("lid") != lid or payload.get("status") not in REMOTE_STATUSES:
            return None
        if "mid" in payload and (not isinstance(payload["mid"], str) or mid is None
                                 or normalize_machine_id(payload["mid"]) != normalize_machine_id(mid)):
            return None
        return payload

    # --------------------------------------------------------------- operações
    def warm(self) -> None:
        """Calcula o machine id (ioreg/registro) fora do event loop; falha só fica registrada."""
        try:
            self._machine_id_fn()
        except LicenseError:
            pass

    def verify(self, token: Any, now: float | None = None) -> License:
        return verify_token(token, self._machine_id_fn(), keys=self._keys, now=now)

    def install(self, token: Any, now: float | None = None) -> dict[str, Any]:
        """Valida e grava o token; `LicenseError` se inválido.

        Reinstalar um token do MESMO `lid` preserva `remote` e `checked_at` (não apaga uma revogação);
        token de outro `lid` começa sem status remoto.
        """
        lic = self.verify(token, now=now)
        current = int(time.time() if now is None else now)
        with _FILE_LOCK:
            previous = self._load()
            max_seen = previous.get("max_seen_time") if _is_int(previous.get("max_seen_time")) else None
            if max_seen is not None and current < max_seen - CLOCK_ROLLBACK_TOLERANCE:
                if lic.iat < max_seen:
                    raise LicenseError("clock_rollback", "Relógio do sistema recuou. Conecte-se à internet para sincronizar.")
                new_max_seen = max(max_seen, current, lic.iat)
            else:
                new_max_seen = max(max_seen or 0, current, lic.iat)

            remote = previous.get("remote") if isinstance(previous.get("remote"), dict) else None
            same = remote is not None and remote.get("lid") == lic.lid
            if same and remote.get("status") == "released" and lic.iat > (remote.get("iat") or 0):
                same = False  # reativação no portal com token novo: limpa o "released"
            env_raw = previous.get("remote_envelope")
            env = self._verified_remote(env_raw, lic.lid, lic.mid)
            keep_env = env is not None and not (env["status"] == "released" and lic.iat > env["iat"])
            checked = previous.get("checked_at")
            tel_at = previous.get("telemetry_checked_at")
            uptime_s = previous.get("uptime_s") if _is_int(previous.get("uptime_s")) else 0
            self._save({
                "token": token.strip(),
                "installed_at": current,
                "remote": remote if same else None,
                "remote_envelope": {k: env_raw[k] for k in ("payload", "kid", "sig")} if keep_env else None,
                "checked_at": checked if same and _is_int(checked) else None,
                "max_seen_time": new_max_seen,
                "uptime_s": uptime_s,
                "telemetry_checked_at": tel_at if _is_int(tel_at) else None,
            })
        logger.info("licença instalada (lid=%s, plano=%s)", lic.lid, lic.plan)
        return self.status(now=now)

    def remove(self) -> dict[str, Any]:
        with _FILE_LOCK:
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass
        return self.status()

    def status(self, now: float | None = None) -> dict[str, Any]:
        """JSON estável de `GET /api/license` (bloqueante: chame via `asyncio.to_thread`).

        ``machine_id`` (str "GEP-XXXX-XXXX-XXXX-XXXX", ou null se o id de hardware falhou),
        ``machine_id_error`` ({"code": "machine_id_unavailable", "message"}|null; no macOS/Windows não há
        fallback silencioso), ``installed`` (bool, há token salvo), ``valid`` (bool),
        ``status`` ("none"|"active"|"expired"|"revoked"|"released"|"revalidation_required"|"invalid"), ``plan`` ("trial"|"pro"|null),
        ``email``, ``lid`` (str|null), ``seats`` (int|null), ``ent`` (lista de str),
        ``iat``/``nbf``/``exp`` (epoch s|null), ``remote_status`` ("active"|"revoked"|"expired"|null),
        ``checked_at`` (epoch s|null), ``last_online_at`` (iat do envelope verificado), ``revalidate_by``
        (last_online_at + `MAX_OFFLINE_SECONDS`), ``offline_days_left`` (int, arredondado para cima; 0 vencido)
        e ``error`` ({"code", "message"}|null). As claims vêm do token mesmo
        quando ele está inválido por expiração/revogação/outra máquina (null se a assinatura ou o formato
        falharem). Sem machine id, um token instalado fica "invalid" com ``error.code``
        "machine_id_unavailable". O e-mail só sai por esta rota (o evento `license` do WebSocket leva
        apenas ``status``, ``plan`` e ``exp``; ver `public_event`).
        """
        data = self._load()
        token = data.get("token")
        checked_at = data.get("checked_at") if _is_int(data.get("checked_at")) else None
        current = int(time.time() if now is None else now)
        max_seen = data.get("max_seen_time") if _is_int(data.get("max_seen_time")) else None
        is_rollback = bool(max_seen is not None and current < max_seen - CLOCK_ROLLBACK_TOLERANCE)
        if not is_rollback and token and self.path.exists():
            new_max = max(max_seen or 0, current)
            if max_seen is None or new_max > max_seen:
                with _FILE_LOCK:
                    current_data = self._load()
                    if current_data.get("token"):
                        current_data["max_seen_time"] = new_max
                        self._save(current_data)
                max_seen = new_max

        try:
            mid, mid_error = self._machine_id_fn(), None
        except LicenseError as exc:
            mid, mid_error = None, exc.to_dict()
        out: dict[str, Any] = {
            "machine_id": mid, "machine_id_error": mid_error, "installed": bool(token), "valid": False,
            "status": "none", "plan": None, "email": None, "lid": None, "seats": None, "ent": [],
            "iat": None, "nbf": None, "exp": None, "remote_status": None, "checked_at": checked_at,
            "error": None, "last_online_at": None, "revalidate_by": None, "offline_days_left": None,
        }
        if not token:
            return out
        lic: License | None = None
        try:
            if mid_error is not None:
                raise LicenseError(mid_error["code"], mid_error["message"])
            lic = verify_token(token, mid, keys=self._keys, now=now)
        except LicenseError as exc:
            out.update(status="expired" if exc.code == "expired" else "invalid", error=exc.to_dict())
            if exc.code in ("expired", "not_yet_valid", "wrong_machine", "machine_id_unavailable"):
                lic = self._claims_ignoring_time_and_machine(token)
            if lic is None:
                return out
        out.update(plan=lic.plan, email=lic.email, lid=lic.lid, seats=lic.seats, ent=list(lic.ent),
                   iat=lic.iat, nbf=lic.nbf, exp=lic.exp)
        env = self._verified_remote(data.get("remote_envelope"), lic.lid, lic.mid)  # `remote` não tem autoridade
        last_online = env["iat"] if env is not None else None
        if last_online is not None:
            deadline = last_online + MAX_OFFLINE_SECONDS
            out.update(last_online_at=last_online, revalidate_by=deadline,
                       offline_days_left=max(0, -(-(deadline - current) // 86400)))
            if current < last_online - CLOCK_ROLLBACK_TOLERANCE:
                is_rollback = True
        if env is not None:
            out["remote_status"] = env["status"]
            if out["error"] is None and env["status"] in ("revoked", "expired", "released"):
                code = env["status"]
                message = {
                    "revoked": "licença revogada",
                    "expired": "licença expirada no servidor",
                    "released": "Este dispositivo foi liberado no portal. Reative esta máquina para continuar.",
                }[code]
                out.update(status=code, error={"code": code, "message": message})
        if out["error"] is None:
            if is_rollback:
                out.update(valid=False, status="invalid",
                           error={"code": "clock_rollback",
                                  "message": "Relógio do sistema recuou. Conecte-se à internet para revalidar a licença."})
            elif last_online is None or current - last_online > MAX_OFFLINE_SECONDS:
                out.update(valid=False, status="revalidation_required",
                           error={"code": "revalidation_required",
                                  "message": "Conecte-se à internet para revalidar a licença."})
            else:
                out.update(valid=True, status="active")
        return out

    @staticmethod
    def public_event(status: dict[str, Any]) -> dict[str, Any]:
        """Evento `license` do WebSocket: só status, plano e exp (o resto, inclusive e-mail, via GET)."""
        return {"type": "license", "license": {k: status.get(k) for k in ("status", "plan", "exp")}}

    def _claims_ignoring_time_and_machine(self, token: str) -> License | None:
        """Claims de um token com assinatura válida, mas fora da validade ou de outra máquina (só exibição)."""
        try:
            payload = _json_object(b64url_decode(token.split(".")[1]), "bad_format")
            nbf, exp, mid = payload.get("nbf"), payload.get("exp"), payload.get("mid")
            if not (_is_int(nbf) and _is_int(exp) and isinstance(mid, str)):
                return None
            # reverifica com relógio e máquina do próprio token: assinatura e claims são checadas de novo
            valid_time = max(nbf, min(exp - 1, nbf + CLOCK_SKEW)) if exp > nbf else nbf
            return verify_token(token, mid, keys=self._keys, now=valid_time)
        except (LicenseError, IndexError, UnicodeDecodeError, ValueError, AttributeError):
            return None

    # --------------------------------------------------------------- revalidação remota
    def due(self, now: float | None = None) -> bool:
        data = self._load()
        current = time.time() if now is None else now
        max_seen = data.get("max_seen_time") if _is_int(data.get("max_seen_time")) else None
        if max_seen is not None and current < max_seen - CLOCK_ROLLBACK_TOLERANCE:
            return True
        if not isinstance(data.get("remote_envelope"), dict):
            return True  # arquivo antigo/sem envelope: a licença só vale depois de um contato online
        checked = data.get("checked_at")
        return not _is_int(checked) or current - checked >= RECHECK_INTERVAL or checked > current

    def _prepare_refresh(self, force: bool, now: float | None) -> tuple[str, License] | None:
        """(token, licença) a revalidar, ou None (sem token, não venceu ou inválido localmente)."""
        data = self._load()
        token = data.get("token")
        if not isinstance(token, str) or not token or (not force and not self.due(now)):
            return None
        try:
            return token, self.verify(token, now=now)
        except LicenseError as exc:
            if exc.code != "expired":
                return None  # token inválido localmente (ou sem machine id): nada a revalidar
            # expirado localmente: ainda consulta o servidor (pode devolver token renovado ou confirmar)
            lic = self._claims_ignoring_time_and_machine(token)
            try:
                mid = self._machine_id_fn()
            except LicenseError:
                return None
            if lic is not None and normalize_machine_id(lic.mid) == normalize_machine_id(mid):
                return token, lic
            return None

    def _renewal(self, candidate: Any, lic: License, now: float | None) -> str | None:
        """Token de renovação do status (3.6) se for aceitável, senão None (só o código vai para o log).

        Aceito só se: assinatura LICENSE válida (nunca a de respostas), `lid` e `mid` são os desta licença e
        máquina e `exp` é maior que o do token instalado. Um token ruim nunca invalida a licença atual.
        """
        if candidate is None:
            return None
        try:
            new = verify_token(candidate, self._machine_id_fn(), keys=self._keys, now=now)
        except LicenseError as exc:
            logger.warning("token de renovação ignorado: %s", exc.code)
            return None
        if new.lid != lic.lid:
            logger.warning("token de renovação ignorado: lid_mismatch")
            return None
        if normalize_machine_id(new.mid) != normalize_machine_id(lic.mid):
            logger.warning("token de renovação ignorado: wrong_machine")
            return None
        if new.exp <= lic.exp:
            logger.info("token de renovação ignorado: exp não maior")
            return None
        return candidate.strip()

    def _commit_remote(self, token: str, lid: str, status: str, exp: int | None, iat: int,
                       now: float | None, renewal: str | None = None, telemetry: bool = True,
                       envelope: dict[str, Any] | None = None) -> bool:
        """Reler → comparar → salvar sob `_FILE_LOCK`: um install concorrente nunca é sobrescrito.

        `renewal` (já verificado por `_renewal`) troca o token na mesma gravação atômica, preservando
        `remote` e `checked_at` (atualizados aqui). Só vale se o token salvo ainda é o que foi revalidado.
        """
        current_time = int(time.time() if now is None else now)
        with _FILE_LOCK:
            current = self._load()
            if current.get("token") != token:
                return False  # o usuário trocou/removeu o token durante o GET
            previous = current.get("remote") if isinstance(current.get("remote"), dict) else None
            if previous and previous.get("lid") == lid and _is_int(previous.get("iat")) \
                    and iat < previous["iat"]:
                logger.warning("resposta de status da licença rejeitada: replay (iat antigo)")
                return False
            if envelope is not None:
                prev_env = self._verified_remote(current.get("remote_envelope"), lid)
                if prev_env is not None and iat < prev_env["iat"]:
                    logger.warning("resposta de status da licença rejeitada: replay (envelope antigo)")
                    return False
                current["remote_envelope"] = {k: envelope[k] for k in ("payload", "kid", "sig")}
            current["remote"] = {"lid": lid, "status": status, "exp": exp, "iat": iat}
            current["checked_at"] = current_time
            current["max_seen_time"] = max(current_time, iat)
            if telemetry:  # só zera o acumulador quando o uptime foi de fato enviado
                current["uptime_s"] = 0
                current["telemetry_checked_at"] = current_time
                self._started_monotonic = time.monotonic()
            if renewal and status == "active":  # o status nunca renova uma licença revogada/expirada
                current["token"] = renewal
                current["installed_at"] = current_time
                logger.info("licença renovada pelo status (lid=%s)", lid)
                renewed = True
            else:
                renewed = False
            self._save(current)
            return renewed or previous is None or previous.get("status") != status \
                or previous.get("lid") != lid

    async def refresh(self, *, force: bool = False, client: httpx.AsyncClient | None = None,
                      now: float | None = None) -> bool:
        """GET do status remoto (no máximo a cada 24 h). True se o estado salvo mudou.

        Falha de rede não muda nada (o token segue valendo offline até `exp`); resposta com assinatura,
        tipo, nonce, iat ou lid inválidos é descartada e registrada em log (sem token/e-mail).
        O GET leva `mid`; um `token` opcional no payload assinado (renovação, 3.6) é instalado só se válido
        pelo chaveiro de licenças, com o mesmo `lid`/`mid` e `exp` maior (`_renewal`); senão é ignorado.
        """
        async with self._lock:
            prepared = await asyncio.to_thread(self._prepare_refresh, force, now)
            if prepared is None:
                return False
            token, lic = prepared
            if not _LID.match(lic.lid):  # já validado no token; conferido de novo antes de virar URL
                self._note_failure("bad_lid", logging.WARNING, "lid inválido; revalidação ignorada")
                return False

            data = self._load()
            saved_uptime = data.get("uptime_s") if _is_int(data.get("uptime_s")) else 0
            elapsed = int(time.monotonic() - self._started_monotonic)
            current_uptime = min(86400, max(0, saved_uptime + elapsed))

            params: dict[str, str] = {
                "mid": normalize_machine_id(lic.mid),
            }
            tel_at = data.get("telemetry_checked_at")
            now_ts = time.time() if now is None else now
            send_telemetry = not _is_int(tel_at) or now_ts - tel_at >= TELEMETRY_INTERVAL or tel_at > now_ts
            v_clean = __version__.lstrip("v")
            if send_telemetry:
                # Contrato da API (Formats::VERSION_REGEX): só X.Y.Z; outro formato => 400.
                # Betas (X.Y.Z-beta.N) e versões de 4 partes omitem `v`.
                if re.fullmatch(r"\d{1,4}\.\d{1,4}\.\d{1,4}", v_clean):
                    params["v"] = v_clean
                from .update import platform_tag

                plat = platform_tag()
                if plat:
                    params["platform"] = plat
                params["uptime_s"] = str(current_uptime)

            owned = client is None
            http = client or self._client_factory()
            try:
                payload, envelope = await fetch_signed_raw(http, f"/v1/licenses/{quote(lic.lid, safe='')}/status",
                                                 "license_status", params=params,
                                                 keys=self._response_keys, now=now)
            except Unreachable as exc:
                self._consecutive_unreachable += 1
                self._note_failure("unreachable", logging.INFO,
                                   "status da licença indisponível (%s); segue offline até exp", exc)
                return False
            except LicenseError as exc:
                self._consecutive_unreachable = 0  # a API respondeu: sem recuo, só log deduplicado por code
                self._note_failure(f"error:{exc.code}", logging.WARNING,
                                   "resposta de status da licença rejeitada: %s", exc.code)
                return False
            finally:
                if owned:
                    await http.aclose()
            status, exp = payload.get("status"), payload.get("exp")
            if payload.get("lid") != lic.lid:
                self._consecutive_unreachable = 0
                self._note_failure("error:lid_mismatch", logging.WARNING,
                                   "resposta de status da licença rejeitada: lid_mismatch")
                return False
            if status not in REMOTE_STATUSES or not (exp is None or _is_int(exp)):
                self._consecutive_unreachable = 0
                self._note_failure("error:bad_response", logging.WARNING,
                                   "resposta de status da licença rejeitada: bad_response")
                return False
            self._note_response()
            renewal = None
            if "token" in payload:
                renewal = await asyncio.to_thread(self._renewal, payload["token"], lic, now)
            return await asyncio.to_thread(self._commit_remote, token, lic.lid, status, exp, payload["iat"], now,
                                           renewal, send_telemetry, envelope)

    async def revalidate_forever(self, on_change: Callable[[dict[str, Any]], None] | None = None,
                                 poll: float = RECHECK_POLL) -> None:
        """Tarefa de background: revalida a cada `poll` s e avisa na hora de qualquer perda de acesso.

        `on_change` dispara quando o `refresh` mudou o estado salvo OU quando `(valid, status, exp)` local
        mudou (token expirou offline, relógio recuou). Perto do `exp`, dorme só até o instante da expiração.
        """
        last: tuple[Any, ...] | None = None
        while True:
            delay = poll
            try:
                if last is None:
                    first = await asyncio.to_thread(self.status)
                    last = (first["valid"], first["status"], first["exp"])
                changed = await self.refresh()
                current = await asyncio.to_thread(self.status)
                state = (current["valid"], current["status"], current["exp"])
                if (changed or state != last) and on_change:
                    on_change(self.public_event(current))
                last = state
                delay = self.next_delay(poll, blocked=not current["valid"])
                exp = current.get("exp")
                limits = [v for v in (exp, current.get("revalidate_by")) if _is_int(v)]
                if current["valid"] and limits:  # acorda no instante em que o token OU o prazo offline vence
                    left = min(limits) - time.time()
                    if left < delay:  # status() trunca para segundos inteiros: folga de 1 s evita dormir demais
                        delay = min(delay, max(0.5, left + 1.0))
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # nunca derruba o app
                logger.warning("revalidação da licença falhou: %s", type(exc).__name__)
            await asyncio.sleep(delay)


class OpenLicense:
    """Substituto do `LicenseManager` com a API remota desligada (`features.REMOTE_API_ENABLED = False`).

    Tudo conta como licenciado. Nenhum método usa rede, calcula o machine id ou toca o `license.json`
    (um arquivo de licença que já exista fica como está, para o caso de a API ser religada).
    """

    def status(self, now: float | None = None) -> dict[str, Any]:
        """Mesmas chaves de `LicenseManager.status`, mais `required: False` (a interface não pede licença)."""
        return {
            "machine_id": None, "machine_id_error": None, "installed": False, "valid": True,
            "status": "active", "plan": "open", "email": None, "lid": None, "seats": None, "ent": [],
            "iat": None, "nbf": None, "exp": None, "remote_status": None, "checked_at": None,
            "error": None, "last_online_at": None, "revalidate_by": None, "offline_days_left": None,
            "required": False,
        }

    def install(self, token: Any, now: float | None = None) -> dict[str, Any]:
        return self.status()

    def remove(self) -> dict[str, Any]:
        return self.status()

    async def refresh(self, *, force: bool = False) -> bool:
        return False

    @staticmethod
    def public_event(status: dict[str, Any]) -> dict[str, Any]:
        """Evento/resumo do WebSocket: leva também `required`, para a UI não esperar o GET para se liberar."""
        return {"type": "license", "license": {k: status.get(k) for k in ("status", "plan", "exp", "required")}}
