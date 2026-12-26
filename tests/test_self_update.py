"""Update in-app (`geppetto_app/self_update.py`): download, preparação, aplicação, rotas e integração."""

import asyncio
import hashlib
import json
import os
import plistlib
import shutil
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from geppetto_app import licensing, self_update, update
from geppetto_app import server as server_mod
from geppetto_app.manager import Agent, Manager, Workspace
from geppetto_app.self_update import UpdateError
from geppetto_app.settings import SettingsStore
from tests.test_desktop_app import FakeTerminal

pytestmark = pytest.mark.usefixtures("remote_api_enabled")  # modo ligado (o padrão do app é desligado)

ROOT = Path(__file__).resolve().parents[1]
HOST = "127.0.0.1:43210"
BASE = "https://github.com/Lens-Tech-BR/geppetto-releases/releases/download/v9.9.9/"
DMG_URL = BASE + "Geppetto-9.9.9-macos-arm64.dmg"
EXE_URL = BASE + "Geppetto-Setup-9.9.9.exe"


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    for key in [k for k in os.environ if k.startswith("GEPPETTO_")]:
        monkeypatch.delenv(key)
    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path / "home"))


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)


def _event(data: bytes = b"payload", url: str = DMG_URL, version: str = "9.9.9") -> dict:
    return {"type": "update_available", "verified": True, "version": version, "download_url": url,
            "sha256": _sha(data), "url": url, "min_supported": None}


# ------------------------------------------------------------------ download
async def test_download_ok_reports_progress_and_leaves_no_part(tmp_path):
    data = b"x" * 700_000
    seen = []

    def handler(req):
        return httpx.Response(200, content=data, headers={"content-length": str(len(data))})

    dest = tmp_path / "d" / "Geppetto.dmg"
    async with _client(handler) as c:
        out = await self_update.download_file(c, DMG_URL, dest, _sha(data), progress=lambda r, t: seen.append((r, t)))
    assert out.read_bytes() == data and not dest.with_name(dest.name + ".part").exists()
    assert seen and seen[-1] == (len(data), len(data))


async def test_download_follows_github_cdn_redirect(tmp_path):
    def handler(req):
        if req.url.host == "github.com":
            return httpx.Response(302, headers={"location": "https://objects.githubusercontent.com/abc?sig=1"})
        assert req.url.host == "objects.githubusercontent.com"
        return httpx.Response(200, content=b"ok")

    async with _client(handler) as c:
        out = await self_update.download_file(c, DMG_URL, tmp_path / "f.dmg", _sha(b"ok"))
    assert out.read_bytes() == b"ok"


@pytest.mark.parametrize("location", [
    "https://evil.example.com/x.dmg",
    "http://objects.githubusercontent.com/x.dmg",
    "https://user:pw@objects.githubusercontent.com/x.dmg",
    "https://objects.githubusercontent.com:8443/x.dmg",
])
async def test_download_rejects_bad_redirect(tmp_path, location):
    def handler(req):
        return httpx.Response(302, headers={"location": location})

    dest = tmp_path / "f.dmg"
    async with _client(handler) as c:
        with pytest.raises(UpdateError) as exc:
            await self_update.download_file(c, DMG_URL, dest, _sha(b"ok"))
    assert exc.value.code == "bad_redirect" and not dest.exists()


async def test_download_limits_redirect_hops(tmp_path):
    def handler(req):
        return httpx.Response(302, headers={"location": "https://objects.githubusercontent.com/again"})

    async with _client(handler) as c:
        with pytest.raises(UpdateError) as exc:
            await self_update.download_file(c, DMG_URL, tmp_path / "f.dmg", _sha(b"ok"))
    assert exc.value.code == "bad_redirect"


async def test_download_rejects_first_url_outside_allowlist(tmp_path):
    async with _client(lambda r: httpx.Response(200, content=b"ok")) as c:
        with pytest.raises(UpdateError):
            await self_update.download_file(c, "http://github.com/Lens-Tech-BR/geppetto-releases/x.dmg",
                                            tmp_path / "f.dmg", _sha(b"ok"))


async def test_download_checksum_mismatch_deletes_files(tmp_path):
    dest = tmp_path / "f.dmg"
    async with _client(lambda r: httpx.Response(200, content=b"adulterado")) as c:
        with pytest.raises(UpdateError) as exc:
            await self_update.download_file(c, DMG_URL, dest, _sha(b"original"))
    assert exc.value.code == "checksum_mismatch"
    assert not dest.exists() and not dest.with_name("f.dmg.part").exists()


