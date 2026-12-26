# ruff: noqa: F811
"""
Revalidação online obrigatória da licença (achado C9): o estado remoto só vale pelo envelope GEPR1 guardado
e reverificado; sem contato online válido há mais de `MAX_OFFLINE_SECONDS` a licença trava (LicenseGate).

Chaves de teste e API falsa (MockTransport); nada de rede real.
"""

import asyncio
import json
import time

import httpx
import pytest
from test_licensing import (  # noqa: F401  (fixtures e helpers compartilhados)
    KEYS,
    LID,
    LID2,
    MID,
    NOW,
    OTHER_PRIVATE,
    PRIVATE,
    RKEYS,
    _client,
    _gate,
    _status_handler,
    _ui,
    _valid_token,
    activate,
    claims,
    fake_claude_on_path,
    http,
    make_envelope,
    make_token,
    mgr,
    online,
    seed_envelope,
)

from geppetto_app import licensing
from geppetto_app.licensing import LicenseManager

pytestmark = pytest.mark.usefixtures("remote_api_enabled")  # modo ligado (o padrão do app é desligado)

DAY = 86400
LIMIT = licensing.MAX_OFFLINE_SECONDS
LONG = claims(nbf=NOW - 10 * DAY, exp=NOW + 30 * DAY)  # token longo: o prazo offline é que decide


def _long_token():
    return make_token(LONG)


def _saved(m):
    return json.loads(m.path.read_text())


def _edit(m, fn):
    data = _saved(m)
    fn(data)
    m.path.write_text(json.dumps(data))


# ------------------------------------------------------------------ constante
def test_max_offline_is_fixed_seven_days(monkeypatch):
    assert licensing.MAX_OFFLINE_SECONDS == 7 * DAY
    monkeypatch.setenv("GEPPETTO_DEV", "1")
    monkeypatch.setenv("MAX_OFFLINE_SECONDS", "1")
    monkeypatch.setenv("GEPPETTO_MAX_OFFLINE_SECONDS", "999999")
    assert licensing.MAX_OFFLINE_SECONDS == 7 * DAY  # nenhum override por env


# ------------------------------------------------------------------ unitários: prazo
def test_envelope_within_deadline_is_active(mgr):
    st = activate(mgr, _long_token())
    assert st["valid"] and st["status"] == "active" and st["error"] is None
    assert st["last_online_at"] == NOW and st["revalidate_by"] == NOW + LIMIT
    assert st["offline_days_left"] == 7 and st["remote_status"] == "active"
    mid = mgr.status(now=NOW + 5 * DAY + 100)
    assert mid["valid"] and mid["offline_days_left"] == 2
    assert mgr.status(now=NOW + LIMIT)["valid"]  # exatamente no limite ainda vale


def test_one_second_past_deadline_requires_revalidation(mgr):
    activate(mgr, _long_token())
    st = mgr.status(now=NOW + LIMIT + 1)
    assert not st["valid"] and st["status"] == "revalidation_required"
    assert st["error"]["code"] == "revalidation_required"
    assert st["offline_days_left"] == 0 and st["revalidate_by"] == NOW + LIMIT
    # claims do token continuam visíveis para a UI
    assert st["plan"] == "pro" and st["lid"] == LID


def test_legacy_file_without_envelope_requires_online(mgr):
    mgr.install(make_token(LONG), now=NOW)
    # arquivo "antigo": estado remoto só nos campos não assinados
    _edit(mgr, lambda d: d.update(remote={"lid": LID, "status": "active", "exp": None, "iat": NOW},
                                  checked_at=NOW))
    st = mgr.status(now=NOW)
    assert not st["valid"] and st["status"] == "revalidation_required"
    assert st["revalidate_by"] is None and st["offline_days_left"] is None
    assert mgr.due(now=NOW)  # força o refresh mesmo com checked_at recente


# ------------------------------------------------------------------ unitários: adulteração
def test_flipping_unsigned_remote_status_cannot_unrevoke(mgr):
    activate(mgr, _long_token())
    seed_envelope(mgr.path, status="revoked")
    assert mgr.status(now=NOW)["status"] == "revoked"
    _edit(mgr, lambda d: d.update(remote={"lid": LID, "status": "active", "exp": None, "iat": NOW}))
    st = mgr.status(now=NOW)
    assert st["status"] == "revoked" and not st["valid"]


def test_unsigned_remote_cache_has_no_authority(mgr):
    mgr.install(make_token(LONG), now=NOW)
    _edit(mgr, lambda d: d.update(remote={"lid": LID, "status": "revoked", "exp": None, "iat": NOW}))
    st = mgr.status(now=NOW)  # sem envelope: não é "revoked" (não confiamos), é exigência de contato online
    assert st["status"] == "revalidation_required" and st["remote_status"] is None


