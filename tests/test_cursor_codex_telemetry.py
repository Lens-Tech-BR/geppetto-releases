"""
Telemetria plugável (`geppetto_app/telemetry.py`) do Cursor CLI e do Codex CLI: conversa, usage e cota.
100% offline: bancos SQLite, protobuf e JSONL temporários; HTTP simulado com `httpx.MockTransport`.
"""

import hashlib
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from geppetto_app import agy, codex, cursor, telemetry  # noqa: E402
from geppetto_app.manager import Agent, Manager, Workspace  # noqa: E402
from geppetto_app.settings import PRESETS, AppSettings, General, Profile, SettingsStore  # noqa: E402

NOW = time.time()
SINCE = NOW - 100


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    for key in [k for k in os.environ if k.startswith(("GEPPETTO_", "CURSOR_", "CODEX_"))]:
        monkeypatch.delenv(key)
    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("GEPPETTO_CURSOR_DIR", str(tmp_path / "cursor"))
    monkeypatch.setenv("GEPPETTO_CURSOR_AUTH_FILE", str(tmp_path / "no-auth.json"))
    monkeypatch.setenv("GEPPETTO_CODEX_DIR", str(tmp_path / "codex"))


# ---------------------------------------------------------------------------------- helpers protobuf
def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        byte, n = n & 0x7F, n >> 7
        out.append(byte | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _pb(fields: list) -> bytes:
    out = b""
    for number, value in fields:
        if isinstance(value, int):
            out += _varint(number << 3) + _varint(value)
        else:
            out += _varint(number << 3 | 2) + _varint(len(value)) + value
    return out


# ---------------------------------------------------------------------------------- Cursor
def _cursor_chat(tmp_path, cwd: str, chat_id: str, *, prompt: str = "oi", used=None, size=256000,
                 created=None, has_conv=True, calls: int = 2) -> Path:
    group = hashlib.md5(cwd.encode()).hexdigest()  # noqa: S324
    chat = tmp_path / "cursor" / "chats" / group / chat_id
    chat.mkdir(parents=True)
    (chat / "meta.json").write_text(json.dumps({
        "cwd": cwd, "createdAtMs": int((created or NOW) * 1000), "hasConversation": has_conv}), encoding="utf-8")
    with sqlite3.connect(chat / "store.db") as db:
        db.execute("CREATE TABLE meta (key text primary key, value text)")
        db.execute("CREATE TABLE blobs (id text primary key, data blob)")
        db.execute("INSERT INTO blobs VALUES ('u0', ?)", (_pb([(1, prompt.encode())]),))
        for i in range(calls):
            db.execute("INSERT INTO blobs VALUES (?, ?)", (f"s{i}", _pb([(5, _pb([(1, 1), (2, 2)]))])))
        if used is not None:
            db.execute("INSERT INTO blobs VALUES ('root', ?)", (_pb([(5, _pb([(1, used), (2, size)]))]),))
            db.execute("INSERT INTO meta VALUES ('0', ?)", (json.dumps({"latestRootBlobId": "root"}).encode().hex(),))
    return chat


def test_is_cursor():
    assert cursor.is_cursor("cursor-agent") and cursor.is_cursor("/usr/local/bin/agent")
    assert cursor.is_cursor(r"C:\x\cursor-agent.exe")
    assert not cursor.is_cursor("codex") and not cursor.is_cursor("agy")


def test_norm_dir_windows_verbatim_and_file_uris(tmp_path):
    target = agy._norm_dir(r"C:\Users\Foo\Proj")
    assert target == "c:/users/foo/proj"
    assert agy._norm_dir(r"\\?\C:\Users\Foo\Proj") == target
    assert agy._norm_dir(r"//?/C:/Users/Foo/Proj/") == target
    assert agy._norm_dir(r"\??\C:\Users\Foo\Proj") == target
    assert agy._norm_dir("file:///C:/Users/Foo/Proj") == target
    assert agy._norm_dir(r"C:\Users/Foo\Proj\\") == target
    assert agy._norm_dir(r"\\?\UNC\Server\Share\Proj") == agy._norm_dir(r"\\Server\Share\Proj")
    real_dir = tmp_path / "real_proj"
    real_dir.mkdir()
    assert agy._norm_dir(str(real_dir)) == agy._norm_dir(f"file://{real_dir.as_posix()}")


def test_cursor_find_conversation(tmp_path):
    cwd = str(tmp_path / "proj")
    _cursor_chat(tmp_path, cwd, "old", created=NOW - 9999)
    _cursor_chat(tmp_path, cwd, "nao-conversou", has_conv=False)
    _cursor_chat(tmp_path, cwd, "outra", prompt="outra coisa", created=NOW + 5)
    _cursor_chat(tmp_path, cwd, "alvo", prompt="Pesquise X agora", created=NOW + 10)
    _cursor_chat(tmp_path, str(tmp_path / "outra-pasta"), "fora")
    assert cursor.find_conversation(cwd, SINCE, "pesquise  X", set()) == "alvo"
    assert cursor.find_conversation(cwd + "/", SINCE, None, set()) == "outra"  # mais antiga das candidatas
    assert cursor.find_conversation(cwd, SINCE, "pesquise X", {"alvo", "outra"}) is None
    assert cursor.find_conversation(str(tmp_path / "vazio"), SINCE, None, set()) is None


def test_cursor_find_conversation_skips_executor_boilerplate_without_hint(tmp_path):
    cwd = str(tmp_path / "proj")
    _cursor_chat(tmp_path, cwd, "exec", prompt="Você é um executor do Geppetto, numa sessão nova.")
    assert cursor.find_conversation(cwd, SINCE, None, set()) is None
    _cursor_chat(tmp_path, cwd, "orch", prompt="ola", created=NOW + 1)
    assert cursor.find_conversation(cwd, SINCE, None, set()) == "orch"


def test_cursor_read_usage_from_store_db(tmp_path):
    _cursor_chat(tmp_path, str(tmp_path / "p"), "c1", used=25600, size=256000, calls=3)
    assert cursor.read_usage("c1") == {"tokens_in": 25600, "tokens_out": None, "calls": 4,  # 3 snapshots + o próprio blob raiz
                                       "context_size": 256000, "context_pct": 10.0}
    assert cursor.read_usage("nao-existe") is None


def test_cursor_read_usage_screen_fallback(tmp_path):
    _cursor_chat(tmp_path, str(tmp_path / "p"), "c2", used=None, calls=1)  # store.db sem contexto
    screen = ["resposta do modelo", "", "composer-2.5 · 200K · 37.5%", "? for shortcuts"]
    usage = cursor.read_usage("c2", screen_lines=screen)
    assert usage == {"calls": 1, "context_pct": 37.5, "context_size": 200000}
    assert cursor.read_usage("c2", screen_lines=["sem rodape"]) is None
    assert cursor.parse_screen_usage(["Auto · 12%"]) == {"context_pct": 12.0, "context_size": None}
    grok_footer = ["  Grok 4.7 256K Medium Fast · 12%   Run Everything"]
    assert cursor.parse_screen_usage(grok_footer) == {"context_pct": 12.0, "context_size": 256000}
    assert cursor.read_usage("", screen_lines=grok_footer) == {"calls": 1, "context_pct": 12.0, "context_size": 256000}
    assert cursor.read_usage("", screen_lines=["sem rodape"]) is None


def test_cursor_wal_and_windows_cwd_hashes(tmp_path, monkeypatch):
    cwd_win = r"C:\Users\Foo\Proj"
    group = hashlib.md5(cwd_win.lower().encode("utf-8")).hexdigest()  # noqa: S324
    chat = tmp_path / "cursor" / "chats" / group / "wal-chat"
    chat.mkdir(parents=True)
    # meta.json sem campo cwd para exercitar fallback por _cwd_hashes
    (chat / "meta.json").write_text(json.dumps({
        "createdAtMs": int((NOW + 1) * 1000), "hasConversation": True}), encoding="utf-8")
    db_path = chat / "store.db"
    conn = sqlite3.connect(db_path, isolation_level=None)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE meta (key text primary key, value text)")
        conn.execute("CREATE TABLE blobs (id text primary key, data blob)")
        conn.execute("BEGIN")
        conn.execute("INSERT INTO blobs VALUES ('u0', ?)", (_pb([(1, b"tarefa no wal")]),))
        conn.execute("INSERT INTO blobs VALUES ('root', ?)", (_pb([(5, _pb([(1, 64000), (2, 256000)]))]),))
        conn.execute("INSERT INTO meta VALUES ('0', ?)", (json.dumps({"latestRootBlobId": "root"}).encode().hex(),))
        conn.execute("COMMIT")
        # Simula Windows com WAL ativo (sem checkpoint para store.db)
        monkeypatch.setattr(cursor.sys, "platform", "win32")
        assert cursor.find_conversation(r"c:\users\foo\proj\\", SINCE, "tarefa no wal", set()) == "wal-chat"
        assert cursor.read_usage("wal-chat") == {
            "tokens_in": 64000, "tokens_out": None, "calls": 1, "context_size": 256000, "context_pct": 25.0,
        }
    finally:
        conn.close()


def test_cursor_parse_quota():
    usage = {"billingCycleEnd": "1800000000000", "planUsage": {
        "totalPercentUsed": 42.34, "apiPercentUsed": 10.0, "autoPercentUsed": 0.0, "displayMessage": "Você usou 42%"},
        "spendLimitUsage": {"individualLimit": 2000, "individualUsed": 500}}
    parsed = cursor.parse_quota(usage, {"planInfo": {"planName": "Pro"}}, {"hardLimit": 20})
    keys = {w["key"]: w for w in parsed["windows"]}
    assert list(keys) == ["monthly:included", "monthly:api", "monthly:auto", "monthly:on-demand"]
    assert keys["monthly:included"]["label"] == "Incluído · Pro"
    assert keys["monthly:included"]["used_percentage"] == 42.3  # já vem em 0..100
    assert keys["monthly:included"]["detail"] == "Você usou 42%"
    assert keys["monthly:included"]["resets_at"] == 1800000000.0
    assert keys["monthly:api"]["detail"] == "API: 10.0%" and keys["monthly:auto"]["used_percentage"] == 0.0
    assert keys["monthly:on-demand"]["detail"] == "$5.00 / $20.00"
    assert keys["monthly:on-demand"]["used_percentage"] == 25.0
    only = cursor.parse_quota({"planUsage": {"totalPercentUsed": 5}}, None, {"noUsageBasedAllowed": True, "hardLimit": 9})
    assert [w["key"] for w in only["windows"]] == ["monthly:included"]
    assert only["windows"][0]["label"] == "Incluído · Plano"
    assert cursor.parse_quota({}) is None


def _mock_cursor_http(monkeypatch, seen: list, usage_status=200):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, request.headers.get("authorization"), request.headers.get("x-cursor-client-type")))
        if request.url.path.endswith("GetCurrentPeriodUsage"):
            return httpx.Response(usage_status, json={"billingCycleEnd": "1800000000000",
                                                      "planUsage": {"totalPercentUsed": 20}})
        if request.url.path.endswith("GetPlanInfo"):
            return httpx.Response(200, json={"planInfo": {"planName": "Pro"}})
        return httpx.Response(500)  # GetHardLimit falha: best-effort

    real = httpx.Client
    monkeypatch.setattr(cursor.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))