async def test_download_too_large_by_header_and_by_stream(tmp_path):
    async with _client(lambda r: httpx.Response(200, content=b"a" * 100, headers={"content-length": "100"})) as c:
        with pytest.raises(UpdateError) as exc:
            await self_update.download_file(c, DMG_URL, tmp_path / "a.dmg", _sha(b"a"), max_bytes=50)
    assert exc.value.code == "too_large"

    class Lying(httpx.AsyncByteStream):  # sem content-length: o limite vale sobre os bytes recebidos
        async def __aiter__(self):
            for _ in range(10):
                yield b"a" * 10

    async with _client(lambda r: httpx.Response(200, stream=Lying())) as c:
        with pytest.raises(UpdateError) as exc:
            await self_update.download_file(c, DMG_URL, tmp_path / "b.dmg", _sha(b"a"), max_bytes=50)
    assert exc.value.code == "too_large" and not (tmp_path / "b.dmg.part").exists()


async def test_download_cancel_cleans_part(tmp_path):
    async with _client(lambda r: httpx.Response(200, content=b"a" * 1000)) as c:
        with pytest.raises(UpdateError) as exc:
            await self_update.download_file(c, DMG_URL, tmp_path / "c.dmg", _sha(b"a"), is_cancelled=lambda: True)
    assert exc.value.code == "cancelled" and not (tmp_path / "c.dmg.part").exists()


async def test_download_network_errors(tmp_path):
    def boom(req):
        raise httpx.ConnectError("sem rede")

    async with _client(boom) as c:
        with pytest.raises(UpdateError) as exc:
            await self_update.download_file(c, DMG_URL, tmp_path / "n.dmg", _sha(b"a"))
    assert exc.value.code == "network"
    async with _client(lambda r: httpx.Response(503)) as c:
        with pytest.raises(UpdateError) as exc:
            await self_update.download_file(c, DMG_URL, tmp_path / "n.dmg", _sha(b"a"))
    assert exc.value.code == "network"


# ------------------------------------------------------------------ can_install_in_app
def _bundle(tmp_path) -> Path:
    exe = tmp_path / "Apps" / "Geppetto.app" / "Contents" / "MacOS" / "Geppetto"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    return exe


def test_install_capability_reasons(tmp_path, monkeypatch):
    exe = _bundle(tmp_path)
    ev = _event()
    cap = self_update.install_capability
    assert cap(ev, frozen=False, platform="darwin", exe=exe) == (False, "dev_mode")
    assert cap({**ev, "verified": False}, frozen=True, platform="darwin", exe=exe) == (False, "unverified")
    assert cap(None, frozen=True, platform="darwin", exe=exe) == (False, None)
    assert cap(ev, frozen=True, platform="linux", exe=exe) == (False, "platform")
    assert cap(_event(url=EXE_URL), frozen=True, platform="darwin", exe=exe) == (False, "unsupported_package")
    assert cap(ev, frozen=True, platform="win32", exe=exe) == (False, "unsupported_package")
    assert cap(ev, frozen=True, platform="darwin", exe=exe) == (True, None)
    assert cap(_event(url=EXE_URL), frozen=True, platform="win32", exe=exe) == (True, None)
    # App Translocation
    trans = tmp_path / "private" / "AppTranslocation" / "X" / "d" / "Geppetto.app" / "Contents" / "MacOS" / "Geppetto"
    trans.parent.mkdir(parents=True)
    trans.write_bytes(b"")
    assert cap(ev, frozen=True, platform="darwin", exe=trans) == (False, "translocated")
    # não gravável / volume só-leitura
    monkeypatch.setattr(self_update.os, "access", lambda p, m: False)
    assert cap(ev, frozen=True, platform="darwin", exe=exe) == (False, "not_writable")
    assert cap(_event(url=EXE_URL), frozen=True, platform="win32", exe=exe) == (False, "not_writable")
    monkeypatch.undo()
    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(self_update, "_read_only_volume", lambda p: True)
    assert cap(ev, frozen=True, platform="darwin", exe=exe) == (False, "not_writable")


# ------------------------------------------------------------------ apply_staged_update
def _app(path: Path, version: str) -> Path:
    (path / "Contents").mkdir(parents=True)
    (path / "Contents" / "Info.plist").write_bytes(plistlib.dumps(
        {"CFBundleIdentifier": "br.test.app", "CFBundleShortVersionString": version}))
    (path / "Contents" / "marker").write_text(version)
    return path


