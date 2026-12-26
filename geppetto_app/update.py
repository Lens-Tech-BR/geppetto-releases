"""
Checagem de updates em background.

Fonte principal: `GET {API}/v1/updates/latest` (só GET, com `nonce`), cuja resposta vem num envelope
assinado com Ed25519 pelo chaveiro de respostas (`licensing.verify_envelope`) e precisa ecoar `nonce`,
`platform` e `channel` do pedido. Só depois de verificado o app emite `update_available` com
`verified: true`. A API sempre responde 200 assinado: só erro de REDE/DNS/TIMEOUT (ou o prazo total da
requisição) cai no GitHub releases, com `verified: false` e sempre o link fixo `GITHUB_RELEASES`
(o `html_url` vindo do GitHub é ignorado). Status HTTP != 200 ou resposta que não verifica
(assinatura, tipo, nonce, iat, plataforma, canal, URL não https) é descartada SEM fallback: pode ser
adulteração e não deve virar aviso. Plataforma sem build oficial não consulta nada.

Com `features.REMOTE_API_ENABLED` False a API não é consultada: vale só o caminho do GitHub acima, que nunca
traz `min_supported`/`current_supported` (logo, nunca há atualização obrigatória).
"""

from __future__ import annotations

import asyncio
import logging
import platform
import re
import sys
from typing import Any
from urllib.parse import urlsplit

import httpx

from . import __version__, features, licensing, notify

logger = logging.getLogger(__name__)

GITHUB_LATEST = "https://api.github.com/repos/Lens-Tech-BR/geppetto-releases/releases/latest"
GITHUB_LIST = "https://api.github.com/repos/Lens-Tech-BR/geppetto-releases/releases"
GITHUB_RELEASES = "https://github.com/Lens-Tech-BR/geppetto-releases/releases"
CHANNEL = "stable"  # canal padrão; o canal efetivo vem de `general.update_channel` (`current_channel`)
CHANNELS = ("stable", "beta")
UPDATE_POLL = 10 * 60  # 10 minutos

_SEMVER = re.compile(
    r"^v?(0|[1-9]\d*)(?:\.(0|[1-9]\d*))?(?:\.(0|[1-9]\d*))?(?:\.(0|[1-9]\d*))?"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+[0-9A-Za-z.-]+)?$"
)
_SHA256 = re.compile(r"^[0-9a-fA-F]{64}$")


# ------------------------------------------------------------------ semver
def parse_version(text: Any) -> tuple | None:
    """Chave de ordenação semver (2.0.0 §11); None se não for versão. Minor/patch ausentes valem 0."""
    if not isinstance(text, str):
        return None
    match = _SEMVER.match(text.strip())
    if not match:
        return None
    core = tuple(int(match.group(i) or 0) for i in (1, 2, 3, 4))
    pre = match.group(5)
    if pre is None:
        return core + ((1,),)  # release > qualquer pre-release do mesmo núcleo
    idents = []
    for ident in pre.split("."):
        # numérico < alfanumérico; numéricos comparam como inteiro, alfanuméricos em ASCII
        idents.append((0, int(ident), "") if ident.isdigit() else (1, 0, ident))
    return core + ((0, tuple(idents)),)


def is_newer(candidate: Any, current: Any) -> bool:
    new, cur = parse_version(candidate), parse_version(current)
    return new is not None and cur is not None and new > cur


def normalize_channel(value: Any) -> str:
    return value if isinstance(value, str) and value in CHANNELS else CHANNEL


def current_channel(manager: Any) -> str:
    """Canal configurado pelo usuário (`general.update_channel`); desconhecido/ausente = estável."""
    general = getattr(getattr(manager, "settings", None), "general", None)
    return normalize_channel(getattr(general, "update_channel", CHANNEL))


def is_prerelease(version: Any) -> bool:
    """True se a versão tem sufixo de pré-lançamento (ex.: 0.9.7-beta.1)."""
    parsed = parse_version(version)
    return parsed is not None and parsed[-1][0] == 0


# ------------------------------------------------------------------ plataforma
def platform_tag() -> str | None:
    machine = platform.machine().lower()
    if sys.platform == "darwin":
        return "macos-arm64" if machine in ("arm64", "aarch64") else "macos-x86_64"
    if sys.platform == "win32":
        return "windows-x64"
    return None  # sem build oficial: usa só o fallback


