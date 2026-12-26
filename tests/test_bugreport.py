"""Relatório para os devs: redação, multipart do contrato, fila/reenvio, permissões e rotas locais."""

import ast
import json
import os
import re
import stat
import sys
import time
import uuid
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from geppetto_app import bugreport  # noqa: E402
from geppetto_app.bugreport import BugReportService, ReportQueue, redact  # noqa: E402
from geppetto_app.manager import Manager  # noqa: E402
from geppetto_app.server import create_app  # noqa: E402
from geppetto_app.settings import SettingsStore, claude_agy_fixture  # noqa: E402

pytestmark = pytest.mark.usefixtures("remote_api_enabled")  # modo ligado (o padrão do app é desligado)

UI = "ui-secret"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
TOKEN = "GEP1.payload.sig"


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    for key in [k for k in os.environ if k.startswith("GEPPETTO_")]:
        monkeypatch.delenv(key)
    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("GEPPETTO_API_URL", "http://127.0.0.1:9")


@pytest.fixture(autouse=True)
def _cli_installed(monkeypatch):
    """O CI (Linux) não tem o CLI `claude`: sem isso `build_launch` falha com FileNotFoundError, o orquestrador
    vira `failed` e nenhum FakeTerminal é criado. O teste não depende de o CLI existir na máquina."""
    from geppetto_app import launch
    monkeypatch.setattr(launch, "resolve_command", lambda c: f"/fake/bin/{c}")


class FakeLic:
    def __init__(self, valid=True):
        self.valid = valid

    def status(self):
        return {"valid": self.valid}

    def _load(self):
        return {"token": TOKEN, "remote_envelope": {"sig": "SECRET"}}


class FakeTerminal:
    instances: list = []

    def __init__(self, argv, cwd, env, rows, cols, on_output, on_exit):
        self.env, self.on_exit = env, on_exit
        FakeTerminal.instances.append(self)

    def write(self, data):
        pass

    def resize(self, rows, cols):
        pass

    def kill(self):
        self.on_exit(1)


async def make_manager(tmp_path, capture=None) -> Manager:
    FakeTerminal.instances.clear()
    store = SettingsStore(tmp_path / "app.json")
    store.save(claude_agy_fixture().to_dict())
    mgr = Manager(store, base_url="http://127.0.0.1:1", token="global-t", terminal_factory=FakeTerminal,
                  state_path=tmp_path / "ws.json")
    await mgr.start(restore=False)
    mgr.capture_window = capture
    return mgr


def mock_factory(handler, calls=None):
    def handle(request):
        if calls is not None:
            calls.append(request)
        return handler(request)

    return lambda: httpx.AsyncClient(transport=httpx.MockTransport(handle), follow_redirects=False)


def parse_multipart(request: httpx.Request) -> dict[str, tuple[dict, bytes]]:
    ctype = request.headers["content-type"]
    boundary = ctype.split("boundary=")[1].encode()
    parts = {}
    for chunk in request.content.split(b"--" + boundary)[1:-1]:
        head, _, body = chunk.lstrip(b"\r\n").partition(b"\r\n\r\n")
        headers = {}
        for line in head.decode().split("\r\n"):
            k, _, v = line.partition(":")
            headers[k.strip().lower()] = v.strip()
        name = re.search(r'name="([^"]+)"', headers["content-disposition"]).group(1)
        parts[name] = (headers, body[:-2] if body.endswith(b"\r\n") else body)
    return parts


