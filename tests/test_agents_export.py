"""Export dos agentes para o Orca (`geppetto_app/agents_export.py`, POST /api/agents/export)."""

import json
from datetime import date

import httpx
import pytest
from test_desktop_app import _manager, fake_claude_on_path  # noqa: F401

from geppetto_app import agents_export, catalog, proc
from geppetto_app.settings import claude_agy_fixture

STATS = {
    ("claude", "sonnet"): {
        "frontend": {"n": 12, "ok": 0.92, "fix": 0.08, "min": 4.0, "usd": 0.5, "weighs": True},
        "complex_impl": {"n": 3, "ok": 0.33, "fix": 0.0, "min": 9.0, "usd": 1.0, "weighs": False},
    },
    ("agy", "gemini-3.8-flash-medium"): {
        "docs": {"n": 6, "ok": 0.5, "fix": 0.0, "min": 3.0, "usd": None, "weighs": True},
    },
}


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("GEPPETTO_HOME", str(tmp_path / "home"))


def _export(settings=None, lang="pt-BR"):
    return agents_export.build_export(settings or claude_agy_fixture(), STATS, lang, today=date(2026, 11, 23))


@pytest.mark.parametrize("command,provider_id,expected", [
    ("claude", "claude", "claude"),
    ("agy", "agy", "antigravity"),
    (r"C:\Users\x\AppData\Roaming\npm\codex.cmd", "codex", "codex"),
    ("/usr/local/bin/cursor-agent", "cursor", "cursor"),
    ("meu-cli", "meu", "meu-cli"),
])
def test_orca_agent_from_cli_command(command, provider_id, expected):
    assert agents_export.orca_agent(command, provider_id) == expected


def test_orca_launch_flags():
    assert agents_export.orca_launch("claude", "sonnet", "medium")["flags"] == "--agent claude --model sonnet --effort medium"
    # `default` = modelo padrão do CLI; --effort exige --model no Orca
    assert agents_export.orca_launch("claude", "default", "high") == {
        "agent": "claude", "model": "", "effort": "", "flags": "--agent claude"}
    assert agents_export.orca_launch("antigravity", "gemini-4-hydrogen-medium", "")["flags"] == (
        "--agent antigravity --model gemini-4-hydrogen-medium")


def test_build_export_matches_list_executors_ranking_and_history():
    data = _export()
    assert data["format"] == agents_export.EXPORT_FORMAT and data["generated_at"] == "2026-11-23"
    assert set(data["ranking"]) == set(catalog.TASK_TYPES)
    assert data["history_total_tasks"] == 12 + 3 + 6
    expected = catalog.ranking([e for e in data["executors"] if e["enabled"]])
    for task_type, entry in data["ranking"].items():
        assert [row["id"] for row in entry["order"]] == expected[task_type]
        assert entry["label"] == catalog.task_type_labels("pt-BR")[task_type]
    sonnet = next(e for e in data["executors"] if e["model"] == "sonnet")
    assert sonnet["orca"]["flags"].startswith("--agent claude --model sonnet")
    assert sonnet["history"]["frontend"]["n"] == 12
    gemini = next(e for e in data["executors"] if e["provider"] == "agy")
    assert gemini["orca"]["agent"] == "antigravity"
    assert data["orchestrators"][0]["default"] is True


def test_disabled_provider_is_exported_but_left_out_of_ranking():
    settings = claude_agy_fixture()
    settings.providers[1].enabled = False  # agy
    data = _export(settings)
    gemini = next(e for e in data["executors"] if e["provider"] == "agy")
    assert gemini["enabled"] is False
    assert all(gemini["id"] not in [r["id"] for r in entry["order"]] for entry in data["ranking"].values())
    assert "desativado no Geppetto" in agents_export.render_markdown(data)


def test_secret_env_values_are_never_exported(tmp_path):
    settings = claude_agy_fixture()
    settings.providers[0].env = {"ANTHROPIC_API_KEY": "sk-super-secreto"}
    result = agents_export.write_export(_export(settings), tmp_path / "out")
    for key in ("markdown", "json", "skill"):
        assert "sk-super-secreto" not in (tmp_path / "out" / result[key]).read_text(encoding="utf-8")
    data = json.loads((tmp_path / "out" / result["json"]).read_text(encoding="utf-8"))
    assert data["providers"][0]["env_keys"] == ["ANTHROPIC_API_KEY"]


