"""Idioma en do que o backend entrega à IA e à UI: catálogo, list_executors, helper MCP, cota, erros de spawn."""

import re
import time

import pytest
from test_desktop_app import FakeTerminal, _manager, fake_claude_on_path  # noqa: F401

from geppetto_app import catalog, catalog_i18n, efficiency, helper, prompts, quota, server


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path / "home"))


PT_RE = re.compile(r"[áéíóúãõçêâ]|\b(não|para|erro|agente|sessão|tarefas?|modelo)\b", re.I)


def _flatten(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _flatten(k)
            yield from _flatten(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _flatten(v)
    elif isinstance(obj, str):
        yield obj


# ------------------------------------------------------------------ catálogo
def test_label_api_keeps_keys_and_pt_is_unchanged():
    assert catalog.task_type_labels("pt-BR") == catalog.TASK_TYPES
    assert catalog.task_type_labels("") == catalog.TASK_TYPES
    assert catalog.difficulty_labels() == catalog.DIFFICULTIES
    assert catalog.legend("pt-BR") == catalog.LEGEND
    en = catalog.task_type_labels("en")
    assert list(en) == list(catalog.TASK_TYPES) and en["tests"] == "tests"
    assert list(catalog.difficulty_labels("en")) == list(catalog.DIFFICULTIES)
    assert list(catalog.legend("en")) == list(catalog.LEGEND)
    for text in [*en.values(), *catalog.difficulty_labels("en").values(), *catalog.legend("en").values()]:
        assert not PT_RE.search(text), text


def test_every_catalog_model_has_english_texts():
    for key, info in catalog.MODELS.items():
        texts = catalog_i18n.MODEL_TEXTS_EN.get(key, {})
        for field in ("summary", "note", "price_note", "orchestrator_note"):
            assert bool(getattr(info, field)) == bool(texts.get(field)), (key, field)
            assert not PT_RE.search(texts.get(field, "")), (key, field, texts.get(field))
    assert set(catalog_i18n.CLI_NOTES_EN) == {k for k, c in catalog.CLI_INFO.items() if c.note}
    assert set(catalog_i18n.EFFORT_NOTES_EN) == {k for k, c in catalog.CLI_INFO.items() if c.effort.note}


@pytest.mark.parametrize("cli,model", [
    ("claude", "sonnet"), ("claude", "fable"), ("agy", "gemini-3.8-flash-high"), ("codex", "gpt-6.1-sol"),
    ("gemini", "gemini-3.1-pro"), ("cursor", "composer-2.5"), ("claude", "algo-desconhecido"),
])
def test_describe_in_english_has_no_portuguese(cli, model):
    pt = catalog.describe(cli, cli, cli, model)
    en = catalog.describe(cli, cli, cli, model, "en")
    assert pt == catalog.describe(cli, cli, cli, model, "pt-BR")
    for text in _flatten({k: en[k] for k in (
            "summary", "note", "price_note", "orchestrator_note", "effort_note", "usage", "model_name", "cli_name")}):
        assert not PT_RE.search(text), (cli, model, text)
    assert en["strengths"] == pt["strengths"] and en["cost"] == pt["cost"]


def test_cli_efforts_localised():
    assert catalog.cli_efforts()["claude"]["note"] == "Effort (--effort) desta sessão."
    assert catalog.cli_efforts("en")["claude"]["note"] == "This session's effort (--effort)."


# ------------------------------------------------------------------ manager
async def test_executors_payload_is_english_and_pt_is_unchanged(tmp_path, fake_claude_on_path):  # noqa: F811
    mgr = await _manager(tmp_path)
    ws = await mgr.create_workspace("w", str(tmp_path))
    pt = mgr.executors_payload(ws.id)
    assert pt["task_types"] == catalog.TASK_TYPES and pt["difficulties"] == catalog.DIFFICULTIES
    assert pt["legend"] == catalog.LEGEND and pt["how_to_choose"] == prompts.prompt_texts("pt-BR")["HOW_TO_CHOOSE"]
    data = mgr.settings.to_dict()
    data["general"]["language"] = "en"
    mgr.store.save(data)
    en = mgr.executors_payload(ws.id)
    assert en["task_types"] == catalog.task_type_labels("en") and en["legend"] == catalog.legend("en")
    assert en["difficulties"] == catalog.difficulty_labels("en")
    joined = " ".join(en["how_to_choose"])
    assert "complex implementation" in joined and "implementação complexa" not in joined
    for e in en["executors"]:
        for field in ("note", "price_note"):  # `description` do perfil é texto do usuário e vence o catálogo
            assert not PT_RE.search(e[field] or ""), (e["id"], field, e[field])
    assert [e["id"] for e in en["executors"]] == [e["id"] for e in pt["executors"]]
    assert en["ranking"] == pt["ranking"]
    snap = mgr.snapshot()
    assert snap["task_types"] == catalog.task_type_labels("en")
    sugg = mgr.executor_suggestions()
    assert {p["name"] for p in sugg["packages"]} == {"Economy", "Balanced", "Complete"}
    assert not PT_RE.search(sugg["methodology"])
    for pkg in sugg["packages"]:
        for prof in pkg["profiles"]:
            assert not PT_RE.search(prof["reason"] + prof["price_note"]), prof
    for orch in sugg["orchestrators"]:
        assert not PT_RE.search(orch["tier_label"] + orch["reason"]), orch
    with pytest.raises(ValueError, match="does not exist"):
        await mgr.spawn(ws.id, "nope", "x")
    with pytest.raises(KeyError, match="does not exist"):
        mgr._workspace("zzz")
    await mgr.shutdown()


async def test_suggestions_pt_default(tmp_path, fake_claude_on_path):  # noqa: F811
    mgr = await _manager(tmp_path)
    sugg = mgr.executor_suggestions()
    assert {p["name"] for p in sugg["packages"]} == {"Econômico", "Equilibrado", "Completo"}
    assert sugg["methodology"] == efficiency.METHODOLOGY
    with pytest.raises(ValueError, match="não está configurada"):
        mgr._provider(mgr.settings, "zzz")
    await mgr.shutdown()


# ------------------------------------------------------------------ cota
def _window_entry(now):
    return {"windows": [{"kind": "weekly", "group": "Gemini Models", "used_percentage": 2.5,
                         "resets_at": now + 6 * 86400 + 16 * 3600}], "updated_at": now}


def test_quota_notes_in_english_and_pt():
    now = time.time()
    entry = {"agy": _window_entry(now)}
    pt = quota.executor_quota("agy", "agy", "gemini-3.8-flash", "Gemini 3.8 Flash", entry, None, now)
    en = quota.executor_quota("agy", "agy", "gemini-3.8-flash", "Gemini 3.8 Flash", entry, None, now, "en")
    assert pt and en
    assert "usado, renova em" in pt["note"]
    assert "used, renews in" in en["note"] and not PT_RE.search(en["note"].replace("Gemini Models", ""))
    limits = {"five_hour": {"used_percentage": 3.0, "resets_at": now + 3 * 3600}, "updated_at": now}
    note = quota.executor_quota("claude", "claude", "sonnet", "Claude Sonnet", None, limits, now, "en")["note"]
    assert note.startswith("5 h: 3% used, renews in ")
    assert quota.format_duration(0, "en") == "renewing" and quota.format_duration(0) == "renovando"


# ------------------------------------------------------------------ helper MCP
def test_helper_tools_in_english(monkeypatch):
    monkeypatch.setenv("GEPPETTO_LANG", "en")
    reply = helper.handle_message("w", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    tools = reply["result"]["tools"]
    assert [t["name"] for t in tools] == [t["name"] for t in helper.TOOLS]
    for text in _flatten([_descriptions(t) for t in tools]):
        assert not PT_RE.search(text), text
    spawn = next(t for t in tools if t["name"] == "spawn_agents")
    item = spawn["inputSchema"]["properties"]["agents"]["items"]["properties"]
    assert item["task_type"]["enum"] == list(catalog.TASK_TYPES)  # as chaves não mudam
    assert item["reason"]["description"].startswith("Why this agent")
    monkeypatch.delenv("GEPPETTO_LANG")
    pt = helper.handle_message("w", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
    assert pt == helper.TOOLS and pt[0]["description"].startswith("Lista os agentes")


def test_every_english_tool_description_is_mapped():
    en = helper.tools_for("en")
    missing = []

    def walk(node, path):
        if isinstance(node, dict):
            if isinstance(node.get("description"), str) and node["description"] == _lookup(helper.TOOLS, path):
                missing.append(path)
            for key, child in (node.get("properties") or {}).items():
                walk(child, f"{path}.{key}")
            if isinstance(node.get("items"), dict):
                walk(node["items"], path)

    for tool in en:
        if tool["description"] == next(t for t in helper.TOOLS if t["name"] == tool["name"])["description"]:
            missing.append(tool["name"])
        walk(tool["inputSchema"], tool["name"])
    assert not missing, missing


def _lookup(tools, path):
    name, *rest = path.split(".")
    node = next(t for t in tools if t["name"] == name)["inputSchema"]
    for key in rest:
        while "properties" not in node and isinstance(node.get("items"), dict):
            node = node["items"]
        node = node["properties"][key]
    return node.get("description")


def _descriptions(node):
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "description" and isinstance(v, str):
                yield v
            elif k != "enum":
                yield from _descriptions(v)
    elif isinstance(node, list):
        for v in node:
            yield from _descriptions(v)


def test_helper_errors_follow_language(monkeypatch):
    monkeypatch.setenv("GEPPETTO_LANG", "en")
    reply = helper.handle_message("w", {"jsonrpc": "2.0", "id": 1, "method": "nada"})
    assert reply["error"]["message"] == "Unsupported method: nada"
    monkeypatch.delenv("GEPPETTO_LANG")
    reply = helper.handle_message("w", {"jsonrpc": "2.0", "id": 1, "method": "nada"})
    assert reply["error"]["message"] == "Método não suportado: nada"


# ------------------------------------------------------------------ erros de spawn
def test_spawn_errors_in_both_languages():
    items = [{"task_type": "xx"}, "lixo", {"task_type": "tests", "reason": "r", "difficulty": "zz"}]
    pt = server._spawn_errors(items)
    assert pt == server._spawn_errors(items, "pt-BR")
    assert "agente 1: task_type 'xx' inválido; use um de: " in pt[0] and "item inválido" in pt[2]
    en = server._spawn_errors(items, "en")
    assert len(en) == len(pt)
    assert en[0].startswith("agent 1: task_type 'xx' is invalid; use one of: complex_impl")
    assert "agent 1: reason is required" in en[1] and en[2] == "agent 2: invalid item"
    assert en[3] == "agent 3: difficulty 'zz' is invalid; use low, medium, high"
    assert server._spawn_errors([{"reason": "r"}], "en") == [
        "agent 1: task_type is missing; use one of: " + ", ".join(catalog.TASK_TYPES)]


# ------------------------------------------------------------------ licença
def test_license_messages_localised():
    from geppetto_app import licensing

    err = {"code": "expired", "message": "licença expirada"}
    assert licensing.localize_error(err, "pt-BR") == err
    assert licensing.localize_error(err, "en") == {"code": "expired", "message": "license expired"}
    assert licensing.localize_message(f"token maior que {licensing.MAX_TOKEN_BYTES} bytes", "en").startswith("token larger")
    st = {"status": "invalid", "error": err, "machine_id_error": None}
    assert licensing.localize_status(st, "en")["error"]["message"] == "license expired"
    assert st["error"]["message"] == "licença expirada"  # original intacto
    for msg in licensing._EN_MESSAGES.values():
        assert not PT_RE.search(msg), msg


@pytest.mark.parametrize("lang", ["en", "pt-BR"])
async def test_suspend_for_license_follows_language(tmp_path, fake_claude_on_path, monkeypatch, lang):  # noqa: F811
    from geppetto_app import notify

    mgr = await _manager(tmp_path)
    data = mgr.settings.to_dict()
    data["general"]["language"] = lang
    mgr.store.save(data)
    proj = tmp_path / "proj"
    proj.mkdir()
    await mgr.create_workspace("w", str(proj))
    shown, notices = [], []
    monkeypatch.setattr(notify, "show", lambda title, body, urgent=False: shown.append((title, body)))
    monkeypatch.setattr(mgr, "notice", lambda text, level="info": notices.append(text))

    class _T:
        def kill(self):
            pass

    agent = next(a for a in mgr.agents.values() if a.terminal)
    agent.terminal = _T()
    await mgr.suspend_for_license()
    if lang == "en":
        assert notices == ["License inactive: sessions ended."]
        assert shown[0][0] == "Geppetto — License inactive" and not PT_RE.search(shown[0][1])
    else:
        assert notices == ["Licença inativa: sessões encerradas."]
        assert shown[0][0] == "Geppetto — Licença inativa"
    await mgr.shutdown()


@pytest.mark.usefixtures("remote_api_enabled")
@pytest.mark.usefixtures("fake_claude_on_path")
async def test_license_required_in_english(tmp_path, monkeypatch):
    from test_licensing import _gate, _ui

    app, manager, _lic, ws = await _gate(tmp_path, monkeypatch)
    data = manager.settings.to_dict()
    data["general"]["language"] = "en"
    manager.store.save(data)
    async with app.router.lifespan_context(app), _ui(app) as http:
        manager.set_license_state({"valid": False, "status": "none"})
        res = await http.post(f"/api/workspaces/{ws.id}/demand", json={"text": "hi"})
        assert res.status_code == 403 and res.json()["detail"] == "Active license required."
        res = await http.put("/api/license", json={"token": ""})
        assert res.status_code == 400 and res.json()["detail"]["code"] == "bad_format"
        assert res.json()["detail"]["message"] == "missing token"


# ------------------------------------------------------------------ troca de idioma a quente
async def test_language_change_reemits_localized_snapshot(tmp_path, fake_claude_on_path):  # noqa: F811
    mgr = await _manager(tmp_path)
    queue = mgr.subscribe()
    previous = mgr._lang()
    assert mgr.snapshot()["task_types"] == catalog.TASK_TYPES
    # sem troca de idioma não há reenvio
    assert mgr.reemit_if_language_changed(previous) is False and queue.empty()
    data = mgr.settings.to_dict()
    data["general"]["language"] = "en"
    mgr.store.save(data)
    assert mgr.reemit_if_language_changed(previous) is True
    snap = queue.get_nowait()
    assert snap["type"] == "snapshot" and snap["relang"] is True
    assert snap["task_types"] == catalog.task_type_labels("en")
    assert snap["cli_efforts"]["claude"]["note"] == "This session's effort (--effort)."
    # endpoint leve para a prévia ainda não salva
    assert mgr.localized_payload("pt-BR")["task_types"] == catalog.TASK_TYPES
    assert mgr.localized_payload()["cli_efforts"]["claude"]["note"] == "This session's effort (--effort)."