def test_removing_max_seen_time_does_not_extend_deadline(mgr):
    activate(mgr, _long_token())
    _edit(mgr, lambda d: d.pop("max_seen_time", None))
    assert mgr.status(now=NOW + LIMIT + 1)["status"] == "revalidation_required"


def test_tampered_iat_is_refused(mgr):
    activate(mgr, _long_token())

    def bump(d):  # mexer no payload invalida a assinatura
        env = d["remote_envelope"]
        raw = licensing.b64url_decode(env["payload"])
        new = raw.replace(str(NOW).encode(), str(NOW + 6 * DAY).encode())
        assert new != raw
        env["payload"] = licensing.b64url_encode(new)

    _edit(mgr, bump)
    st = mgr.status(now=NOW + LIMIT + 1)
    assert not st["valid"] and st["status"] == "revalidation_required"
    assert st["last_online_at"] is None


def test_envelope_for_another_lid_is_refused(mgr):
    activate(mgr, _long_token())
    seed_envelope(mgr.path, lid=LID2)  # assinado de verdade, mas de outra licença
    assert mgr.status(now=NOW)["status"] == "revalidation_required"


def test_envelope_bound_to_another_machine_is_refused(mgr):
    activate(mgr, _long_token())
    seed_envelope(mgr.path, mid="GEP-ZZZZ-ZZZZ-ZZZZ-ZZZZ")
    assert mgr.status(now=NOW)["status"] == "revalidation_required"
    seed_envelope(mgr.path, mid=MID.lower())  # mesmo id (caixa diferente) vale
    assert mgr.status(now=NOW)["status"] == "active"


def test_envelope_signed_with_license_key_is_refused(mgr):
    activate(mgr, _long_token())
    payload = {"type": "license_status", "iat": NOW, "nonce": "x", "lid": LID, "status": "active", "exp": None}
    _edit(mgr, lambda d: d.update(remote_envelope=make_envelope(payload, key=PRIVATE, kid="r1")))
    assert mgr.status(now=NOW)["status"] == "revalidation_required"
    # chaveiros separados: kid de licença não existe no chaveiro de respostas
    _edit(mgr, lambda d: d.update(remote_envelope=make_envelope(payload, key=PRIVATE, kid="k1")))
    assert mgr.status(now=NOW)["status"] == "revalidation_required"
    _edit(mgr, lambda d: d.update(remote_envelope=make_envelope(payload, key=OTHER_PRIVATE)))
    assert mgr.status(now=NOW)["status"] == "revalidation_required"


def test_envelope_of_wrong_type_or_garbage_is_refused(mgr):
    activate(mgr, _long_token())
    wrong = {"type": "update", "iat": NOW, "nonce": "x", "lid": LID, "status": "active"}
    for bad in (make_envelope(wrong), "lixo", {"payload": 1}, [], None,
                make_envelope({"type": "license_status", "iat": NOW, "lid": LID, "status": "weird"})):
        _edit(mgr, lambda d, bad=bad: d.update(remote_envelope=bad))
        assert mgr.status(now=NOW)["status"] == "revalidation_required", bad


def test_envelope_swap_between_machines_same_lid_with_mid_is_refused(mgr):
    # a API pode ecoar `mid`: um envelope emitido para outra máquina nunca vale aqui
    activate(mgr, _long_token())
    seed_envelope(mgr.path, mid="GEP-OTHR-OTHR-OTHR-OTHR")
    assert not mgr.status(now=NOW)["valid"]


# ------------------------------------------------------------------ unitários: relógio
def test_clock_rollback_behind_last_online_is_blocked(mgr):
    activate(mgr, _long_token(), now=NOW)
    _edit(mgr, lambda d: d.pop("max_seen_time", None))  # sem max_seen: o iat assinado ainda pega o recuo
    st = mgr.status(now=NOW - 2 * DAY)
    assert not st["valid"] and st["error"]["code"] == "clock_rollback"
    # dentro da tolerância não bloqueia
    _edit(mgr, lambda d: d.pop("max_seen_time", None))
    assert mgr.status(now=NOW - licensing.CLOCK_ROLLBACK_TOLERANCE + 1)["valid"]


def test_clock_rollback_behind_max_seen_is_blocked(mgr):
    activate(mgr, _long_token(), now=NOW)
    assert mgr.status(now=NOW + 3 * DAY)["valid"]  # grava max_seen_time
    st = mgr.status(now=NOW + 1 * DAY)
    assert not st["valid"] and st["error"]["code"] == "clock_rollback"