def _https(url: Any) -> bool:
    if not isinstance(url, str):
        return False
    try:
        parts = urlsplit(url)
        parts.port
    except ValueError:
        return False
    return parts.scheme == "https" and bool(parts.hostname)


def _allowed_download_url(url: Any) -> bool:
    """Aceita só https, sem userinfo, porta padrão, e host/caminho na allowlist oficial."""
    if not isinstance(url, str):
        return False
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    if parts.scheme != "https":
        return False
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return False
    if port not in (None, 443):
        return False
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        return False

    gh = urlsplit(GITHUB_RELEASES)
    gh_host = (gh.hostname or "").lower().rstrip(".")
    gh_repo = [p for p in gh.path.split("/") if p][:2]
    if host == gh_host and len(gh_repo) == 2:
        prefix = "/" + "/".join(gh_repo)
        segments = parts.path.split("/")
        if ".." in segments:
            return False
        return parts.path == prefix or parts.path.startswith(prefix + "/")

    try:
        api_host = (urlsplit(licensing.api_base()).hostname or "").lower().rstrip(".")
    except licensing.LicenseError:
        api_host = ""
    return bool(api_host) and host == api_host


def validate_update(payload: dict[str, Any]) -> dict[str, Any]:
    """Campos do payload `update` já verificado; `LicenseError` se algum não confere."""
    version = payload.get("version")
    if parse_version(version) is None:
        raise licensing.LicenseError("bad_response", "versão inválida")
    download_url, notes_url = payload.get("download_url"), payload.get("notes_url")
    if not _allowed_download_url(download_url):
        raise licensing.LicenseError("insecure_url", "download_url fora da lista permitida")
    if notes_url not in (None, "") and not _https(notes_url):
        raise licensing.LicenseError("insecure_url", "notes_url precisa ser https")
    sha256 = payload.get("sha256")
    if not isinstance(sha256, str) or not _SHA256.match(sha256):
        raise licensing.LicenseError("bad_response", "sha256 inválido")
    min_supported = payload.get("min_supported")
    if min_supported not in (None, "") and parse_version(min_supported) is None:
        raise licensing.LicenseError("bad_response", "min_supported inválido")
    return {
        "version": str(version).lstrip("v"),
        "url": notes_url or download_url,
        "notes_url": notes_url or None,
        "download_url": download_url,
        "sha256": sha256.lower(),
        "released_at": payload.get("released_at"),
        "min_supported": min_supported or None,
    }


# ------------------------------------------------------------------ fontes
async def _from_api(client: httpx.AsyncClient, current: str, keys: dict[str, Any] | None,
                    channel: str = CHANNEL) -> dict[str, Any] | None:
    """Update verificado da API nova (None se não há versão mais nova). `Unreachable` se não respondeu."""
    tag = platform_tag()
    if tag is None:
        return None  # sem build oficial (ex.: Linux pelo código-fonte): nada a avisar
    payload = await licensing.fetch_signed(
        client, "/v1/updates/latest", ("update", "error"), keys=keys,
        params={"channel": channel, "platform": tag, "current": current},
    )
    if payload.get("type") == "error":
        code = payload.get("code")
        if code in ("no_release", "invalid_platform", "invalid_channel"):
            return None
        raise licensing.LicenseError("bad_response", "erro de update inválido")
    if payload.get("platform") != tag or payload.get("channel") != channel:
        raise licensing.LicenseError("bad_response", "plataforma ou canal não conferem")
    info = validate_update(payload)
    if channel == CHANNEL and is_prerelease(info["version"]):
        # defesa: erro de publicação na API nunca oferece beta a quem está no estável (mesmo assinado)
        logger.warning("update %s com sufixo prerelease ignorado no canal estável", info["version"])
        return None
    if not is_newer(info["version"], current):
        return None
    event = {"type": "update_available", "verified": True, **info}
    if info["min_supported"]:
        event["current_supported"] = not is_newer(info["min_supported"], current)
    return event