def test_cursor_read_quota_with_auth_file(tmp_path, monkeypatch):
    auth = tmp_path / "auth.json"
    auth.write_text(json.dumps({"accessToken": "tok-arquivo"}), encoding="utf-8")
    monkeypatch.setenv("GEPPETTO_CURSOR_AUTH_FILE", str(auth))
    monkeypatch.setenv("CURSOR_API_ENDPOINT", "https://cursor.test")
    seen: list = []
    _mock_cursor_http(monkeypatch, seen)
    result = cursor.read_quota("cursor-agent", {})
    assert result["error"] is None
    assert [w["key"] for w in result["windows"]] == ["monthly:included"]
    assert result["windows"][0]["label"] == "Incluído · Pro"
    assert {s[1] for s in seen} == {"Bearer tok-arquivo"} and {s[2] for s in seen} == {"cli"}
    assert [s[0].rsplit("/", 1)[1] for s in seen] == ["GetCurrentPeriodUsage", "GetPlanInfo", "GetHardLimit"]
    assert "tok-arquivo" not in json.dumps(result)


def test_cursor_read_quota_env_token_wins_and_errors_never_raise(tmp_path, monkeypatch):
    seen: list = []
    _mock_cursor_http(monkeypatch, seen)
    monkeypatch.setattr(cursor.sys, "platform", "linux")
    assert cursor.read_quota("x", {})["error"]  # sem token em lugar nenhum
    assert seen == []
    assert cursor.read_quota("x", {"CURSOR_API_KEY": "tok-env"})["error"] is None
    assert seen[0][1] == "Bearer tok-env"
    _mock_cursor_http(monkeypatch, [], usage_status=401)
    denied = cursor.read_quota("x", {"CURSOR_API_KEY": "tok-env"})
    assert denied["windows"] == [] and "tok-env" not in denied["error"]