def test_envelope_from_the_future_blocks(mgr):
    activate(mgr, _long_token(), now=NOW + 3 * DAY)  # iat 3 dias à frente do relógio atual
    assert mgr.status(now=NOW)["error"]["code"] == "clock_rollback"


# ------------------------------------------------------------------ unitários: gravação do envelope
async def test_refresh_stores_raw_envelope_and_unlocks(mgr):
    mgr.install(_long_token(), now=NOW)
    assert mgr.status(now=NOW)["status"] == "revalidation_required"
    async with _client(_status_handler({"type": "license_status", "lid": LID, "status": "active",
                                        "exp": None})) as client:
        assert await mgr.refresh(client=client, now=NOW)
    env = _saved(mgr)["remote_envelope"]
    assert set(env) == {"payload", "kid", "sig"}
    st = mgr.status(now=NOW)
    assert st["valid"] and st["last_online_at"] == NOW


async def test_failed_refresh_keeps_previous_envelope_and_countdown(mgr):
    activate(mgr, _long_token())
    before = _saved(mgr)["remote_envelope"]

    def boom(request):
        raise httpx.ConnectError("offline", request=request)

    async with _client(boom) as client:
        assert not await mgr.refresh(client=client, force=True, now=NOW + DAY)
    assert _saved(mgr)["remote_envelope"] == before
    assert mgr.status(now=NOW + DAY)["offline_days_left"] == 6


async def test_old_envelope_replay_cannot_replace_newer_one(mgr):
    activate(mgr, _long_token())
    payload = {"type": "license_status", "lid": LID, "status": "active", "exp": None}
    async with _client(_status_handler({**payload, "iat": NOW - 100})) as client:
        assert not await mgr.refresh(client=client, force=True, now=NOW)
    assert mgr.status(now=NOW)["last_online_at"] == NOW


def test_reinstall_same_lid_keeps_verified_envelope(mgr):
    activate(mgr, _long_token())
    st = mgr.install(make_token(claims(exp=NOW + 40 * DAY)), now=NOW + 10)
    assert st["valid"] and st["last_online_at"] == NOW


def test_install_of_other_lid_drops_envelope(mgr):
    activate(mgr, _long_token())
    st = mgr.install(make_token(claims(lid=LID2, exp=NOW + 40 * DAY)), now=NOW + 10)
    assert st["status"] == "revalidation_required" and _saved(mgr)["remote_envelope"] is None


def test_revoked_envelope_blocks_even_if_fresh(mgr):
    activate(mgr, _long_token())
    seed_envelope(mgr.path, status="revoked")
    st = mgr.status(now=NOW)
    assert st["status"] == "revoked" and st["error"]["code"] == "revoked"
    seed_envelope(mgr.path, status="released")
    assert mgr.status(now=NOW)["error"]["code"] == "released"


# ------------------------------------------------------------------ unitário: loop em execução
async def test_revalidate_forever_fires_when_offline_deadline_passes(mgr, monkeypatch):
    real = int(time.time())
    activate(mgr, make_token(claims(iat=real - 100, nbf=real - 100, exp=real + 30 * DAY)), now=real)
    seed_envelope(mgr.path, iat=real - LIMIT + 1)  # vence em ~1 s

    async def no_refresh(*a, **k):
        return False

    monkeypatch.setattr(mgr, "refresh", no_refresh)
    events = []
    task = asyncio.create_task(mgr.revalidate_forever(events.append, poll=30))
    try:
        for _ in range(400):
            if events:
                break
            await asyncio.sleep(0.01)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert events and events[0]["license"]["status"] == "revalidation_required"


# ------------------------------------------------------------------ log só na transição e recuo offline
def _boom_client():
    def boom(request):
        raise httpx.ConnectError("offline", request=request)

    return _client(boom)


def _msgs(caplog, needle):
    return [r for r in caplog.records if needle in r.getMessage()]


async def test_unreachable_logs_once_and_recovery_logs_once(mgr, caplog):
    activate(mgr, _long_token())
    caplog.set_level("INFO", logger="geppetto_app.licensing")
    async with _boom_client() as client:
        for i in range(5):
            assert not await mgr.refresh(client=client, force=True, now=NOW + i)
    assert len(_msgs(caplog, "indisponível")) == 1
    assert not _msgs(caplog, "restabelecido")
    ok = _status_handler({"type": "license_status", "lid": LID, "status": "active", "exp": None})
    async with _client(ok) as client:
        await mgr.refresh(client=client, force=True, now=NOW + 10)
    rec = _msgs(caplog, "restabelecido")
    assert len(rec) == 1 and "5 falhas" in rec[0].getMessage()
    assert mgr._consecutive_unreachable == 0