# ------------------------------------------------------------------------------------ redact
def test_redact_tokens_nonce_mid_home_email():
    home = "/Users/fulano"
    text = (
        "tok GEP1.abc_DEF-1.sig-2 resp GEPR1.eyJh.xyz Authorization: Bearer abc.def-123\n"
        "GEPPETTO_TOKEN=s3cret X-Geppetto-Token: other\n"
        "GET /v1/updates/latest?channel=stable&nonce=AbC123&mid=GEP-ABCD-2345-EFGH-7777 HTTP/1.1\n"
        "file /Users/fulano/proj/x.py e C:\\Users\\Fulano\\app.log e /home/maria/y\n"
        "mail fulano@example.com"
    )
    out = redact(text, home=home)
    for secret in ("abc_DEF", "eyJh", "abc.def-123", "s3cret", "other", "AbC123", "GEP-ABCD", "fulano", "Fulano",
                   "maria", "example.com"):
        assert secret not in out, secret
    assert "~/proj/x.py" in out and "nonce=[redacted]" in out and "mid=[redacted]" in out
    assert redact("") == "" and redact("nada sensível aqui") == "nada sensível aqui"


def test_redact_uses_real_home(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "joao"))
    assert redact(f"em {tmp_path / 'joao'}/x") == "em ~/x"


def test_tail_log_limit_and_redaction(tmp_path):
    log = tmp_path / "app.log"
    log.write_text("\n".join(f"linha {i} user@mail.com GEP1.aa.bb" for i in range(20000)), encoding="utf-8")
    out = bugreport.tail_log(log)
    assert len(out.encode()) <= bugreport.LOG_MAX_BYTES
    assert "user@mail.com" not in out and "GEP1.aa" not in out and out.startswith("linha ")
    assert bugreport.tail_log(tmp_path / "ausente.log") == ""


# --------------------------------------------------------------------------------- multipart
async def test_multipart_has_exact_contract(tmp_path):
    mgr = await make_manager(tmp_path)
    await mgr.create_workspace("w", str(tmp_path), None)
    meta = bugreport.build_meta(mgr, report_id=str(uuid.uuid4()), kind="error", description="d" * 5000,
                                error={"message": "boom", "source": "notice", "code": "c"})
    assert set(meta) == {"report_id", "kind", "app_version", "platform", "os_version", "lang", "created_at",
                         "description", "error", "context", "attachments"}
    assert len(meta["description"]) == bugreport.DESCRIPTION_MAX and isinstance(meta["created_at"], int)
    assert set(meta["context"]) == {"sessions", "agents", "clis", "models", "update_channel"}
    assert meta["context"]["sessions"]["open"] == 1
    calls = []
    factory = mock_factory(lambda r: httpx.Response(201, json={"id": "srv-1"}), calls)
    files = bugreport.build_files(meta, PNG, "log text")
    rid = await bugreport.post_report(files, TOKEN, client_factory=factory)
    assert rid == "srv-1"
    req = calls[0]
    assert req.method == "POST" and str(req.url) == "http://127.0.0.1:9/v1/reports"
    assert req.headers["authorization"] == f"Bearer {TOKEN}"
    parts = parse_multipart(req)
    assert set(parts) == {"meta", "screenshot", "log"}
    assert json.loads(parts["meta"][1])["attachments"] == []
    assert parts["meta"][0]["content-type"] == "application/json"
    assert json.loads(parts["meta"][1]) == {**meta, "attachments": []}
    assert parts["screenshot"][0]["content-type"] == "image/png" and parts["screenshot"][1] == PNG
    assert parts["log"][0]["content-type"] == "text/plain"
    await mgr.shutdown()


def test_size_limits_and_optional_parts():
    meta = {"report_id": "x"}
    big = b"\x89PNG" + b"0" * (bugreport.SCREENSHOT_MAX_BYTES + 1)
    files = bugreport.build_files(meta, big, "é" * (bugreport.LOG_MAX_BYTES))
    assert "screenshot" not in dict(files)
    assert len(dict(files)["log"][1]) <= bugreport.LOG_MAX_BYTES
    assert {k for k, _ in bugreport.build_files(meta, None, None)} == {"meta"}
    err = bugreport.clean_error({"message": "m" * 5000, "source": "weird", "code": "x" * 200})
    assert len(err["message"]) == bugreport.MESSAGE_MAX and err["source"] == "ui" and len(err["code"]) == 64
    assert bugreport.clean_error(None) is None