# ---------------------------------------------------------------------------------- Codex
def _codex_event(total_in, total_out, last_total, window, primary=None, secondary=None) -> str:
    return json.dumps({"type": "event_msg", "payload": {
        "type": "token_count",
        "info": {"total_token_usage": {"input_tokens": total_in, "cached_input_tokens": 10,
                                       "output_tokens": total_out},
                 "last_token_usage": {"total_tokens": last_total}, "model_context_window": window},
        "rate_limits": {"primary": primary, "secondary": secondary}}})


def _codex_state(tmp_path, cwd: str, thread_id: str, *, first="oi", created=None, rollout=None, tokens=0) -> None:
    root = tmp_path / "codex"
    root.mkdir(exist_ok=True)
    with sqlite3.connect(root / "state_5.sqlite") as db:
        db.execute("CREATE TABLE IF NOT EXISTS threads (id text, cwd text, created_at integer,"
                   " first_user_message text, rollout_path text, tokens_used integer)")
        db.execute("INSERT INTO threads VALUES (?, ?, ?, ?, ?, ?)",
                   (thread_id, cwd, int(created or NOW), first, str(rollout) if rollout else None, tokens))


def test_is_codex():
    assert codex.is_codex("codex") and codex.is_codex("/opt/bin/codex.exe")
    assert not codex.is_codex("cursor-agent")


