"""
Checagem de updates: envelope assinado da API nova (`verified: true`, chaveiro de respostas, `nonce`,
`platform` e `channel` ecoados), fallback GitHub só em erro de rede/timeout (`verified: false`, link
fixo), URLs só https e comparação semver.
"""

import asyncio
import base64
import json
import time

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from geppetto_app import licensing, update
from geppetto_app.licensing import b64url_encode

pytestmark = pytest.mark.usefixtures("remote_api_enabled")  # modo ligado (o padrão do app é desligado)

PRIVATE = Ed25519PrivateKey.generate()
PUBLIC_B64 = base64.b64encode(PRIVATE.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()
KEYS = licensing.load_public_keys({"k1": PUBLIC_B64})
SHA = "ab" * 32


def envelope(payload, key=PRIVATE):
    body = b64url_encode(json.dumps(payload).encode())
    return {"payload": body, "kid": "k1", "sig": b64url_encode(key.sign(f"GEPR1.{body}".encode()))}


def update_payload(**overrides):
    base = {"type": "update", "iat": int(time.time()), "version": "1.0.0", "released_at": "2026-11-01T00:00:00Z",
            "notes_url": "https://geppetto.example/notes/1.0.0",
            "download_url": "https://github.com/Lens-Tech-BR/geppetto-releases/releases/download/v1.0.0/Geppetto-1.0.0.dmg",
            "sha256": SHA, "min_supported": "0.5.0", "platform": "macos-arm64", "channel": "stable"}
    base.update(overrides)
    return base


def signed(key=PRIVATE, raw=None, **overrides):
    """Handler da API que assina `update_payload(**overrides)` ecoando o nonce do pedido."""
    def handler(request):
        payload = update_payload(nonce=request.url.params.get("nonce"), **overrides)
        return httpx.Response(200, json=raw if raw is not None else envelope(payload, key=key))
    return handler


GITHUB = {"tag_name": "v2.0.0", "html_url": "https://github.com/Lens-Tech-BR/geppetto-releases/releases/tag/v2.0.0"}


class Recorder:
    def __init__(self, api=None, github=None):
        self.api, self.github, self.requests = api, github, []

    def __call__(self, request):
        self.requests.append(request)
        handler = self.api if request.url.host != "api.github.com" else self.github
        if handler is None:
            raise httpx.ConnectError("offline", request=request)
        return handler(request)


class FakeManager:
    def __init__(self):
        self.messages = []
        self.notices = []
        self.latest_update = None

    def broadcast(self, msg):
        self.messages.append(msg)

    def notice(self, text, level="info"):
        self.notices.append({"text": text, "level": level})


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("GEPPETTO_API_URL", raising=False)
    monkeypatch.setattr(update, "platform_tag", lambda: "macos-arm64")


async def run(recorder, current="0.7.2", keys=KEYS):
    async with httpx.AsyncClient(transport=httpx.MockTransport(recorder)) as client:
        return await update.find_update(client, current=current, keys=keys)


# ------------------------------------------------------------------ API nova
async def test_verified_update_from_api():
    rec = Recorder(api=signed())
    event = await run(rec)
    assert event["type"] == "update_available" and event["verified"] is True
    assert event["version"] == "1.0.0" and event["sha256"] == SHA
    assert event["url"] == "https://geppetto.example/notes/1.0.0"
    assert event["current_supported"] is True
    [req] = rec.requests  # sem fallback
    assert req.method == "GET" and req.url.path == "/v1/updates/latest"
    params = dict(req.url.params)
    nonce = params.pop("nonce")
    assert params == {"channel": "stable", "platform": "macos-arm64", "current": "0.7.2"}
    assert len(licensing.b64url_decode(nonce)) == 16


async def test_url_falls_back_to_download_url_and_unsupported_flag():
    rec = Recorder(api=signed(notes_url=None, min_supported="0.9.0"))
    event = await run(rec)
    assert event["url"] == "https://github.com/Lens-Tech-BR/geppetto-releases/releases/download/v1.0.0/Geppetto-1.0.0.dmg"
    assert event["current_supported"] is False


async def test_no_event_when_api_says_not_newer():
    rec = Recorder(api=signed(version="0.7.2"), github=lambda r: httpx.Response(200, json=GITHUB))
    assert await run(rec) is None
    assert len(rec.requests) == 1


@pytest.mark.parametrize("field", ["download_url", "notes_url"])
async def test_http_urls_are_rejected_without_fallback(field):
    rec = Recorder(api=signed(**{field: "http://dl.geppetto.example/x.dmg"}),
                   github=lambda r: httpx.Response(200, json=GITHUB))
    assert await run(rec) is None
    assert len(rec.requests) == 1


@pytest.mark.parametrize("api", [
    signed(key=Ed25519PrivateKey.generate()),  # assinatura de outra chave
    signed(type="license_status"),  # tipo errado
    signed(iat=int(time.time()) + 3600),  # iat no futuro
    signed(iat=int(time.time()) - 3700),  # iat velho demais (C2)
    signed(sha256="nope"),
    signed(raw={"payload": "x", "kid": "k1"}),
    lambda r: httpx.Response(200, json=envelope(update_payload(nonce="outro-nonce"))),  # nonce não ecoado (C2)
    lambda r: httpx.Response(200, json=envelope(update_payload())),  # sem nonce (C2)
    signed(platform="windows-x64"),  # C3: plataforma não confere
    signed(channel="beta"),  # C3: canal não confere
    signed(platform=None),
])
async def test_invalid_signed_response_is_dropped_without_fallback(api):
    rec = Recorder(api=api, github=lambda r: httpx.Response(200, json=GITHUB))
    assert await run(rec) is None
    assert len(rec.requests) == 1


async def test_c1_update_signed_with_license_key_is_rejected(monkeypatch):
    """C1: o chaveiro de licenças não verifica envelopes de update (só RESPONSE_KEYS vale)."""
    monkeypatch.setattr(licensing, "LICENSE_KEYS", {"k1": PUBLIC_B64})
    monkeypatch.setattr(licensing, "RESPONSE_KEYS", {"k1": "placeholder"})
    rec = Recorder(api=signed(), github=lambda r: httpx.Response(200, json=GITHUB))
    assert await run(rec, keys=None) is None
    monkeypatch.setattr(licensing, "RESPONSE_KEYS", {"k1": PUBLIC_B64})
    assert (await run(Recorder(api=signed()), keys=None))["verified"] is True


# ------------------------------------------------------------------ fallback GitHub (C3)
@pytest.mark.parametrize("error", [httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout])
async def test_github_fallback_only_on_network_errors_and_is_unverified(error):
    def api(request):
        raise error("offline", request=request)

    rec = Recorder(api=api, github=lambda r: httpx.Response(200, json=GITHUB))
    event = await run(rec)
    # o html_url da resposta é ignorado: o caminho não verificado usa sempre o link fixo
    assert event == {"type": "update_available", "verified": False, "version": "2.0.0",
                     "url": update.GITHUB_RELEASES}
    assert [r.url.host for r in rec.requests] == ["api.lenstech.com.br", "api.github.com"]


@pytest.mark.parametrize("status", [503, 404, 500, 302, 429])
async def test_http_status_from_api_never_falls_back(status):
    rec = Recorder(api=lambda r: httpx.Response(status), github=lambda r: httpx.Response(200, json=GITHUB))
    assert await run(rec) is None
    assert len(rec.requests) == 1


async def test_b1_slow_api_hits_total_deadline_and_counts_as_network_error(monkeypatch):
    """B1: prazo total por requisição; estourar conta como erro de rede (fallback)."""
    monkeypatch.setattr(licensing, "REQUEST_DEADLINE", 0.05)

    async def slow(request):
        await asyncio.sleep(2)
        return httpx.Response(200, json={})

    rec = Recorder(api=slow, github=lambda r: httpx.Response(200, json=GITHUB))
    started = time.monotonic()
    event = await run(rec)
    assert time.monotonic() - started < 1.5
    assert event["verified"] is False


async def test_github_fallback_ignores_html_url_and_old_versions():
    rec = Recorder(github=lambda r: httpx.Response(200, json={"tag_name": "v9.0.0", "html_url": "https://evil.example"}))
    assert (await run(rec))["url"] == update.GITHUB_RELEASES
    rec = Recorder(github=lambda r: httpx.Response(200, json={"tag_name": "v0.1.0"}))
    assert await run(rec) is None


async def test_platform_without_official_build_checks_nothing(monkeypatch):
    monkeypatch.setattr(update, "platform_tag", lambda: None)
    rec = Recorder(github=lambda r: httpx.Response(200, json=GITHUB))
    assert await run(rec) is None and rec.requests == []


async def test_everything_offline_or_garbage_never_raises():
    assert await run(Recorder()) is None
    assert await run(Recorder(github=lambda r: httpx.Response(200, content=b"{oops"))) is None
    assert await run(Recorder(github=lambda r: httpx.Response(200, json=[1, 2]))) is None
    assert await run(Recorder(github=lambda r: httpx.Response(200, content=b'{"tag_name": "v9", "tag_name": "v1"}'))) is None


async def test_check_for_updates_broadcasts(monkeypatch):
    manager = FakeManager()
    rec = Recorder(api=signed(version="999.0.0"))
    monkeypatch.setattr(licensing, "RESPONSE_KEYS", {"k1": PUBLIC_B64})
    async with httpx.AsyncClient(transport=httpx.MockTransport(rec)) as client:
        await update.check_for_updates(manager, client=client)
    assert [m["version"] for m in manager.messages] == ["999.0.0"]
    assert manager.messages[0]["verified"] is True


# ------------------------------------------------------------------ semver
@pytest.mark.parametrize("newer,older", [
    ("1.0.0", "1.0.0-rc.1"),
    ("1.0.0-rc.2", "1.0.0-rc.1"),
    ("1.0.0-rc.10", "1.0.0-rc.9"),
    ("1.0.0-beta", "1.0.0-alpha.1"),
    ("1.0.0-alpha.1", "1.0.0-alpha"),
    ("1.0.0-alpha.beta", "1.0.0-alpha.1"),
    ("0.10.0", "0.9.9"),
    ("v1.2.3", "1.2.2"),
    ("1.2.3", "1.2.3-0"),
    ("2.0", "1.9.9"),
    ("0.8.3.1", "0.8.3"),
    ("0.8.4", "0.8.3.1"),
])
def test_semver_ordering(newer, older):
    assert update.is_newer(newer, older)
    assert not update.is_newer(older, newer)


def test_semver_equal_and_invalid():
    assert not update.is_newer("1.2.3+build.5", "1.2.3")
    assert not update.is_newer("1.2.3", "1.2.3")
    for bad in ("", "latest", "1.2.x", "01.2.3", None, 3):
        assert update.parse_version(bad) is None
        assert not update.is_newer(bad, "0.0.1")


# ------------------------------------------------------------------ payload error e checagem periódica
@pytest.mark.parametrize("code", ["no_release", "invalid_platform", "invalid_channel"])
async def test_update_error_codes_treated_as_no_update_without_fallback(code):
    rec = Recorder(
        api=signed(type="error", code=code),
        github=lambda r: httpx.Response(200, json=GITHUB),
    )
    assert await run(rec) is None
    assert len(rec.requests) == 1  # sem fallback para GitHub!


@pytest.mark.parametrize("code", ["unknown_error", "", None])
async def test_update_invalid_error_code_drops_without_fallback(code):
    rec = Recorder(
        api=signed(type="error", code=code),
        github=lambda r: httpx.Response(200, json=GITHUB),
    )
    assert await run(rec) is None
    assert len(rec.requests) == 1  # sem fallback para GitHub!


def test_update_poll_constant():
    assert update.UPDATE_POLL == 10 * 60


async def test_check_for_updates_deduplicates_and_notifies(monkeypatch):
    manager = FakeManager()
    notify_calls = []
    monkeypatch.setattr(
        update.notify,
        "show",
        lambda title, msg, urgent=False: notify_calls.append({"title": title, "msg": msg, "urgent": urgent}),
    )

    updates_sequence = [
        {"type": "update_available", "version": "1.0.0", "verified": True, "current_supported": True},
        {"type": "update_available", "version": "1.0.0", "verified": True, "current_supported": True},
        {"type": "update_available", "version": "2.0.0", "verified": True, "current_supported": False},
        {"type": "update_available", "version": "2.0.0", "verified": True, "current_supported": False},
    ]

    async def fake_find_update(client=None, **kwargs):
        if updates_sequence:
            return updates_sequence.pop(0)
        return None

    monkeypatch.setattr(update, "find_update", fake_find_update)

    task = asyncio.create_task(update.check_for_updates(manager, poll=0.01))
    for _ in range(30):
        if len(updates_sequence) == 0:
            break
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.02)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass

    assert len(manager.messages) == 2
    assert manager.messages[0]["version"] == "1.0.0"
    assert manager.messages[1]["version"] == "2.0.0"

    assert len(manager.notices) == 2
    assert manager.notices[0] == {"text": "Nova versão disponível: Geppetto v1.0.0", "level": "info"}
    assert manager.notices[1] == {"text": "Atualização obrigatória: Geppetto v2.0.0", "level": "error"}

    assert len(notify_calls) == 2
    assert notify_calls[0] == {
        "title": "Nova versão do Geppetto disponível",
        "msg": "Geppetto v1.0.0 já está disponível para download.",
        "urgent": False,
    }
    assert notify_calls[1] == {
        "title": "Nova versão do Geppetto disponível",
        "msg": "Geppetto v2.0.0 já está disponível para download.",
        "urgent": True,
    }

    assert manager.latest_update is not None
    assert manager.latest_update["version"] == "2.0.0"


