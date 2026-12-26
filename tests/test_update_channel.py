"""Canal de atualizações (stable/beta): configuração, pedido/eco do canal, semver, update in-app e pacote macOS."""

import base64
import hashlib
import json
import plistlib
import shutil
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi.testclient import TestClient

from geppetto_app import licensing, self_update, settings as settings_mod, update
from geppetto_app import server as server_mod
from geppetto_app.licensing import b64url_encode
from geppetto_app.manager import Manager
from geppetto_app.settings import SettingsStore, parse_settings
from tests.test_desktop_app import FakeTerminal

pytestmark = pytest.mark.usefixtures("remote_api_enabled")  # modo ligado (o padrão do app é desligado)

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = Ed25519PrivateKey.generate()
PUBLIC_B64 = base64.b64encode(PRIVATE.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()
KEYS = licensing.load_public_keys({"k1": PUBLIC_B64})
PAYLOAD = b"beta-dmg" * 1000
SHA = hashlib.sha256(PAYLOAD).hexdigest()
BASE = "https://github.com/Lens-Tech-BR/geppetto-releases/releases/download/"
VERSIONS = {"stable": "0.9.6", "beta": "0.9.7-beta.1"}
HOST = "127.0.0.1:43210"


def envelope(payload):
    body = b64url_encode(json.dumps(payload).encode())
    return {"payload": body, "kid": "k1", "sig": b64url_encode(PRIVATE.sign(f"GEPR1.{body}".encode()))}


def api(versions=None, echo=None, seen=None):
    """API de updates falsa e assinada: a versão depende do canal pedido; `echo` força o canal devolvido."""
    versions = versions or VERSIONS

    def handler(request):
        if request.url.host == "api.github.com":
            raise httpx.ConnectError("offline", request=request)
        channel = request.url.params.get("channel")
        if seen is not None:
            seen.append(channel)
        version = versions[channel]
        return httpx.Response(200, json=envelope({
            "type": "update", "iat": int(time.time()), "nonce": request.url.params.get("nonce"),
            "version": version, "platform": "macos-arm64", "channel": echo or channel,
            "download_url": f"{BASE}v{version}/Geppetto-{version}-macos-arm64.dmg", "sha256": SHA,
            "notes_url": f"https://geppetto.example/notes/{version}", "min_supported": None,
            "released_at": "2026-11-20T00:00:00Z"}))
    return handler


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.delenv("GEPPETTO_API_URL", raising=False)
    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(update, "platform_tag", lambda: "macos-arm64")


async def find(handler, channel, current="0.9.5"):
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        return await update.find_update(client, current=current, keys=KEYS, channel=channel)


# ------------------------------------------------------------------ configuração
def test_update_channel_setting_defaults_migrates_and_validates():
    assert settings_mod.General().update_channel == "stable"
    assert parse_settings({})[0].general.update_channel == "stable"  # app.json antigo, sem a chave
    assert parse_settings({"general": {"update_channel": "beta"}})[0].general.update_channel == "beta"
    assert parse_settings({"general": {"update_channel": " BETA "}})[0].general.update_channel == "beta"
    for bad in ("nightly", "", None, 3, ["beta"]):
        assert parse_settings({"general": {"update_channel": bad}})[0].general.update_channel == "stable"
    assert parse_settings({"general": {"update_channel": "beta"}})[0].to_dict()["general"]["update_channel"] == "beta"


def test_update_channel_persists_in_app_json(tmp_path):
    store = SettingsStore(tmp_path / "app.json")
    data = store.get().to_dict()
    data["general"]["update_channel"] = "beta"
    store.save(data)
    assert SettingsStore(tmp_path / "app.json").get().general.update_channel == "beta"


# ------------------------------------------------------------------ canal pedido e eco
async def test_requested_channel_is_sent_and_echo_must_match():
    seen = []
    event = await find(api(seen=seen), "beta")
    assert seen == ["beta"] and event["version"] == "0.9.7-beta.1" and event["verified"] is True
    assert await find(api(echo="stable"), "beta") is None  # canal ecoado diferente: rejeitado
    assert await find(api(echo="beta"), "stable") is None
    assert (await find(api(), "stable"))["version"] == "0.9.6"
    assert (await find(api(seen=seen), "nonsense"))["version"] == "0.9.6"  # canal inválido = stable


def test_current_channel_follows_settings():
    class M:
        settings = settings_mod.AppSettings()

    assert update.current_channel(M()) == "stable"
    M.settings.general.update_channel = "beta"
    assert update.current_channel(M()) == "beta"
    assert update.current_channel(object()) == "stable"


@pytest.mark.parametrize("newer,older", [
    ("0.9.7", "0.9.7-beta.1"), ("0.9.7-beta.2", "0.9.7-beta.1"), ("0.9.8-beta.1", "0.9.7"),
    ("0.9.7-beta.10", "0.9.7-beta.2"),
])
def test_semver_beta_ordering(newer, older):
    assert update.is_newer(newer, older) and not update.is_newer(older, newer)


def test_no_downgrade_from_beta_to_stable():
    assert not update.is_newer("0.9.6", "0.9.7-beta.1")
    assert not update.is_newer("0.9.7-beta.1", "0.9.7-beta.1")
    assert update.is_prerelease("0.9.7-beta.1") and not update.is_prerelease("0.9.7")


async def test_stable_channel_never_downgrades_a_beta_install():
    assert await find(api(), "stable", current="0.9.7-beta.1") is None
    # e quem está no beta também recebe a estável quando ela é maior
    event = await find(api({"stable": "0.9.8", "beta": "0.9.8"}), "beta", current="0.9.7-beta.1")
    assert event["version"] == "0.9.8"


async def test_stable_channel_ignores_signed_prerelease_but_beta_offers_it():
    # erro de publicação na API: payload assinado 0.9.6-beta.1 devolvido para o canal estável
    leaked = {"stable": "0.9.6-beta.1", "beta": "0.9.6-beta.1"}
    assert await find(api(leaked), "stable") is None
    event = await find(api(leaked), "beta")
    assert event["version"] == "0.9.6-beta.1" and event["verified"] is True


async def test_stable_channel_ignores_prerelease_from_github_fallback():
    def handler(request):
        if request.url.host != "api.github.com":
            raise httpx.ConnectError("offline", request=request)
        return httpx.Response(200, json={"tag_name": "v0.9.6-beta.1"})

    assert await find(handler, "stable") is None


# ------------------------------------------------------------------ fallback GitHub
async def test_github_fallback_beta_lists_releases_and_stays_unverified():
    calls = []

    def handler(request):
        calls.append(request.url.path)
        if request.url.host != "api.github.com":
            raise httpx.ConnectError("offline", request=request)
        if request.url.path.endswith("/releases/latest"):
            return httpx.Response(200, json={"tag_name": "v0.9.6"})
        return httpx.Response(200, json=[
            {"tag_name": "v0.9.7-beta.1", "html_url": "https://evil.example/x", "prerelease": True},
            {"tag_name": "v0.9.6"}, {"tag_name": "v0.9.9-beta.1", "draft": True}, {"tag_name": "lixo"}, 7])

    beta = await find(handler, "beta")
    assert beta == {"type": "update_available", "verified": False, "version": "0.9.7-beta.1",
                    "url": update.GITHUB_RELEASES}
    stable = await find(handler, "stable")
    assert stable["version"] == "0.9.6" and stable["verified"] is False
    assert await find(handler, "beta", current="0.9.7-beta.1") is None


# ------------------------------------------------------------------ versões com sufixo no pacote
def test_packaging_numeric_core_and_full_version():
    import importlib.util  # 'packaging' é também o nome de uma lib do pip: importe por caminho

    spec = importlib.util.spec_from_file_location("geppetto_pkg_metadata", ROOT / "packaging" / "metadata.py")
    metadata = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(metadata)

    assert metadata.numeric_version("0.9.7-beta.1") == "0.9.7"
    assert metadata.numeric_version("v1.2") == "1.2.0"
    assert metadata.numeric_version("0.9.7") == "0.9.7"
    assert metadata.version_tuple("0.9.7-beta.1") == (0, 9, 7, 0)
    assert metadata.version_tuple("0.9.7") == (0, 9, 7, 0)
    spec = (ROOT / "packaging" / "geppetto.spec").read_text(encoding="utf-8")
    assert '"GeppettoVersion": _version' in spec and "metadata.numeric_version(_version)" in spec
    iss = (ROOT / "packaging" / "geppetto.iss").read_text(encoding="utf-8")
    assert "OutputBaseFilename=Geppetto-Setup-{#AppVersion}" in iss and "VersionInfoVersion={#AppVersionNumeric}" in iss


def test_bundle_version_prefers_geppetto_version():
    assert self_update.bundle_version({"CFBundleShortVersionString": "0.9.7"}) == "0.9.7"
    assert self_update.bundle_version({"CFBundleShortVersionString": "0.9.7",
                                       "GeppettoVersion": "0.9.7-beta.1"}) == "0.9.7-beta.1"
    assert self_update.bundle_version({}) == ""


# ------------------------------------------------------------------ integração: app real
def _make_app(tmp_path, monkeypatch, handler, *, current="0.9.5"):
    async def noop(*a, **k):
        return None

    monkeypatch.setattr(update, "__version__", current)
    monkeypatch.setattr(licensing, "RESPONSE_KEYS", {"k1": PUBLIC_B64})
    monkeypatch.setattr(licensing, "new_client", lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(update.notify, "show", lambda *a, **k: None)
    monkeypatch.setattr(licensing.LicenseManager, "refresh", noop)
    monkeypatch.setattr(licensing.LicenseManager, "revalidate_forever", noop)
    monkeypatch.setattr(self_update, "install_capability", lambda ev, **kw: (True, None))
    monkeypatch.setattr(self_update.SelfUpdater, "_prepare", lambda self, dest, version: None)
    monkeypatch.setattr(self_update, "EXIT_DELAY", 0.05)
    FakeTerminal.instances.clear()
    mgr = Manager(SettingsStore(tmp_path / "app.json"), base_url="http://127.0.0.1:1", token="agent-tok",
                  terminal_factory=FakeTerminal, state_path=tmp_path / "ws.json")
    mgr.updater = self_update.SelfUpdater(
        mgr, client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(
            lambda r: httpx.Response(200, content=PAYLOAD, headers={"content-length": str(len(PAYLOAD))}))),
        launcher=lambda f, s: None)
    return server_mod.create_app(mgr, restore=False, ui_token="ui-tok"), mgr


def _until(client, pred, timeout=5.0):
    end, body = time.time() + timeout, None
    while time.time() < end:
        body = client.get("/api/update").json()
        if pred(body):
            return body
        time.sleep(0.02)
    raise AssertionError(f"estado não chegou: {body}")


def test_changing_channel_via_settings_rechecks_and_offers_beta_then_in_app_update(tmp_path, monkeypatch):
    seen = []
    app, mgr = _make_app(tmp_path, monkeypatch, api(seen=seen))
    h = {"Authorization": "Bearer ui-tok", "Host": HOST}
    with TestClient(app, base_url="http://127.0.0.1", headers=h) as client:
        body = _until(client, lambda b: b["available"] is not None)
        assert body["available"]["version"] == "0.9.6" and set(seen) == {"stable"}

        data = client.get("/api/settings").json()
        data["general"]["update_channel"] = "beta"
        assert client.put("/api/settings", json=data).json()["general"]["update_channel"] == "beta"
        body = _until(client, lambda b: b["available"] and b["available"]["version"] == "0.9.7-beta.1")
        assert "beta" in seen and body["available"]["verified"] is True

        assert client.post("/api/update/download").status_code == 202
        body = _until(client, lambda b: b["install"]["state"] == "ready")
        assert body["install"]["version"] == "0.9.7-beta.1"

        # volta para stable: o aviso do beta sai e nenhum downgrade é oferecido (0.9.6 estável > 0.9.5 atual
        # é oferecida, mas a beta 0.9.7-beta.1 não permanece)
        data["general"]["update_channel"] = "stable"
        client.put("/api/settings", json=data)
        body = _until(client, lambda b: b["available"] and b["available"]["version"] == "0.9.6")
        assert body["available"]["version"] == "0.9.6"


def test_beta_user_going_back_to_stable_gets_no_downgrade_offer(tmp_path, monkeypatch):
    app, mgr = _make_app(tmp_path, monkeypatch, api(), current="0.9.7-beta.1")
    h = {"Authorization": "Bearer ui-tok", "Host": HOST}
    with TestClient(app, base_url="http://127.0.0.1", headers=h) as client:
        time.sleep(0.3)
        assert client.get("/api/update").json()["available"] is None  # stable 0.9.6 < 0.9.7-beta.1
        data = client.get("/api/settings").json()
        data["general"]["update_channel"] = "beta"
        client.put("/api/settings", json=data)
        time.sleep(0.3)
        assert client.get("/api/update").json()["available"] is None  # beta oferecida = a mesma instalada


# ------------------------------------------------------------------ integração: pacote macOS com GeppettoVersion
@pytest.mark.skipif(sys.platform != "darwin", reason="hdiutil/codesign/ditto só no macOS")
def test_real_macos_prepare_accepts_beta_geppetto_version(tmp_path):
    def make(path: Path, ident: str, short: str, full: str | None):
        (path / "Contents" / "MacOS").mkdir(parents=True)
        shutil.copy("/bin/echo", path / "Contents" / "MacOS" / "Fake")
        info = {"CFBundleIdentifier": ident, "CFBundleExecutable": "Fake", "CFBundleShortVersionString": short,
                "CFBundleVersion": short, "CFBundlePackageType": "APPL"}
        if full:
            info["GeppettoVersion"] = full
        (path / "Contents" / "Info.plist").write_bytes(plistlib.dumps(info))
        subprocess.run(["codesign", "-s", "-", "--force", "--deep", str(path)], check=True, capture_output=True)

    src = tmp_path / "src"
    src.mkdir()
    make(src / "Geppetto.app", "br.test.geppetto", "9.9.9", "9.9.9-beta.1")
    dmg = tmp_path / "Geppetto-9.9.9-beta.1-macos-arm64.dmg"
    subprocess.run(["hdiutil", "create", "-srcfolder", str(src), "-volname", "G", "-format", "UDZO", "-ov", str(dmg)],
                   check=True, capture_output=True)
    cur = tmp_path / "Apps" / "Geppetto.app"
    make(cur, "br.test.geppetto", "0.0.1", None)
    staged = self_update.prepare_macos(dmg, "9.9.9-beta.1", cur, current_version="0.9.5")
    assert staged.is_dir() and staged.name == ".Geppetto.app.update-9.9.9-beta.1"
    assert self_update._version_of(staged) == "9.9.9-beta.1"
    shutil.rmtree(staged)
    with pytest.raises(self_update.UpdateError):  # evento diz 9.9.9 mas o pacote é beta
        self_update.prepare_macos(dmg, "9.9.9", cur, current_version="0.9.5")