def test_codex_data_dir_precedence(tmp_path, monkeypatch):
    assert codex.data_dir() == tmp_path / "codex"
    monkeypatch.delenv("GEPPETTO_CODEX_DIR")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "home-codex"))
    assert codex.data_dir() == tmp_path / "home-codex"


def test_codex_find_conversation(tmp_path):
    cwd = str(tmp_path / "proj")
    _codex_state(tmp_path, cwd, "velha", created=NOW - 9999)
    _codex_state(tmp_path, cwd, "exec", first="Você é um executor do Geppetto, numa sessão nova.", created=NOW + 1)
    _codex_state(tmp_path, cwd, "orch", first="ola", created=NOW + 2)
    _codex_state(tmp_path, cwd, "alvo", first="Pesquise X", created=NOW + 3)
    _codex_state(tmp_path, str(tmp_path / "outra"), "fora", created=NOW + 3)
    assert codex.find_conversation(cwd, SINCE, "pesquise X", set()) == "alvo"
    assert codex.find_conversation(cwd, SINCE, None, set()) == "orch"
    assert codex.find_conversation(cwd, SINCE, None, {"orch", "alvo"}) is None


def test_codex_read_usage_from_rollout_and_fallback(tmp_path):
    rollout = tmp_path / "rollout.jsonl"
    rollout.write_text("\n".join([
        json.dumps({"type": "session_meta"}),
        _codex_event(100, 20, 120, 200000),
        "linha quebrada",
        _codex_event(500, 80, 20000, 200000),
    ]), encoding="utf-8")
    _codex_state(tmp_path, "/p", "t1", rollout=rollout, tokens=999)
    _codex_state(tmp_path, "/p", "t2", rollout=tmp_path / "ausente.jsonl", tokens=777)
    assert codex.read_usage("t1") == {"tokens_in": 500, "tokens_out": 80, "calls": 2,
                                      "context_size": 200000, "context_pct": 10.0}
    assert codex.read_usage("t2") == {"tokens_in": 777, "tokens_out": None, "calls": 1,
                                      "context_size": None, "context_pct": None}
    assert codex.read_usage("nao-existe") is None


