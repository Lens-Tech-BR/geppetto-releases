"""Diálogos nativos via API local (a CSP sem 'unsafe-eval' quebra a ponte JS do pywebview)."""

import threading
import time
from pathlib import Path

from fastapi.testclient import TestClient

from tests.test_sec_web_hardening import _make_app

AUTH = {"Authorization": "Bearer ui-tok"}
ROOT = Path(__file__).resolve().parent.parent


def _client(tmp_path, monkeypatch):
    app, mgr = _make_app(tmp_path, monkeypatch)
    return TestClient(app, base_url="http://127.0.0.1:43210"), mgr


def test_requires_token(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch)[0] as c:
        assert c.post("/api/native/pick-folder").status_code in (401, 403)
        assert c.post("/api/native/open-url", json={"url": "https://a.com"}).status_code in (401, 403)


def _spy(mgr):
    events = []
    mgr.broadcast = events.append
    return events


def _wait_result(events, pick_id, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        for e in events:
            if e.get("type") == "pick_folder_result" and e["id"] == pick_id:
                return e
        time.sleep(0.02)
    raise AssertionError("pick_folder_result não chegou")


def test_pick_folder_unavailable_and_fake(tmp_path, monkeypatch):
    c, mgr = _client(tmp_path, monkeypatch)
    events = _spy(mgr)
    with c:
        assert c.post("/api/native/pick-folder", headers=AUTH).json() == {"id": None, "error": "unavailable"}
        assert c.get("/api/state", headers=AUTH).json()["native_dialogs"] is False
        mgr.pick_folder = lambda: {"path": "/tmp/x", "error": None}
        r = c.post("/api/native/pick-folder", headers=AUTH).json()
        assert r["error"] is None and r["id"]
        assert _wait_result(events, r["id"]) == {
            "type": "pick_folder_result", "id": r["id"], "path": "/tmp/x", "error": None,
        }
        assert c.get("/api/state", headers=AUTH).json()["native_dialogs"] is True


def test_pick_folder_async_and_busy(tmp_path, monkeypatch):
    c, mgr = _client(tmp_path, monkeypatch)
    events = _spy(mgr)
    started, release = threading.Event(), threading.Event()

    def slow():
        started.set()
        release.wait(5)
        return {"path": "/p", "error": None}

    mgr.pick_folder = slow
    with c:
        r = c.post("/api/native/pick-folder", headers=AUTH).json()  # responde na hora, sem esperar o picker
        assert r["id"] and r["error"] is None
        assert started.wait(5)
        assert not events
        assert c.post("/api/native/pick-folder", headers=AUTH).json() == {"id": None, "error": "busy"}
        release.set()
        e = _wait_result(events, r["id"])
        assert e["path"] == "/p" and e["error"] is None
        # busy liberado: nova chamada abre outro seletor com id diferente
        r2 = c.post("/api/native/pick-folder", headers=AUTH).json()
        assert r2["id"] and r2["id"] != r["id"]
        _wait_result(events, r2["id"])


def test_pick_folder_exception_releases_busy(tmp_path, monkeypatch):
    c, mgr = _client(tmp_path, monkeypatch)
    events = _spy(mgr)

    def boom():
        raise RuntimeError("falhou")

    mgr.pick_folder = boom
    with c:
        r = c.post("/api/native/pick-folder", headers=AUTH).json()
        e = _wait_result(events, r["id"])
        assert e["path"] is None and e["error"] == "RuntimeError: falhou"
        mgr.pick_folder = lambda: {"path": "/ok", "error": None}
        r2 = c.post("/api/native/pick-folder", headers=AUTH).json()
        assert r2["id"]
        assert _wait_result(events, r2["id"])["path"] == "/ok"


def test_open_url(tmp_path, monkeypatch):
    c, mgr = _client(tmp_path, monkeypatch)
    from geppetto_app import desktop

    with c:
        assert c.post("/api/native/open-url", headers=AUTH, json={"url": "https://a.com"}).json() == {"ok": False}
        calls = []
        mgr.open_url = lambda u: calls.append(u) or desktop.open_external_url.__module__ is not None
        assert c.post("/api/native/open-url", headers=AUTH, json={"url": "https://a.com"}).json() == {"ok": True}
        assert calls == ["https://a.com"]
        mgr.open_url = desktop.open_external_url
        assert c.post("/api/native/open-url", headers=AUTH, json={"url": "javascript:alert(1)"}).json() == {"ok": False}
        assert c.post("/api/native/open-url", headers=AUTH, json={"url": 5}).json() == {"ok": False}


def test_ui_does_not_use_pywebview_bridge():
    for f in ("ui/src/store.ts", "ui/src/format.ts"):
        src = (ROOT / f).read_text(encoding="utf-8")
        assert "pywebview.api" not in src and "pywebview?.api" not in src and "window.pywebview" not in src, f