async def test_license_error_logs_once_per_code(mgr, caplog):
    activate(mgr, _long_token())
    caplog.set_level("INFO", logger="geppetto_app.licensing")

    def http_status(code):
        return _client(lambda request: httpx.Response(code, json={}))

    for i in range(3):
        async with http_status(500) as client:
            await mgr.refresh(client=client, force=True, now=NOW + i)
    first = _msgs(caplog, "rejeitada")
    assert len(first) == 1
    async with _client(lambda request: httpx.Response(200, content=b"not-json")) as client:
        await mgr.refresh(client=client, force=True, now=NOW + 9)
    msgs = [r.getMessage() for r in _msgs(caplog, "rejeitada")]
    assert len(msgs) == 2 and msgs[0] != msgs[1]


def test_backoff_delay_sequence_and_reset(mgr):
    seq = []
    for n in range(6):
        mgr._consecutive_unreachable = n
        seq.append(mgr.next_delay(30))
    assert seq == [30, 60, 120, 240, 300, 300]
    mgr._consecutive_unreachable = 0
    assert mgr.next_delay(30) == 30


def test_backoff_not_applied_when_license_blocked(mgr):
    mgr._consecutive_unreachable = 7
    assert mgr.next_delay(30, blocked=True) == 30


async def test_backoff_never_passes_exp_or_revalidate_by(mgr, monkeypatch):
    real = int(time.time())
    activate(mgr, make_token(claims(iat=real - 100, nbf=real - 100, exp=real + 30 * DAY)), now=real)
    seed_envelope(mgr.path, iat=real - LIMIT + 10)  # revalidate_by em ~10 s
    mgr._consecutive_unreachable = 10

    async def no_refresh(*a, **k):
        return False

    monkeypatch.setattr(mgr, "refresh", no_refresh)
    sleeps = []

    async def fake_sleep(d):
        sleeps.append(d)
        raise asyncio.CancelledError

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    with pytest.raises(asyncio.CancelledError):
        await mgr.revalidate_forever(None, poll=30)
    assert sleeps and sleeps[0] <= 11


# ------------------------------------------------------------------ integração: app real
def _offline(lic):
    def boom(request):
        raise httpx.ConnectError("offline", request=request)

    lic._client_factory = lambda: _client(boom)


@pytest.mark.usefixtures("fake_claude_on_path")
@pytest.mark.parametrize("cli", ["claude", "agy", "codex", "cursor", "gemini"])
async def test_offline_past_deadline_blocks_routes_and_mcp_then_unlocks(tmp_path, monkeypatch, cli):
    from test_desktop_app import FakeTerminal

    app, manager, lic, ws = await _gate(tmp_path, monkeypatch, token=_valid_token())
    async with app.router.lifespan_context(app), _ui(app) as http:
        orch = manager.workspaces[ws.id].orchestrator_id
        manager.agents[orch].provider = cli  # a trava vale para o orquestrador de qualquer CLI
        assert manager.snapshot()["license"]["status"] == "active"  # boot: contato online gravou o envelope
        assert "remote_envelope" in json.loads(lic.path.read_text())
        term = FakeTerminal.instances[0]

        def agent() -> dict:  # token próprio do orquestrador (o global deixou de existir)
            # a trava mata o orquestrador (token revogado => 401); aqui simulamos um processo que sobreviveu
            # com token válido para provar que a LICENÇA, por si só, fecha a ponte (403)
            manager.agents[orch].status = "running"
            return {"Authorization": f"Bearer {manager.issue_agent_token(orch)}"}

        # a internet cai e o último contato fica mais velho que o prazo
        _offline(lic)
        seed_envelope(lic.path, iat=int(time.time()) - LIMIT - 5)
        res = await http.post("/api/license/refresh")
        body = res.json()
        assert body["status"] == "revalidation_required" and not body["valid"]
        assert body["error"]["code"] == "revalidation_required"
        assert term.killed  # mesmo tratamento de uma licença que expira com o app aberto
        assert manager.snapshot()["license"]["status"] == "revalidation_required"

        for method, path, payload in [
                ("POST", "/api/workspaces", {"name": "x", "cwd": str(tmp_path)}),
                ("POST", f"/api/workspaces/{ws.id}/resume", {}),
                ("POST", f"/api/workspaces/{ws.id}/orchestrator", {}),
                ("POST", f"/api/agents/{orch}/remote-control", {"enabled": True})]:
            assert (await http.request(method, path, json=payload)).status_code == 403, path
        for path, payload in [(f"/mcp/{ws.id}/spawn", {"executor": "x", "prompt": "p"}),
                              (f"/mcp/{ws.id}/send", {"agent_id": orch, "message": "m"})]:
            assert (await http.post(path, json=payload, headers=agent())).status_code == 403, path
        assert (await http.get("/api/license")).json()["status"] == "revalidation_required"
        count = len(FakeTerminal.instances)

        # a API volta: desbloqueia sozinho (sem reiniciar) e a sessão sobe de novo
        online(lic)
        res = await http.post("/api/license/refresh")
        assert res.json()["valid"] and res.json()["status"] == "active"
        assert (await http.post(f"/mcp/{ws.id}/send", json={"agent_id": orch, "message": "m"},
                                headers=agent())).status_code != 403
        assert len(FakeTerminal.instances) == count + 1 and not FakeTerminal.instances[-1].killed