def test_codex_without_state_db_and_with_state_6(tmp_path):
    cwd_win = r"C:\Users\Foo\Proj"
    rollout = tmp_path / "codex" / "sessions" / "2026" / "11" / "17" / "rollout-2026-11-17-thr-no-db.jsonl"
    rollout.parent.mkdir(parents=True)
    rollout.write_text("\n".join([
        json.dumps({"type": "session_meta", "payload": {
            "id": "thr-no-db", "session_id": "thr-no-db",
            "cwd": r"\\?\C:\Users\Foo\Proj", "context_window": 258400,
        }}),
        json.dumps({"type": "event_msg", "payload": {"type": "user_message", "message": "Corrija o bug Y"}}),
        _codex_event(1200, 300, 25840, None),
    ]), encoding="utf-8")
    assert not (tmp_path / "codex" / "state_5.sqlite").exists()
    assert codex.find_conversation(cwd_win, SINCE, "corrija o bug", set()) == "thr-no-db"
    assert codex.read_usage("thr-no-db") == {
        "tokens_in": 1200, "tokens_out": 300, "calls": 1,
        "context_size": 258400, "context_pct": 10.0,
    }
    # Suporte a state_6.sqlite mais novo
    with sqlite3.connect(tmp_path / "codex" / "state_6.sqlite") as db:
        db.execute("CREATE TABLE threads (id text, cwd text, created_at integer,"
                   " first_user_message text, rollout_path text, tokens_used integer)")
        db.execute("INSERT INTO threads VALUES (?, ?, ?, ?, ?, ?)",
                   ("thr-v6", r"\\?\C:\Users\Foo\Proj", int(NOW + 5), "Tarefa v6", str(rollout), 0))
    assert codex.find_conversation(cwd_win, SINCE, "tarefa v6", set()) == "thr-v6"
    assert codex.read_usage("thr-v6")["tokens_in"] == 1200


def test_codex_parse_screen_usage_and_read_usage_fallback():
    lines = ["› Ask Codex to do anything", "  ? for shortcuts      86% context left"]
    assert codex.parse_screen_usage(lines) == {"context_pct": 14.0}
    assert codex.parse_screen_usage(["  22.5% context used"]) == {"context_pct": 22.5}
    usage = codex.read_usage("", screen_lines=lines)
    assert usage == {"tokens_in": None, "tokens_out": None, "calls": 1, "context_size": None, "context_pct": 14.0}
    assert codex.read_usage("", screen_lines=["sem contexto"]) is None