def _last(tmp_path) -> dict:
    return json.loads((tmp_path / "home" / "updates" / "last.json").read_text())


def test_apply_swaps_bundles_and_records_result(tmp_path):
    target, staged = _app(tmp_path / "Geppetto.app", "0.9.5"), _app(tmp_path / ".Geppetto.app.update-9.9.9", "9.9.9")
    opened = []
    rc = self_update.apply_staged_update(1, staged, target, True, pid_alive=lambda p: False, opener=opened.append)
    assert rc == 0 and (target / "Contents" / "marker").read_text() == "9.9.9"
    assert opened == [target] and not staged.exists()
    assert not [p for p in tmp_path.iterdir() if ".old-" in p.name]
    last = _last(tmp_path)
    assert last["ok"] is True and last["from"] == "0.9.5" and last["to"] == "9.9.9" and last["error"] is None


def test_apply_waits_for_pid_to_exit(tmp_path):
    target, staged = _app(tmp_path / "Geppetto.app", "0.9.5"), _app(tmp_path / ".s", "9.9.9")
    calls = iter([True, True, False])
    rc = self_update.apply_staged_update(1, staged, target, False, poll=0.01, pid_alive=lambda p: next(calls))
    assert rc == 0 and (target / "Contents" / "marker").read_text() == "9.9.9"


def test_apply_rolls_back_when_second_rename_fails(tmp_path, monkeypatch):
    target, staged = _app(tmp_path / "Geppetto.app", "0.9.5"), _app(tmp_path / ".s", "9.9.9")
    real, n = os.rename, {"i": 0}

    def flaky(src, dst):
        n["i"] += 1
        if n["i"] == 2:
            raise OSError("boom")
        return real(src, dst)

    monkeypatch.setattr(self_update.os, "rename", flaky)
    rc = self_update.apply_staged_update(1, staged, target, True, pid_alive=lambda p: False,
                                         opener=lambda t: pytest.fail("não deve reabrir"))
    assert rc == 1 and (target / "Contents" / "marker").read_text() == "0.9.5"
    assert _last(tmp_path)["ok"] is False and _last(tmp_path)["error"] == "apply_failed"


def test_apply_aborts_without_touching_target_if_pid_never_exits(tmp_path):
    target, staged = _app(tmp_path / "Geppetto.app", "0.9.5"), _app(tmp_path / ".s", "9.9.9")
    rc = self_update.apply_staged_update(1, staged, target, True, wait_seconds=0.05, poll=0.01,
                                         pid_alive=lambda p: True, opener=lambda t: pytest.fail("não reabre"))
    assert rc == 1 and (target / "Contents" / "marker").read_text() == "0.9.5"
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".Geppetto.app.old")] == []
    assert _last(tmp_path)["ok"] is False


def test_apply_cli_parses_arguments(tmp_path, monkeypatch):
    got = {}
    monkeypatch.setattr(self_update, "apply_staged_update", lambda pid, s, t, r: got.update(pid=pid, s=s, t=t, r=r) or 0)
    assert self_update.run_apply_update_cli(["--pid", "42", "--staged", "/a", "--target", "/b", "--no-relaunch"]) == 0
    assert got == {"pid": 42, "s": Path("/a"), "t": Path("/b"), "r": False}
    assert self_update.run_apply_update_cli(["--pid", "x"]) == 2
    assert self_update.run_apply_update_cli(["--bogus"]) == 2


def test_macos_applier_is_detached_and_uses_helper(tmp_path, monkeypatch):
    captured = {}
    monkeypatch.setattr(self_update, "popen_hidden", lambda argv, **kw: captured.update(argv=argv, kw=kw))
    monkeypatch.setattr(self_update.paths, "helper_argv", lambda: ["/App/Geppetto.app/Contents/MacOS/geppetto-helper"])
    self_update.launch_applier_macos(tmp_path / "s", tmp_path / "t")
    argv = captured["argv"]
    assert argv[0].endswith("geppetto-helper") and argv[1] == "apply-update"
    assert argv[argv.index("--pid") + 1] == str(os.getpid())
    assert captured["kw"]["start_new_session"] is True