# ------------------------------------------------------------------------- fila e reenvio
async def service(tmp_path, handler, valid=True, capture=lambda w: PNG):
    mgr = await make_manager(tmp_path, capture)
    calls: list = []
    svc = BugReportService(mgr, FakeLic(valid), ReportQueue(tmp_path / "reports"), mock_factory(handler, calls))
    return mgr, svc, calls


async def test_201_sends_and_leaves_nothing_pending(tmp_path):
    mgr, svc, calls = await service(tmp_path, lambda r: httpx.Response(201, json={"id": "abc"}))
    draft = await svc.capture("manual", None)
    assert draft["has_screenshot"] is True
    res = await svc.send(draft["id"], "oi", True, True)
    assert res == {"status": "sent", "id": "abc"} and svc.queue.ids() == [] and not svc.has(draft["id"])
    await mgr.shutdown()


@pytest.mark.parametrize("handler", [
    lambda r: httpx.Response(401),
    lambda r: httpx.Response(404, json={"detail": "nf"}),
    lambda r: httpx.Response(503),
    lambda r: httpx.Response(200, json={}),
    lambda r: httpx.Response(429),
    lambda r: (_ for _ in ()).throw(httpx.ConnectError("sem rede")),
])
async def test_failures_are_queued_then_deleted_on_201(tmp_path, handler):
    mgr, svc, calls = await service(tmp_path, handler)
    draft = await svc.capture("error", {"message": "x", "source": "notice"})
    res = await svc.send(draft["id"], "", True, True)
    assert res == {"status": "queued"} and len(svc.queue.ids()) == 1
    rid = svc.queue.ids()[0]
    meta, shot, _log, attempts = svc.queue.load(rid)
    assert meta["report_id"] == rid and shot == PNG and attempts == 1
    svc.client_factory = mock_factory(lambda r: httpx.Response(201, json={"id": "z"}))
    assert await svc.resend_pending() == 1 and svc.queue.ids() == []
    await mgr.shutdown()


@pytest.mark.parametrize("code", [413, 422])
async def test_rejected_statuses_are_discarded_not_queued(tmp_path, code):
    mgr, svc, calls = await service(tmp_path, lambda r: httpx.Response(code))
    draft = await svc.capture("error", {"message": "x", "source": "notice"})
    res = await svc.send(draft["id"], "", True, True)
    assert res == {"status": "rejected"} and svc.queue.ids() == [] and len(calls) == 1
    await mgr.shutdown()


@pytest.mark.parametrize("code", [413, 422])
async def test_pending_report_rejected_on_resend_is_deleted(tmp_path, code):
    mgr, svc, calls = await service(tmp_path, lambda r: httpx.Response(503))
    draft = await svc.capture("manual", None)
    assert (await svc.send(draft["id"], "", False, False))["status"] == "queued"
    rid = svc.queue.ids()[0]
    svc.client_factory = mock_factory(lambda r: httpx.Response(code))
    assert await svc.resend_pending() == 0
    assert svc.queue.ids() == [] and not svc.queue.dir_of(rid).exists()
    await mgr.shutdown()


async def test_no_license_queues_without_network(tmp_path):
    mgr, svc, calls = await service(tmp_path, lambda r: httpx.Response(201, json={"id": "a"}), valid=False)
    draft = await svc.capture("manual", None)
    assert (await svc.send(draft["id"], "", False, False))["status"] == "queued" and calls == []
    assert await svc.resend_pending() == 0 and len(svc.queue.ids()) == 1
    await mgr.shutdown()