def test_codex_read_quota_from_rollout(tmp_path):
    assert "ainda não gravou" in codex.read_quota()["error"]
    rollout = tmp_path / "codex" / "sessions" / "2026" / "11" / "rollout-1.jsonl"
    rollout.parent.mkdir(parents=True)
    rollout.write_text("\n".join([
        _codex_event(1, 1, 1, 1000, {"used_percent": 1.0, "resets_at": 10}),
        _codex_event(2, 2, 2, 1000, {"used_percent": 12.5, "resets_at": 1800000000},
                     {"used_percent": 40, "resets_at": 1800500000}),
    ]), encoding="utf-8")
    result = codex.read_quota("codex", {})
    assert result["error"] is None
    primary, weekly = result["windows"]
    assert (primary["key"], primary["used_percentage"], primary["resets_at"]) == ("5h", 12.5, 1800000000)
    assert (weekly["key"], weekly["used_percentage"], weekly["resets_at"]) == ("weekly", 40.0, 1800500000)
    assert set(primary) == {"key", "label", "used_percentage", "resets_at", "detail"}
    # preferência pelo rollout da tabela threads
    other = tmp_path / "outro.jsonl"
    other.write_text(_codex_event(1, 1, 1, 1000, {"used_percent": 3, "resets_at": 5}), encoding="utf-8")
    _codex_state(tmp_path, "/p", "t", rollout=other)
    assert codex.read_quota()["windows"][0]["used_percentage"] == 3.0


# ---------------------------------------------------------------------------------- registry
def test_registry_resolves_by_cli_key():
    by_id = {p.id: p for p in PRESETS}
    assert telemetry.get_quota_provider(by_id["claude"]) is None
    assert telemetry.get_quota_provider(by_id["gemini"]) is None
    assert telemetry.get_quota_provider(by_id["cursor"]).quota_source == "Cursor /usage"
    assert telemetry.get_quota_provider(by_id["codex"]).quota_source == "Codex rollout"
    assert telemetry.get_quota_provider(by_id["agy"]).quota_source == "agy /usage"
    assert [telemetry.tracker_for(by_id[i]) for i in ("claude", "agy", "cursor", "codex")] == ["", "agy", "cursor", "codex"]


def test_registry_agy_delegates_dynamically(monkeypatch):
    agy_provider = telemetry.get_quota_provider(next(p for p in PRESETS if p.id == "agy"))
    monkeypatch.setattr(agy, "read_quota", lambda command: {"windows": [], "error": f"fake {command}"})
    monkeypatch.setattr(agy, "read_usage", lambda sid: {"calls": 7})
    assert agy_provider.read_quota("c", {"X": "1"}) == {"windows": [], "error": "fake c"}
    assert agy_provider.read_usage("s", "/cwd", ["linha"]) == {"calls": 7}


# ---------------------------------------------------------------------------------- Manager + API
def _settings() -> AppSettings:
    from copy import deepcopy

    by_id = {p.id: p for p in PRESETS}
    return AppSettings(
        providers=[deepcopy(by_id[i]) for i in ("claude", "cursor", "codex")],
        orchestrators=[Profile(id="opus", provider="claude", model="opus", label="Opus")],
        executors=[Profile(id="cur", provider="cursor", model="auto", label="Cursor"),
                   Profile(id="cod", provider="codex", model="gpt-6.1-sol", label="Codex")],
        general=General(default_orchestrator="opus"),
    )


class _NoTerminal:
    def __init__(self, *a, **kw):
        raise AssertionError("não abre terminal")


async def _manager(tmp_path) -> Manager:
    store = SettingsStore(tmp_path / "app.json")
    store.save(_settings().to_dict())
    mgr = Manager(store, base_url="http://127.0.0.1:1", token="t", terminal_factory=_NoTerminal,
                  state_path=tmp_path / "ws.json")
    await mgr.start(restore=False)
    return mgr