async def _from_github(client: httpx.AsyncClient, current: str, channel: str = CHANNEL) -> dict[str, Any] | None:
    headers = {"Accept": "application/vnd.github+json"}
    if channel == "beta":
        # `releases/latest` ignora prereleases: lista os releases e fica com a maior versão (beta ou estável)
        items = await licensing.fetch_json(client, GITHUB_LIST, params={"per_page": "30"}, headers=headers)
        tags = [r.get("tag_name") for r in items if isinstance(r, dict) and not r.get("draft")] \
            if isinstance(items, list) else []
        tags = [t for t in tags if isinstance(t, str) and parse_version(t) is not None]
        data: Any = {"tag_name": max(tags, key=parse_version)} if tags else None
    else:
        data = await licensing.fetch_json(client, GITHUB_LATEST, headers=headers)
    if not isinstance(data, dict):
        return None
    latest = data.get("tag_name")
    if not isinstance(latest, str) or not is_newer(latest, current):
        return None
    if channel == CHANNEL and is_prerelease(latest):
        return None  # canal estável nunca oferece prerelease
    # não verificado: o link é sempre o fixo, nunca o html_url que veio na resposta
    return {"type": "update_available", "verified": False, "version": latest.strip().lstrip("v"),
            "url": GITHUB_RELEASES}


async def find_update(client: httpx.AsyncClient | None = None, *, current: str | None = None,
                      keys: dict[str, Any] | None = None, channel: str = CHANNEL) -> dict[str, Any] | None:
    """Evento `update_available` ou None. Nunca levanta exceção. `keys` = chaveiro de respostas."""
    current = (current or __version__).lstrip("v")
    channel = normalize_channel(channel)
    owned = client is None
    http = client or licensing.new_client()
    try:
        if features.REMOTE_API_ENABLED:
            try:
                return await _from_api(http, current, keys, channel)
            except licensing.Unreachable as exc:  # só rede/DNS/timeout/prazo; status HTTP não chega aqui
                logger.info("API de updates indisponível (%s); usando GitHub releases", exc)
            except licensing.LicenseError as exc:
                logger.warning("resposta de update rejeitada: %s", exc.code)
                return None
        elif platform_tag() is None:
            return None  # mesma regra da API: sem build oficial não há o que avisar
        try:
            return await _from_github(http, current, channel)
        except (licensing.Unreachable, licensing.LicenseError) as exc:
            logger.debug("GitHub releases indisponível: %s", exc)
            return None
    except Exception as exc:  # nada da checagem pode derrubar o app
        logger.debug("falha ao checar updates: %s", type(exc).__name__)
        return None
    finally:
        if owned:
            await http.aclose()


async def check_for_updates(manager: Any, client: httpx.AsyncClient | None = None,
                            poll: float = UPDATE_POLL, *, once: bool = False) -> None:
    """Consulta updates em background e avisa a interface (`update_available`)."""
    last_key: tuple[str, bool, bool | None] | None = None
    while True:
        try:
            channel = current_channel(manager)
            event = await find_update(client, channel=channel)
            if event and channel != current_channel(manager):
                event = None  # o usuário trocou de canal durante a consulta: resultado velho, descarta
            if event:
                updater = getattr(manager, "updater", None)
                if updater is not None:
                    updater.enrich(event)  # can_install_in_app/reason; zera download de versão antiga
                manager.latest_update = event
                key: tuple[str, bool, bool | None] = (
                    event["version"],
                    bool(event.get("verified", False)),
                    event.get("current_supported"),
                )
                if key != last_key:
                    last_key = key
                    manager.broadcast(event)
                    if updater is not None and hasattr(updater, "emit_state"):
                        updater.emit_state()  # a UI pode ter guardado a capacidade de antes do update chegar
                    if hasattr(manager, "notice"):
                        if event.get("current_supported") is False:
                            manager.notice(f"Atualização obrigatória: Geppetto v{event['version']}", "error")
                        else:
                            manager.notice(f"Nova versão disponível: Geppetto v{event['version']}", "info")
                    notify.show(
                        "Nova versão do Geppetto disponível",
                        f"Geppetto v{event['version']} já está disponível para download.",
                        urgent=event.get("current_supported") is False,
                    )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("falha ao checar updates: %s", type(exc).__name__)
        if client is not None or once:
            break
        await asyncio.sleep(poll)


async def check_for_updates_forever(manager: Any, client: httpx.AsyncClient | None = None,
                                    poll: float = UPDATE_POLL) -> None:
    """Loop periódico de checagem de updates (a cada `poll` s)."""
    await check_for_updates(manager, client=client, poll=poll, once=False)