async def test_resend_attempt_limit_and_pending_cap(tmp_path):
    mgr, svc, calls = await service(tmp_path, lambda r: httpx.Response(500))
    draft = await svc.capture("manual", None)
    await svc.send(draft["id"], "", False, False)
    for _ in range(bugreport.MAX_ATTEMPTS + 2):
        await svc.resend_pending()
    assert svc.queue.ids() == []  # descartado após MAX_ATTEMPTS
    assert len(calls) == 1 + bugreport.MAX_ATTEMPTS - 1
    for i in range(bugreport.MAX_PENDING + 3):
        meta = bugreport.build_meta(mgr, report_id=str(uuid.uuid4()), kind="manual", description="",
                                    error=None, created_at=1000 + i)
        svc.queue.save(meta, None, None)
    ids = svc.queue.ids()
    assert len(ids) == bugreport.MAX_PENDING
    oldest = json.loads((svc.queue.dir_of(ids[0]) / "meta.json").read_text())["created_at"]
    assert oldest == 1003  # os 3 mais antigos saíram
    await mgr.shutdown()


@pytest.mark.skipif(sys.platform == "win32", reason="permissões POSIX")
async def test_queue_files_are_private(tmp_path):
    mgr, svc, _ = await service(tmp_path, lambda r: httpx.Response(404))
    draft = await svc.capture("manual", None)
    await svc.send(draft["id"], "x", True, True)
    folder = svc.queue.dir_of(svc.queue.ids()[0])
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert stat.S_IMODE(svc.queue.root.stat().st_mode) == 0o700
    names = {p.name for p in folder.iterdir()}
    assert {"meta.json", "screenshot.png", "state.json"} <= names
    for p in folder.iterdir():
        assert stat.S_IMODE(p.stat().st_mode) == 0o600, p.name
    await mgr.shutdown()


async def test_capture_unavailable_or_failing_means_no_image(tmp_path):
    mgr, svc, calls = await service(tmp_path, lambda r: httpx.Response(201, json={"id": "i"}), capture=None)
    draft = await svc.capture("manual", None)
    assert draft["has_screenshot"] is False and svc.screenshot(draft["id"]) is None
    await svc.send(draft["id"], "", False, True)
    assert set(parse_multipart(calls[0])) == {"meta"}

    def boom(width):
        raise RuntimeError("sem webview")

    mgr.capture_window = boom
    assert (await svc.capture("manual", None))["has_screenshot"] is False
    mgr.capture_window = lambda w: b"nao-e-png"
    assert (await svc.capture("manual", None))["has_screenshot"] is False
    await mgr.shutdown()