# ------------------------------------------------------------------ Windows
def test_windows_installer_argv_and_breakaway(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(self_update, "popen_hidden", lambda argv, **kw: calls.append((argv, kw)))
    installer = tmp_path / "Geppetto-Setup-9.9.9.exe"
    self_update.launch_installer_windows(installer)
    argv, kw = calls[0]
    assert argv[0] == str(installer)
    for flag in ("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS", "/RELAUNCH=1"):
        assert flag in argv
    assert argv[-1] == f"/LOG={installer.parent / 'install.log'}"
    assert kw["creationflags"] & self_update.CREATE_BREAKAWAY_FROM_JOB
    assert kw["creationflags"] & self_update.DETACHED_PROCESS


def test_windows_installer_falls_back_without_breakaway(tmp_path, monkeypatch):
    calls = []

    def popen(argv, **kw):
        calls.append(kw["creationflags"])
        if kw["creationflags"] & self_update.CREATE_BREAKAWAY_FROM_JOB:
            raise PermissionError("job externo")

    monkeypatch.setattr(self_update, "popen_hidden", popen)
    self_update.launch_installer_windows(tmp_path / "s.exe")
    assert len(calls) == 2 and not calls[1] & self_update.CREATE_BREAKAWAY_FROM_JOB


def test_windows_app_job_allows_breakaway_but_terminals_do_not():
    from geppetto_app import winjob
    assert winjob._BREAKAWAY_OK == 0x0800
    src = Path(winjob.__file__).read_text(encoding="utf-8")
    assert "Job(_KILL_ON_JOB_CLOSE | _BREAKAWAY_OK)" in src  # job do app
    assert "def __init__(self, flags: int = _KILL_ON_JOB_CLOSE)" in src  # jobs dos CLIs: sem breakaway


def test_windows_signature_rules(tmp_path, monkeypatch):
    sigs = {}
    monkeypatch.setattr(self_update, "authenticode", lambda p: sigs.get(Path(p).name))
    installer = tmp_path / "setup.exe"
    # app atual não assinado: vale só o SHA-256
    self_update.verify_windows_installer(installer, tmp_path / "Geppetto.exe")
    sigs["Geppetto.exe"] = ("Valid", "CN=Lens Tech")
    with pytest.raises(UpdateError) as exc:  # instalador sem assinatura
        self_update.verify_windows_installer(installer, tmp_path / "Geppetto.exe")
    assert exc.value.code == "bad_package"
    sigs["setup.exe"] = ("Valid", "CN=Outra Empresa")
    with pytest.raises(UpdateError):
        self_update.verify_windows_installer(installer, tmp_path / "Geppetto.exe")
    sigs["setup.exe"] = ("Valid", "CN=Lens Tech")
    self_update.verify_windows_installer(installer, tmp_path / "Geppetto.exe")


def test_inno_script_relaunches_when_asked():
    iss = (ROOT / "packaging" / "geppetto.iss").read_text(encoding="utf-8")
    assert 'Filename: "{app}\\Geppetto.exe"; Flags: nowait skipifnotsilent; Check: ShouldRelaunch' in iss
    assert "function ShouldRelaunch: Boolean;" in iss and "{param:RELAUNCH|0}') = '1'" in iss
    assert 'Description: "Abrir Geppetto"; Flags: nowait postinstall skipifsilent' in iss  # interativo intacto


# ------------------------------------------------------------------ last.json
class _Mgr:
    def __init__(self):
        self.pending_notices = []

    def _t(self, pt, en):
        return pt


def test_last_json_becomes_notice_and_updates_dir_is_cleaned(tmp_path):
    updates = tmp_path / "home" / "updates"
    (updates / "9.9.9").mkdir(parents=True)
    (updates / "9.9.9" / "x.dmg").write_bytes(b"1")
    (updates / "last.json").write_text(json.dumps({"from": "0.9.5", "to": "9.9.9", "ok": True, "error": None, "at": 1}))
    outside = tmp_path / "fora.txt"
    outside.write_text("fica")
    (updates / "link").symlink_to(outside)
    mgr = _Mgr()
    self_update.consume_last_result(mgr)
    assert mgr.pending_notices == [{"type": "notice", "level": "info", "text": "Geppetto atualizado para v9.9.9"}]
    assert list(updates.iterdir()) == [] and outside.read_text() == "fica"

    (updates / "last.json").write_text(json.dumps({"from": "0.9.5", "to": "9.9.9", "ok": False, "error": "apply_failed"}))
    mgr2 = _Mgr()
    self_update.consume_last_result(mgr2)
    assert mgr2.pending_notices[0]["level"] == "error" and "apply_failed" in mgr2.pending_notices[0]["text"]
    assert not (updates / "last.json").exists()


# ------------------------------------------------------------------ integração: rotas, /ws, estado
def _make_app(tmp_path, monkeypatch, handler, *, launched=None, exits=None):
    async def noop(*a, **k):
        return None

    monkeypatch.setattr(update, "check_for_updates", noop)
    monkeypatch.setattr(licensing.LicenseManager, "refresh", noop)
    monkeypatch.setattr(licensing.LicenseManager, "revalidate_forever", noop)
    monkeypatch.setattr(self_update, "install_capability", lambda ev, **kw: (True, None))
    monkeypatch.setattr(self_update.SelfUpdater, "_prepare", lambda self, dest, version: None)
    monkeypatch.setattr(self_update, "EXIT_DELAY", 0.05)
    FakeTerminal.instances.clear()
    mgr = Manager(SettingsStore(tmp_path / "app.json"), base_url="http://127.0.0.1:1", token="agent-tok",
                  terminal_factory=FakeTerminal, state_path=tmp_path / "ws.json")
    mgr.updater = self_update.SelfUpdater(
        mgr, client_factory=lambda: _client(handler),
        launcher=lambda f, s: launched.append((f, s)) if launched is not None else None)
    app = server_mod.create_app(mgr, restore=False, ui_token="ui-tok")
    return app, mgr


def _wait(client, pred, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        body = client.get("/api/update").json()
        if pred(body["install"]):
            return body
        time.sleep(0.02)
    raise AssertionError(f"estado não chegou: {body}")


def test_update_routes_state_machine_ws_events_and_install(tmp_path, monkeypatch):
    payload = b"d" * 600_000
    launched, exits = [], []
    app, mgr = _make_app(tmp_path, monkeypatch, lambda r: httpx.Response(200, content=payload,
                    headers={"content-length": str(len(payload))}), launched=launched)
    mgr.request_exit = lambda: exits.append(1)
    h = {"Authorization": "Bearer ui-tok", "Host": HOST}
    with TestClient(app, base_url="http://127.0.0.1:43210", headers=h) as client:
        # sem update verificado
        body = client.get("/api/update").json()
        assert body["available"] is None and body["install"]["state"] == "idle"
        assert client.post("/api/update/download").status_code == 409
        assert client.post("/api/update/install", json={"confirm": True}).status_code == 409
        assert client.get("/api/update", headers={"Authorization": "Bearer agent-tok", "Host": HOST}).status_code == 401

        mgr.latest_update = _event(payload)
        with client.websocket_connect("/ws?token=ui-tok", headers={"Host": HOST}) as ws:
            assert ws.receive_json()["type"] == "snapshot"
            res = client.post("/api/update/download")
            assert res.status_code == 202 and res.json()["state"] == "downloading"
            assert client.post("/api/update/download").status_code == 202  # idempotente
            seen = []
            while True:
                msg = ws.receive_json()
                if msg["type"] != "update_progress":
                    continue
                seen.append(msg["state"])
                if msg["state"] == "ready":
                    break
            assert seen[0] == "downloading" and "verifying" in seen and seen[-1] == "ready"
            assert set(msg) >= {"state", "version", "received", "total", "error", "can_install_in_app",
                                "reason", "running_agents"}
            assert client.post("/api/update/install", json={}).status_code == 409  # sem confirm
            assert client.post("/api/update/install", json={"confirm": False}).status_code == 409
            res = client.post("/api/update/install", json={"confirm": True})
            assert res.status_code == 202 and res.json()["state"] == "installing"
            deadline = time.time() + 3
            while not exits and time.time() < deadline:
                time.sleep(0.02)
        assert len(launched) == 1 and exits == [1]
        assert launched[0][0].name == "Geppetto-9.9.9-macos-arm64.dmg" and launched[0][0].is_file()
        assert client.post("/api/update/cancel").status_code == 409  # instalando


def test_update_cancel_checksum_and_new_version_reset(tmp_path, monkeypatch):
    payload = b"d" * 1000
    app, mgr = _make_app(tmp_path, monkeypatch, lambda r: httpx.Response(200, content=payload))
    h = {"Authorization": "Bearer ui-tok", "Host": HOST}
    with TestClient(app, base_url="http://127.0.0.1:43210", headers=h) as client:
        # checksum errado -> error/checksum_mismatch, nada no disco
        mgr.latest_update = _event(b"outro")
        assert client.post("/api/update/download").status_code == 202
        st = _wait(client, lambda s: s["state"] == "error")["install"]
        assert st["error"] == {"code": "checksum_mismatch"}
        assert not list((tmp_path / "home" / "updates" / "9.9.9").glob("*"))
        # novo download ok -> ready; cancelar volta a idle e apaga
        mgr.latest_update = _event(payload)
        assert client.post("/api/update/download").status_code == 202
        _wait(client, lambda s: s["state"] == "ready")
        res = client.post("/api/update/cancel")
        assert res.status_code == 200 and res.json()["state"] == "idle" and res.json()["version"] is None
        assert not list((tmp_path / "home" / "updates" / "9.9.9").glob("*"))
        # pronto de versão antiga é zerado quando chega um verificado de outra versão
        assert client.post("/api/update/download").status_code == 202
        _wait(client, lambda s: s["state"] == "ready")
        newer = _event(payload, url=BASE.replace("9.9.9", "10.0.0") + "Geppetto-10.0.0-macos-arm64.dmg", version="10.0.0")
        mgr.updater.enrich(newer)
        assert client.get("/api/update").json()["install"]["state"] == "idle"
        assert newer["can_install_in_app"] is True and newer["reason"] is None


def test_update_download_409_when_cannot_install_in_app(tmp_path, monkeypatch):
    app, mgr = _make_app(tmp_path, monkeypatch, lambda r: httpx.Response(200, content=b"x"))
    monkeypatch.setattr(self_update, "install_capability", lambda ev, **kw: (False, "dev_mode"))
    h = {"Authorization": "Bearer ui-tok", "Host": HOST}
    with TestClient(app, base_url="http://127.0.0.1:43210", headers=h) as client:
        mgr.latest_update = _event(b"x")
        res = client.post("/api/update/download")
        assert res.status_code == 409
        install = client.get("/api/update").json()["install"]
        assert install["can_install_in_app"] is False and install["reason"] == "dev_mode"


def test_update_routes_do_not_require_license(tmp_path, monkeypatch):
    app, mgr = _make_app(tmp_path, monkeypatch, lambda r: httpx.Response(200, content=b"x"))
    h = {"Authorization": "Bearer ui-tok", "Host": HOST}
    with TestClient(app, base_url="http://127.0.0.1:43210", headers=h) as client:
        mgr.license_valid = False  # sem licença
        assert mgr.is_licensed() is False
        assert client.get("/api/update").status_code == 200
        assert client.post("/api/update/cancel").status_code == 200


async def test_install_exits_normally_and_sessions_stay_resumable(tmp_path, monkeypatch):
    """O encerramento normal (`manager.shutdown`) grava os snapshots; cada CLI continua retomável."""
    FakeTerminal.instances.clear()
    mgr = Manager(SettingsStore(tmp_path / "app.json"), base_url="http://127.0.0.1:1", token="t",
                  terminal_factory=FakeTerminal, state_path=tmp_path / "ws.json")
    clis = ["claude", "agy", "codex", "cursor", "gemini"]
    for cli in clis:
        ws = Workspace(id=f"w-{cli}", name=cli, cwd=str(tmp_path), orchestrator_profile=f"{cli}-x",
                       orchestrator_id=f"a-{cli}", orchestrator_session_id=f"sess-{cli}", open=True)
        mgr.workspaces[ws.id] = ws
        mgr.agents[f"a-{cli}"] = Agent(id=f"a-{cli}", workspace_id=ws.id, role="orchestrator", profile_id=f"{cli}-x",
                                       provider_id=cli, adapter="generic", model="m", title=cli, cwd=str(tmp_path),
                                       session_id=f"sess-{cli}", status="idle")
    launched, exited = [], asyncio.Event()
    loop = asyncio.get_running_loop()

    async def normal_exit():  # o que o desktop faz: janela fecha -> backend.exit -> lifespan -> shutdown
        await mgr.shutdown()
        exited.set()

    mgr.request_exit = lambda: loop.create_task(normal_exit())
    monkeypatch.setattr(self_update, "EXIT_DELAY", 0.01)
    up = self_update.SelfUpdater(mgr, launcher=lambda f, s: launched.append(1))
    mgr.latest_update = _event()
    up.state, up.version = "ready", "9.9.9"
    state = await up.install(True)
    assert state["state"] == "installing"
    await asyncio.wait_for(exited.wait(), 3)
    assert launched == [1]
    saved = json.loads((tmp_path / "ws.json").read_text())
    by_id = {w["id"]: w for w in saved["workspaces"]}
    for cli in clis:
        assert by_id[f"w-{cli}"]["open"] is True and by_id[f"w-{cli}"]["orchestrator_session_id"] == f"sess-{cli}"
    assert {a["session_id"] for a in saved["agents"]} == {f"sess-{c}" for c in clis}

    # depois do reinício: tudo volta e os orquestradores abertos são retomados
    mgr2 = Manager(SettingsStore(tmp_path / "app.json"), base_url="http://127.0.0.1:1", token="t",
                   terminal_factory=FakeTerminal, state_path=tmp_path / "ws.json")
    opened = []

    async def fake_open():
        opened.extend(w.id for w in mgr2.workspaces.values() if w.open)

    mgr2.ensure_open_orchestrators = fake_open
    await mgr2._restore()
    assert sorted(opened) == sorted(f"w-{c}" for c in clis)
    assert all(mgr2.workspaces[f"w-{c}"].orchestrator_session_id == f"sess-{c}" for c in clis)


async def test_install_failure_keeps_app_running(tmp_path, monkeypatch):
    mgr = Manager(SettingsStore(tmp_path / "app.json"), base_url="http://127.0.0.1:1", token="t",
                  terminal_factory=FakeTerminal, state_path=tmp_path / "ws.json")
    mgr.request_exit = lambda: pytest.fail("não pode sair se o aplicador falhou")

    def boom(f, s):
        raise OSError("sem permissão")

    up = self_update.SelfUpdater(mgr, launcher=boom)
    mgr.latest_update = _event()
    up.state, up.version = "ready", "9.9.9"
    state = await up.install(True)
    assert state["state"] == "error" and state["error"] == {"code": "apply_failed"}


async def test_update_available_event_gets_install_capability(tmp_path, monkeypatch):
    monkeypatch.setattr(self_update, "install_capability", lambda ev, **kw: (False, "translocated"))
    mgr = Manager(SettingsStore(tmp_path / "app.json"), base_url="http://127.0.0.1:1", token="t",
                  terminal_factory=FakeTerminal, state_path=tmp_path / "ws.json")
    mgr.updater = self_update.SelfUpdater(mgr)
    event = _event()

    async def fake_find(client=None, **kw):
        return event

    monkeypatch.setattr(update, "find_update", fake_find)
    monkeypatch.setattr(update.notify, "show", lambda *a, **k: None)
    sent = []
    mgr.broadcast = sent.append
    await update.check_for_updates(mgr, once=True)
    ev = next(e for e in sent if e["type"] == "update_available")
    assert ev["can_install_in_app"] is False and ev["reason"] == "translocated"


async def test_update_arriving_after_ui_emits_installable_state(tmp_path, monkeypatch):
    """Regressão: a UI abre sem update (state_dict não instalável) e o update chega depois."""
    exe = _bundle(tmp_path)
    real = self_update.install_capability
    monkeypatch.setattr(self_update, "install_capability",
                        lambda ev, **kw: real(ev, frozen=True, platform="darwin", exe=exe))
    mgr = Manager(SettingsStore(tmp_path / "app.json"), base_url="http://127.0.0.1:1", token="t",
                  terminal_factory=FakeTerminal, state_path=tmp_path / "ws.json")
    mgr.updater = self_update.SelfUpdater(mgr)
    before = mgr.updater.state_dict()
    assert before["can_install_in_app"] is False and before["reason"] is None
    event = _event()

    async def fake_find(client=None, **kw):
        return event

    monkeypatch.setattr(update, "find_update", fake_find)
    monkeypatch.setattr(update.notify, "show", lambda *a, **k: None)
    sent = []
    mgr.broadcast = sent.append
    await update.check_for_updates(mgr, once=True)
    assert next(e for e in sent if e["type"] == "update_available")["can_install_in_app"] is True
    progress = [e for e in sent if e["type"] == "update_progress"]
    assert progress and progress[-1]["can_install_in_app"] is True and progress[-1]["reason"] is None


# ------------------------------------------------------------------ integração REAL (macOS)
@pytest.mark.skipif(sys.platform != "darwin", reason="hdiutil/codesign/ditto só no macOS")
async def test_real_macos_dmg_download_prepare_and_apply(tmp_path, monkeypatch):
    def make_app(path: Path, version: str) -> Path:
        (path / "Contents" / "MacOS").mkdir(parents=True)
        shutil.copy("/bin/echo", path / "Contents" / "MacOS" / "Fake")
        (path / "Contents" / "Info.plist").write_bytes(plistlib.dumps({
            "CFBundleIdentifier": "br.test.geppetto", "CFBundleExecutable": "Fake",
            "CFBundleShortVersionString": version, "CFBundleVersion": version, "CFBundlePackageType": "APPL"}))
        subprocess.run(["codesign", "-s", "-", "--force", "--deep", str(path)], check=True, capture_output=True)
        return path

    src = tmp_path / "src"
    src.mkdir()
    make_app(src / "Geppetto.app", "9.9.9")
    dmg = tmp_path / "Geppetto-9.9.9-macos-arm64.dmg"
    subprocess.run(["hdiutil", "create", "-srcfolder", str(src), "-volname", "Geppetto", "-format", "UDZO",
                    "-ov", str(dmg)], check=True, capture_output=True)
    data = dmg.read_bytes()

    # download pelo MockTransport -> arquivo verificado
    async with _client(lambda r: httpx.Response(200, content=data)) as c:
        got = await self_update.download_file(c, DMG_URL, tmp_path / "dl" / dmg.name, _sha(data))
    assert got.read_bytes() == data

    # preparação: monta, copia, valida, desmonta
    installed = tmp_path / "Applications"
    installed.mkdir()
    current = make_app(installed / "Geppetto.app", "0.0.1")
    staged = self_update.prepare_macos(got, "9.9.9", current, current_version="0.9.5")
    assert staged.is_dir() and staged.parent == installed and staged.name == ".Geppetto.app.update-9.9.9"
    mounts = subprocess.run(["hdiutil", "info"], capture_output=True, text=True).stdout
    assert "mnt-" not in mounts  # desmontado
    assert (staged / "Contents" / "Info.plist").is_file()

    # aplicador real, como subprocesso, contra o alvo temporário (PID já morto)
    done = subprocess.Popen([sys.executable, "-c", "pass"])
    done.wait()
    env = {**os.environ, "GEPPETTO_HOME": str(tmp_path / "home"), "PYTHONPATH": str(ROOT)}
    res = subprocess.run([sys.executable, "-m", "geppetto_app.helper", "apply-update", "--pid", str(done.pid),
                          "--staged", str(staged), "--target", str(current), "--no-relaunch"],
                         cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    with open(current / "Contents" / "Info.plist", "rb") as fh:
        assert plistlib.load(fh)["CFBundleShortVersionString"] == "9.9.9"
    assert not staged.exists() and not [p for p in installed.iterdir() if ".old-" in p.name]
    last = _last(tmp_path)
    assert last["ok"] is True and last["from"] == "0.0.1" and last["to"] == "9.9.9"
    subprocess.run(["codesign", "--verify", "--deep", "--strict", str(current)], check=True)


@pytest.mark.skipif(sys.platform != "darwin", reason="hdiutil/codesign/ditto só no macOS")
async def test_real_macos_prepare_rejects_other_bundle_id_and_old_version(tmp_path):
    def make(path: Path, ident: str, version: str):
        (path / "Contents" / "MacOS").mkdir(parents=True)
        shutil.copy("/bin/echo", path / "Contents" / "MacOS" / "Fake")
        (path / "Contents" / "Info.plist").write_bytes(plistlib.dumps({
            "CFBundleIdentifier": ident, "CFBundleExecutable": "Fake", "CFBundleShortVersionString": version,
            "CFBundleVersion": version, "CFBundlePackageType": "APPL"}))
        subprocess.run(["codesign", "-s", "-", "--force", "--deep", str(path)], check=True, capture_output=True)

    src = tmp_path / "src"
    src.mkdir()
    make(src / "Geppetto.app", "br.outro.app", "9.9.9")
    dmg = tmp_path / "x.dmg"
    subprocess.run(["hdiutil", "create", "-srcfolder", str(src), "-volname", "G", "-format", "UDZO", "-ov", str(dmg)],
                   check=True, capture_output=True)
    cur = tmp_path / "Apps" / "Geppetto.app"
    make(cur, "br.test.geppetto", "0.0.1")
    with pytest.raises(UpdateError) as exc:
        self_update.prepare_macos(dmg, "9.9.9", cur, current_version="0.9.5")
    assert exc.value.code == "bad_package" and not self_update.staged_path(cur, "9.9.9").exists()
    with pytest.raises(UpdateError) as exc:  # versão do pacote != versão do evento
        self_update.prepare_macos(dmg, "9.9.8", cur, current_bundle_id="br.outro.app", current_version="0.9.5")
    assert exc.value.code == "bad_package"