def test_manager_snapshot_includes_update_available(tmp_path):
    from geppetto_app.manager import Manager
    from geppetto_app.settings import SettingsStore

    store = SettingsStore(tmp_path / "settings.json")
    mgr = Manager(store, state_path=tmp_path / "workspaces.json")
    snap = mgr.snapshot()
    assert "update_available" in snap
    assert snap["update_available"] is None

    mgr.latest_update = {"type": "update_available", "version": "1.0.0"}
    snap2 = mgr.snapshot()
    assert snap2["update_available"] == {"type": "update_available", "version": "1.0.0"}


async def test_check_for_updates_forever_runs_and_cancels(monkeypatch):
    manager = FakeManager()
    calls = []

    async def fake_find_update(client=None, **kwargs):
        calls.append(True)
        return {"type": "update_available", "version": "2.0.0"}

    monkeypatch.setattr(update, "find_update", fake_find_update)
    task = asyncio.create_task(update.check_for_updates_forever(manager, poll=0.01))
    await asyncio.sleep(0.05)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    assert len(calls) >= 2
    assert any(m.get("version") == "2.0.0" for m in manager.messages)


def test_patch_two_digits_orders_numerically_not_as_string():
    """0.9.10 > 0.9.9 > 0.9.8 (comparação numérica, nunca de string) e não é downgrade."""
    assert update.is_newer("0.9.10", "0.9.9")
    assert update.is_newer("0.9.9", "0.9.8")
    assert update.is_newer("0.9.10", "0.9.8")
    assert not update.is_newer("0.9.8", "0.9.10")
    assert not update.is_newer("0.9.9", "0.9.10")
    assert not update.is_prerelease("0.9.10")
    assert max(["0.9.8", "0.9.10", "0.9.9"], key=update.parse_version) == "0.9.10"