async def test_oversize_capture_retries_smaller(tmp_path):
    sizes = []

    def cap(width):
        sizes.append(width)
        return PNG + b"0" * (bugreport.SCREENSHOT_MAX_BYTES if width == bugreport.CAPTURE_WIDTH else 0)

    mgr, svc, _ = await service(tmp_path, lambda r: httpx.Response(201), capture=cap)
    assert (await svc.capture("manual", None))["has_screenshot"] is True
    assert sizes == [bugreport.CAPTURE_WIDTH, bugreport.CAPTURE_WIDTH // 2]
    await mgr.shutdown()


async def test_drafts_are_bounded(tmp_path):
    mgr, svc, _ = await service(tmp_path, lambda r: httpx.Response(201))
    ids = [(await svc.capture("manual", None))["id"] for _ in range(bugreport.MAX_DRAFTS + 3)]
    assert len(svc._drafts) <= bugreport.MAX_DRAFTS and not svc.has(ids[0]) and svc.has(ids[-1])
    for d in svc._drafts.values():
        d.created_at = time.time() - bugreport.DRAFT_TTL - 1
    await svc.capture("manual", None)
    assert len(svc._drafts) == 1
    await mgr.shutdown()


# ------------------------------------------------------------------------------------ rotas
def client(mgr):
    app = create_app(mgr, restore=False, ui_token=UI)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1")


def bearer(t):
    return {"Authorization": f"Bearer {t}"}


async def test_orchestrator_terminal_exists_even_without_cli_on_path(tmp_path, monkeypatch):
    """Regressão (CI Linux sem `claude`): o token do orquestrador tem de estar nos FakeTerminal."""
    from geppetto_app import launch
    monkeypatch.setattr(launch, "resolve_command", lambda c: None)  # o autouse mascararia a ausência
    mgr = await make_manager(tmp_path, lambda w: PNG)
    ws = await mgr.create_workspace("w", str(tmp_path), None)
    assert mgr.agents[ws.orchestrator_id].status == "failed"  # produção: erro visível, não crash
    assert not FakeTerminal.instances


async def test_routes_require_ui_token_and_refuse_agent_token(tmp_path):
    mgr = await make_manager(tmp_path, lambda w: PNG)
    ws = await mgr.create_workspace("w", str(tmp_path), None)
    agent_token = next(t.env["GEPPETTO_TOKEN"] for t in FakeTerminal.instances
                       if t.env.get("GEPPETTO_AGENT_ID") == ws.orchestrator_id)
    rid = str(uuid.uuid4())
    calls = [("post", "/api/bugreport/capture", {"kind": "manual"}),
             ("get", f"/api/bugreport/{rid}/screenshot", None),
             ("post", f"/api/bugreport/{rid}/send", {}),
             ("delete", f"/api/bugreport/{rid}", None)]
    async with client(mgr) as http:
        for bad in (None, "", "nope", "global-t", agent_token):
            for method, path, body in calls:
                headers = bearer(bad) if bad is not None else {}
                res = await http.request(method, path, json=body, headers=headers)
                assert res.status_code == 401, (method, path, bad)
        res = await http.post("/api/bugreport/capture", json={"kind": "manual"}, headers=bearer(UI))
        assert res.status_code == 200 and res.json()["has_screenshot"] is True
        draft = res.json()["id"]
        shot = await http.get(f"/api/bugreport/{draft}/screenshot", headers=bearer(UI))
        assert shot.status_code == 200 and shot.headers["content-type"] == "image/png" and shot.content == PNG
        assert (await http.get(f"/api/bugreport/{draft}/screenshot?token={UI}")).status_code == 401
        res = await http.delete(f"/api/bugreport/{draft}", headers=bearer(UI))
        assert res.status_code == 200
        assert (await http.get(f"/api/bugreport/{draft}/screenshot", headers=bearer(UI))).status_code == 404
        assert (await http.post(f"/api/bugreport/{draft}/send", json={}, headers=bearer(UI))).status_code == 404
    await mgr.shutdown()


async def test_send_route_queues_without_license(tmp_path):
    mgr = await make_manager(tmp_path)  # sem capture_window: relatório sem imagem
    async with client(mgr) as http:
        draft = (await http.post("/api/bugreport/capture", json={"kind": "error", "error": {
            "message": "falhou", "source": "agent"}}, headers=bearer(UI))).json()
        assert draft["has_screenshot"] is False
        res = await http.post(f"/api/bugreport/{draft['id']}/send", headers=bearer(UI),
                              json={"description": "oi", "include_log": False, "include_screenshot": False})
        assert res.status_code == 200 and res.json()["status"] == "queued"
    assert len(ReportQueue().ids()) == 1
    await mgr.shutdown()


def test_bugreport_never_spawns_subprocesses():
    tree = ast.parse((ROOT / "geppetto_app" / "bugreport.py").read_text(encoding="utf-8"))
    imported = {n.names[0].name for n in ast.walk(tree) if isinstance(n, ast.Import)}
    assert "subprocess" not in imported and "os" not in imported
    src = (ROOT / "geppetto_app" / "bugreport.py").read_text(encoding="utf-8")
    assert "os.system" not in src and "create_subprocess" not in src


# ------------------------------------------------------------------------------------ anexos
def _png_chunk(kind: bytes, data: bytes) -> bytes:
    import struct
    import zlib

    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def make_png(extra: bool = True) -> bytes:
    ihdr = _png_chunk(b"IHDR", b"\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00")
    meta = _png_chunk(b"tEXt", b"Author\x00fulano") + _png_chunk(b"eXIf", b"MM\x00*") + _png_chunk(b"tIME", b"1234567") \
        if extra else b""
    idat = _png_chunk(b"IDAT", b"\x78\x9c\x63\x60\x00\x00\x00\x04\x00\x01")
    return b"\x89PNG\r\n\x1a\n" + ihdr + meta + idat + _png_chunk(b"IEND", b"")


def make_jpeg(extra: bool = True) -> bytes:
    import struct

    def seg(marker, payload):
        return b"\xff" + bytes([marker]) + struct.pack(">H", len(payload) + 2) + payload

    app0 = seg(0xE0, b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00")
    junk = seg(0xE1, b"Exif\x00\x00MM") + seg(0xED, b"Photoshop") + seg(0xFE, b"comment") if extra else b""
    dqt = seg(0xDB, b"\x00" + b"\x01" * 64)
    sos = seg(0xDA, b"\x01\x01\x00\x00\x3f\x00") + b"\x12\x34\xff\x00\x56"
    return b"\xff\xd8" + app0 + junk + dqt + sos + b"\xff\xd9"


def png_chunks(data: bytes) -> list[bytes]:
    import struct
    import zlib

    out, pos = [], 8
    while pos < len(data):
        (n,) = struct.unpack(">I", data[pos:pos + 4])
        kind = data[pos + 4:pos + 8]
        assert zlib.crc32(data[pos + 4:pos + 8 + n]) == struct.unpack(">I", data[pos + 8 + n:pos + 12 + n])[0]
        out.append(kind)
        pos += 12 + n
    return out


def test_jpeg_metadata_stripped():
    src = make_jpeg()
    _, out = bugreport.sanitize_image("image/jpeg", src)
    assert out.startswith(b"\xff\xd8\xff") and out.endswith(b"\xff\xd9")
    for needle in (b"Exif", b"Photoshop", b"comment"):
        assert needle not in out
    assert b"JFIF" in out and b"\x12\x34\xff\x00\x56" in out
    assert bugreport.sanitize_image("image/jpeg", make_jpeg(False))[1] == make_jpeg(False)


def test_png_metadata_stripped_and_crcs_valid():
    _, out = bugreport.sanitize_image("image/png", make_png())
    assert png_chunks(out) == [b"IHDR", b"IDAT", b"IEND"]
    assert out == make_png(False)


def test_magic_mismatch_and_bad_inputs_refused():
    for ctype, data, status in (("image/png", make_jpeg(), 422), ("image/jpeg", make_png(), 422),
                                ("image/gif", b"GIF89a", 415), ("image/png", b"", 422),
                                ("image/png", make_png()[:-5], 422), ("image/jpeg", b"\xff\xd8\xff\xe1\x00", 422),
                                ("image/png", b"\x89PNG\r\n\x1a\n" + b"x" * 30, 422)):
        with pytest.raises(bugreport.AttachmentError) as exc:
            bugreport.sanitize_image(ctype, data)
        assert exc.value.status == status, (ctype, data[:8])
    with pytest.raises(bugreport.AttachmentError) as exc:
        bugreport.sanitize_image("image/png", make_png() + b"0" * bugreport.ATTACHMENT_MAX_BYTES)
    assert exc.value.status == 413


async def test_attachment_routes_limits_and_auth(tmp_path):
    mgr = await make_manager(tmp_path, lambda w: PNG)
    ws = await mgr.create_workspace("w", str(tmp_path), None)
    agent_token = next(t.env["GEPPETTO_TOKEN"] for t in FakeTerminal.instances
                       if t.env.get("GEPPETTO_AGENT_ID") == ws.orchestrator_id)
    rid = str(uuid.uuid4())
    async with client(mgr) as http:
        for bad in (None, "nope", "global-t", agent_token):
            h = bearer(bad) if bad else {}
            h["Content-Type"] = "image/png"
            assert (await http.post(f"/api/bugreport/{rid}/attachments", content=make_png(), headers=h)).status_code == 401
            assert (await http.delete(f"/api/bugreport/{rid}/attachments/x", headers=h)).status_code == 401
        draft = (await http.post("/api/bugreport/capture", json={"kind": "manual"}, headers=bearer(UI))).json()["id"]
        url = f"/api/bugreport/{draft}/attachments"
        png = {**bearer(UI), "Content-Type": "image/png"}
        res = await http.post(url, content=make_png(), headers=png)
        assert res.status_code == 200
        body = res.json()
        assert set(body) == {"attachment_id", "content_type", "bytes"} and body["bytes"] == len(make_png(False))
        assert (await http.post(url, content=make_jpeg(), headers=png)).status_code == 422
        assert (await http.post(url, content=b"GIF89a", headers={**bearer(UI), "Content-Type": "image/gif"})).status_code == 415
        huge = make_png() + b"0" * bugreport.ATTACHMENT_MAX_BYTES
        assert (await http.post(url, content=huge, headers=png)).status_code == 413
        jpg = {**bearer(UI), "Content-Type": "image/jpeg"}
        assert (await http.post(url, content=make_jpeg(), headers=jpg)).status_code == 200
        assert (await http.post(url, content=make_png(), headers=png)).status_code == 200
        assert (await http.post(url, content=make_png(), headers=png)).status_code == 409  # 4º
        assert (await http.delete(f"{url}/{body['attachment_id']}", headers=bearer(UI))).status_code == 200
        assert (await http.delete(f"{url}/{body['attachment_id']}", headers=bearer(UI))).status_code == 404
        assert (await http.post(url, content=make_png(), headers=png)).status_code == 200
        missing = f"/api/bugreport/{uuid.uuid4()}/attachments"
        assert (await http.post(missing, content=make_png(), headers=png)).status_code == 404
    await mgr.shutdown()


async def test_multipart_carries_attachments_and_queue_persists_them(tmp_path):
    mgr, svc, calls = await service(tmp_path, lambda r: httpx.Response(503))
    draft = await svc.capture("manual", None)
    svc.add_attachment(draft["id"], "image/png", make_png())
    svc.add_attachment(draft["id"], "image/jpeg", make_jpeg())
    assert (await svc.send(draft["id"], "oi", False, True))["status"] == "queued"
    req = calls[0]
    ctype = req.headers["content-type"]
    assert req.content.count(b'name="attachments"') == 2
    assert b'filename="attachment-1.png"' in req.content and b'filename="attachment-2.jpg"' in req.content
    folder = svc.queue.dir_of(svc.queue.ids()[0])
    names = {p.name for p in folder.iterdir()}
    assert {"attachment-1.png", "attachment-2.jpg"} <= names
    if sys.platform != "win32":
        for p in folder.iterdir():
            assert stat.S_IMODE(p.stat().st_mode) == 0o600, p.name
    meta = json.loads((folder / "meta.json").read_text())
    assert meta["attachments"] == [
        {"filename": "attachment-1.png", "content_type": "image/png", "bytes": len(make_png(False))},
        {"filename": "attachment-2.jpg", "content_type": "image/jpeg", "bytes": len(make_jpeg(False))},
    ]
    sent: list = []
    svc.client_factory = mock_factory(lambda r: httpx.Response(201, json={"id": "z"}), sent)
    assert await svc.resend_pending() == 1
    assert sent[0].content.count(b'name="attachments"') == 2 and ctype.startswith("multipart/form-data")
    assert sent[0].content.count(b"Content-Type: image/png") >= 2  # screenshot + anexo
    assert svc.queue.ids() == [] and not folder.exists()
    await mgr.shutdown()


async def test_meta_attachments_consistent_with_parts(tmp_path):
    mgr, svc, calls = await service(tmp_path, lambda r: httpx.Response(201, json={"id": "q"}))
    draft = await svc.capture("manual", None)
    svc.add_attachment(draft["id"], "image/png", make_png())
    await svc.send(draft["id"], "", False, False)
    parts = parse_multipart(calls[0])
    meta = json.loads(parts["meta"][1])
    assert meta["attachments"] == [{"filename": "attachment-1.png", "content_type": "image/png",
                                    "bytes": len(make_png(False))}]
    assert "attachments" in parts and parts["attachments"][1] == make_png(False)
    await mgr.shutdown()