@pytest.mark.parametrize("lang,md,js,skill,heading", [
    ("pt-BR", "AGENTES.md", "agentes.json", "geppetto-agentes", "## Quem usar em cada categoria"),
    ("en", "AGENTS-EXPORT.md", "agents.json", "geppetto-agents", "## Who to use for each category"),
])
def test_write_export_creates_guide_json_and_skill(tmp_path, lang, md, js, skill, heading):
    result = agents_export.write_export(_export(lang=lang), tmp_path / "out")
    out = tmp_path / "out"
    assert result["dir"] == str(out)
    assert result["markdown"] == str(out / md) and result["json"] == str(out / js)
    assert result["skill_dir"] == str(out / "skill" / skill)
    markdown = (out / md).read_text(encoding="utf-8")
    assert heading in markdown and "--agent claude --model sonnet" in markdown
    assert "agy mcp add" not in markdown  # observação do catálogo sobre o MCP do Geppetto não vai para o Orca
    skill_md = (out / "skill" / skill / "SKILL.md").read_text(encoding="utf-8")
    assert skill_md.startswith(f"---\nname: {skill}\ndescription: \"") and skill_md.endswith(markdown)
    assert json.loads((out / js).read_text(encoding="utf-8"))["language"] == lang
    assert (result["executors"], result["orchestrators"], result["tasks"]) == (2, 1, 21)
    # exportar de novo sobrescreve na mesma pasta
    assert agents_export.write_export(_export(lang=lang), out)["markdown"] == str(out / md)


def test_markdown_flags_small_samples_and_demotions():
    markdown = agents_export.render_markdown(_export())
    assert "amostra pequena, não pesa" in markdown  # complex_impl do Sonnet: 3 tarefas
    assert "Rebaixado em documentação (6, 50%)" in markdown  # docs do Gemini: 50% com amostra que pesa


def test_install_command_is_a_suggestion_per_platform(tmp_path):
    skill = tmp_path / "skill" / "geppetto-agentes"
    posix = agents_export.install_command(skill, "darwin")
    assert posix == f'mkdir -p ~/.claude/skills && cp -R "{skill}" ~/.claude/skills/'
    windows = agents_export.install_command(skill, "win32")
    assert "Copy-Item -Recurse" in windows and "$env:USERPROFILE\\.claude\\skills" in windows


def test_reveal_opens_only_existing_folder_through_proc(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(proc, "popen_hidden", lambda argv, **kw: calls.append(argv))
    assert agents_export.reveal(tmp_path) is True
    assert calls[-1][-1] == str(tmp_path)
    assert agents_export.reveal(tmp_path / "nao-existe") is False
    assert len(calls) == 1


async def test_export_endpoints_work_without_license(tmp_path, monkeypatch, fake_claude_on_path):  # noqa: F811
    from geppetto_app.server import create_app

    mgr = await _manager(tmp_path)
    mgr.agents_export_dir = tmp_path / "export"
    monkeypatch.setattr(mgr, "is_licensed", lambda: False)  # caminho de migração: a tela de licença abre as Configurações
    revealed = []
    monkeypatch.setattr(agents_export, "reveal", lambda directory: revealed.append(directory) or True)
    transport = httpx.ASGITransport(app=create_app(mgr, restore=False))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1",
                                 headers={"Authorization": "Bearer t"}) as http:
        res = await http.post("/api/agents/export")
        assert res.status_code == 200
        body = res.json()
        assert body["dir"] == str(tmp_path / "export") and body["executors"] == 2
        assert (tmp_path / "export" / "AGENTES.md").is_file()
        assert (tmp_path / "export" / "skill" / "geppetto-agentes" / "SKILL.md").is_file()
        assert (await http.post("/api/agents/export/reveal")).json() == {"ok": True}
        assert revealed == [tmp_path / "export"]
        assert (await http.post("/api/agents/export", headers={"Authorization": "Bearer errado"})).status_code == 401
    await mgr.shutdown()


@pytest.mark.parametrize("lang,label", [("pt-BR", "Escolhas (dificuldade alta)"), ("en", "Picks (high difficulty)")])
def test_export_brings_the_three_picks_per_level(lang, label):
    data = _export(lang=lang)
    assert data["choices"] == catalog.choices([e for e in data["executors"] if e["enabled"]])
    assert set(data["choices"]) == set(catalog.TASK_TYPES)
    markdown = agents_export.render_markdown(data)
    assert markdown.count(f"**{label}:**") == len(catalog.TASK_TYPES)
    assert "0–3" in markdown and "8–12" in markdown