def _alive_orch_headers(manager, orch) -> dict:
    manager.agents[orch].status = "running"
    return {"Authorization": f"Bearer {manager.issue_agent_token(orch)}"}


@pytest.mark.usefixtures("fake_claude_on_path")
async def test_stale_license_blocks_at_boot_until_online(tmp_path, monkeypatch):
    from test_desktop_app import FakeTerminal

    app, manager, lic, _ws = await _gate(tmp_path, monkeypatch, token=_valid_token())
    _offline(lic)  # sem rede no boot e sem envelope (arquivo antigo/migração)
    async with app.router.lifespan_context(app), _ui(app) as http:
        assert FakeTerminal.instances == []
        assert manager.snapshot()["license"]["status"] == "revalidation_required"
        online(lic)
        assert (await http.post("/api/license/refresh")).json()["valid"]
        assert len(FakeTerminal.instances) == 1


@pytest.mark.usefixtures("fake_claude_on_path")
async def test_signed_revocation_survives_reverting_license_json(tmp_path, monkeypatch):
    from test_desktop_app import FakeTerminal

    app, manager, lic, ws = await _gate(tmp_path, monkeypatch, token=_valid_token())
    async with app.router.lifespan_context(app), _ui(app) as http:
        orch = manager.workspaces[ws.id].orchestrator_id
        term = FakeTerminal.instances[0]
        online(lic, "revoked")  # servidor revoga
        res = await http.post("/api/license/refresh")
        assert res.json()["status"] == "revoked" and term.killed

        # o usuário reverte o que não é assinado e bloqueia a API
        data = json.loads(lic.path.read_text())
        data["remote"] = {"lid": LID, "status": "active", "exp": None, "iat": 0}
        data["checked_at"] = 0
        data.pop("max_seen_time", None)
        lic.path.write_text(json.dumps(data))
        _offline(lic)
        res = await http.post("/api/license/refresh")
        assert res.json()["status"] == "revoked" and not res.json()["valid"]
        assert (await http.post(f"/mcp/{ws.id}/send", json={"agent_id": orch, "message": "m"},
                                headers=_alive_orch_headers(manager, orch))).status_code == 403
        assert (await http.post(f"/api/workspaces/{ws.id}/resume", json={})).status_code == 403


async def test_activation_fetches_envelope_immediately(http):
    now = int(time.time())
    token = make_token(claims(iat=now, nbf=now, exp=now + 3600))
    ok = await http.put("/api/license", json={"token": token})
    body = ok.json()
    assert ok.status_code == 200 and body["valid"] and body["last_online_at"] is not None
    assert body["revalidate_by"] - body["last_online_at"] == LIMIT


async def test_activation_offline_requires_revalidation(http):
    _offline(http.manager.license_manager)
    now = int(time.time())
    token = make_token(claims(iat=now, nbf=now, exp=now + 3600))
    res = await http.put("/api/license", json={"token": token})
    assert res.status_code == 200 and res.json()["status"] == "revalidation_required"


def test_public_event_and_keys_unchanged():
    assert LicenseManager.public_event({"status": "revalidation_required", "plan": "pro", "exp": 1,
                                        "email": "x"}) == {
        "type": "license", "license": {"status": "revalidation_required", "plan": "pro", "exp": 1}}
    assert KEYS and RKEYS and set(KEYS) != set(RKEYS)  # chaveiros separados
    assert licensing.localize_message("Conecte-se à internet para revalidar a licença.", "en") \
        == "Connect to the internet to revalidate the license."