WINDOWS = [{"key": "monthly:included", "label": "Incluído · Pro", "used_percentage": 20.0,
            "resets_at": 1.0, "detail": "x"}]


async def test_manager_refresh_quota_cursor_and_codex(tmp_path, monkeypatch):
    calls = []

    def fake_cursor(command="", env=None):
        calls.append(("cursor", command, env))
        return {"windows": WINDOWS, "error": None}

    monkeypatch.setattr(cursor, "read_quota", fake_cursor)
    monkeypatch.setattr(codex, "read_quota", lambda command="", env=None: {"windows": [], "error": "sem sessões"})
    mgr = await _manager(tmp_path)
    entry = await mgr.refresh_quota("cursor", force=True)
    assert entry["windows"] == WINDOWS and entry["source"] == "Cursor /usage" and calls[0][0] == "cursor"
    failed = await mgr.refresh_quota("codex", force=True)
    assert failed["error"] == "sem sessões" and failed["windows"] == [] and failed["source"] == "Codex rollout"
    assert set(mgr.usage_summary()["quota"]) == {"cursor", "codex"}
    with pytest.raises(KeyError):
        await mgr.refresh_quota("claude")
    await mgr.shutdown()


async def test_quota_endpoint_cursor_ok_claude_404(tmp_path, monkeypatch):
    from geppetto_app.server import create_app

    monkeypatch.setattr(cursor, "read_quota", lambda command="", env=None: {"windows": WINDOWS, "error": None})
    mgr = await _manager(tmp_path)
    transport = httpx.ASGITransport(app=create_app(mgr, restore=False))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1",
                                 headers={"Authorization": "Bearer t"}) as http:
        resp = await http.post("/api/providers/cursor/quota")
        assert resp.status_code == 200 and resp.json()["source"] == "Cursor /usage"
        assert (await http.post("/api/providers/claude/quota")).status_code == 404
    await mgr.shutdown()


async def test_poll_trackers_fills_usage_for_cursor_and_codex(tmp_path):
    cwd = tmp_path / "proj"
    cwd.mkdir()
    _cursor_chat(tmp_path, str(cwd), "chat-1", prompt="faça X", used=51200, size=256000)
    rollout = tmp_path / "r.jsonl"
    rollout.write_text(_codex_event(300, 40, 20000, 200000), encoding="utf-8")
    _codex_state(tmp_path, str(cwd), "thr-1", first="faça Y", rollout=rollout)

    mgr = await _manager(tmp_path)
    ws = Workspace(id="w", name="w", cwd=str(cwd), orchestrator_profile="opus")
    mgr.workspaces[ws.id] = ws
    agents = {}
    for kind, hint in (("cursor", "faça X"), ("codex", "faça Y")):
        agent = Agent(id=f"a-{kind}", workspace_id=ws.id, role="executor", profile_id=kind[:3], provider_id=kind,
                      adapter="generic", model="m", title=kind, cwd=str(cwd), started_at=SINCE, created_at=SINCE,
                      tracker=kind, terminal=object(), prompt_hint=hint)
        mgr.agents[agent.id] = agent
        agents[kind] = agent
    await mgr._poll_agy()  # alias de _poll_trackers
    assert agents["cursor"].session_id == "chat-1" and agents["codex"].session_id == "thr-1"
    assert agents["cursor"].usage["tokens_in"] == 51200 and agents["cursor"].usage["context_pct"] == 20.0
    assert agents["codex"].usage["tokens_out"] == 40 and agents["codex"].usage["context_pct"] == 10.0
    by_provider = mgr.usage_summary()["by_provider"]
    assert by_provider["cursor"]["tokens_in"] == 51200 and by_provider["cursor"]["reporting"] == 1
    assert by_provider["codex"]["tokens_in"] == 300 and by_provider["codex"]["tokens_out"] == 40
    for agent in agents.values():
        agent.terminal = None  # sem terminal real para o shutdown encerrar
    await mgr.shutdown()
