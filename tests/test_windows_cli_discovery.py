"""Descoberta, elegibilidade MCP e execução dos shims npm, sem CLIs instalados."""

import asyncio
import json
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from geppetto_app import agy, catalog, codex, launch, proc, settings, terminal


@pytest.mark.parametrize("prefix", ["", "/usr/local/bin/", "C:/Program Files/npm/", "C:\\Program Files\\npm\\"])
@pytest.mark.parametrize("suffix", ["", ".exe", ".cmd", ".bat"])
def test_mcp_identity_across_platforms(prefix, suffix):
    for name in ("agy", "codex"):
        command = prefix + name.upper() + suffix.upper()
        provider = settings.Provider(id="custom", name="custom", command=command)
        assert provider.supports_mcp
        assert provider.mcp_global == (name == "agy")
        assert catalog.cli_key(command) == name
        assert settings.is_codex(command) == codex.is_codex(command) == (name == "codex")
        assert agy.is_agy(command) == (name == "agy")
    for name in ("agy-helper", "codex-wrapper", "other"):
        provider = settings.Provider(id="agy", name="custom", command=prefix + name + suffix)
        assert not provider.supports_mcp  # o id e o catálogo não garantem uma integração de lançamento
        provider.mcp_args = ["--mcp-config", "{mcp_config}"]
        assert provider.supports_mcp  # integração explícita do usuário continua válida


def test_settings_load_preserves_custom_windows_provider(tmp_path):
    provider = settings.Provider(id="custom", name="npm agy", command=r"C:\Program Files\npm\agy.cmd",
                                 args=["--custom"], env={"KEEP": "yes"}, models=["custom-model"])
    # O id do perfil é gerado (IA + modelo): com ele já gerado, carregar não reescreve o arquivo.
    data = settings.AppSettings(providers=[provider], orchestrators=[settings.Profile("custom-default", "custom")]).to_dict()
    data["general"]["default_orchestrator"] = "custom-default"
    path = tmp_path / "app.json"
    original = json.dumps({"version": settings.SCHEMA_VERSION, **data})
    path.write_text(original, encoding="utf-8")
    assert settings.SettingsStore(path).get().to_dict() == data
    assert path.read_text(encoding="utf-8") == original
    assert not path.with_suffix(".invalid.json").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="PATH/PATHEXT nativos do Windows")
def test_npm_discovery_and_launch(tmp_path, monkeypatch):
    npm = tmp_path / "Program Files" / "npm"
    npm.mkdir(parents=True)
    (npm / "agy").write_text("#!/bin/sh\n", encoding="utf-8")
    shim = npm / "agy.cmd"
    shim.write_text("@echo off\necho agy 1.5.9\n", encoding="utf-8")
    monkeypatch.setenv("APPDATA", str(npm.parent))
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(terminal, "_registry_value", lambda *args: "")
    assert str(npm) in terminal.fresh_path().split(os.pathsep)
    assert os.path.normcase(settings.resolve_command("agy")) == os.path.normcase(str(shim))
    assert settings.resolve_command(str(npm / "agy")) == str(shim)
    found = asyncio.run(settings.scan_presets())
    scanned = next(p for p in found if p["id"] == "agy")
    assert scanned["detection"]["installed"] and scanned["detection"]["version"] == "1.5.9"
    provider = settings.from_dict({"providers": [scanned], "orchestrators": [{"id": "orch", "provider": "agy"}]}).provider("agy")
    assert provider.supports_mcp and provider.mcp_global
    ctx = launch.LaunchContext("ag", "ws", "orchestrator", "default", str(tmp_path), tmp_path / "s", "http://x", "t", "default")
    assert launch.build_launch(provider, ctx).argv == terminal.wrap_for_windows(settings.resolve_command("agy"), provider.args)
    calls = []
    monkeypatch.setattr(agy, "register_mcp", lambda *args: calls.append(args))
    launch.ensure_global_mcp(provider)
    assert os.path.normcase(calls[0][0]) == os.path.normcase(str(shim))


def test_resolve_posix_keeps_extensionless_cli(tmp_path, monkeypatch):
    command = tmp_path / "agy"
    command.write_text("#!/bin/sh\n", encoding="utf-8")
    command.with_suffix(".cmd").write_text("@echo off\n", encoding="utf-8")
    monkeypatch.setattr(settings, "os", SimpleNamespace(name="posix"))
    assert settings.resolve_command(str(command)) == str(command)


def test_version_probe_uses_fresh_path(monkeypatch):
    seen = []
    monkeypatch.setattr(terminal, "fresh_path", lambda: "fresh-node-path")
    monkeypatch.setattr(settings, "run_hidden", lambda *args, **kwargs: seen.append(kwargs) or SimpleNamespace(stdout="1.2.3", stderr=""))
    assert settings._run("agy.cmd", ["--version"]) == "1.2.3"
    assert seen[0]["env"]["PATH"] == "fresh-node-path"


def test_mcp_registration_uses_fresh_environment(monkeypatch):
    seen = []
    monkeypatch.setattr(terminal, "build_env", lambda extra: {"PATH": "fresh-node-path"})
    monkeypatch.setattr(agy, "_registered", set())
    monkeypatch.setattr(agy, "run_hidden", lambda *args, **kwargs: seen.append(kwargs) or SimpleNamespace(returncode=0))
    agy.register_mcp("agy.cmd", ["helper.exe"], {})
    assert seen[0]["env"]["PATH"] == "fresh-node-path"


def test_windows_path_adds_npm_after_existing_entries(tmp_path, monkeypatch):
    npm = tmp_path / "npm"
    npm.mkdir()
    monkeypatch.setitem(sys.modules, "winreg", SimpleNamespace(HKEY_CURRENT_USER=1, HKEY_LOCAL_MACHINE=2))
    monkeypatch.setattr(terminal, "_registry_value", lambda *args: "")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("PATH", "existing")
    assert terminal._windows_fresh_path().split(os.pathsep) == ["existing", str(npm)]
    monkeypatch.setenv("PATH", str(npm))
    assert terminal._windows_fresh_path() == str(npm)


@pytest.mark.skipif(sys.platform != "win32", reason="cmd.exe e ConPTY reais")
@pytest.mark.parametrize("name", ["agy.cmd", "claude.bat", "codex.cmd", "cursor-agent.cmd"])
def test_real_npm_shim_arguments_with_spaces_and_quotes(tmp_path, name):
    folder = tmp_path / "Program Files" / "npm"
    folder.mkdir(parents=True)
    script = folder / "argv.py"
    script.write_text("import json, sys; print('RESULT=' + json.dumps(sys.argv[1:]))", encoding="utf-8")
    shim = folder / name
    shim.write_text('@echo off\n' + subprocess.list2cmdline([sys.executable, str(script)]) + ' %*\n', encoding="utf-8")
    args = ["hello world", 'say "hello"', "", "C:\\Program Files\\nodejs\\", "--version"]
    argv = proc.shim_argv(str(shim), args)
    result = proc.run_hidden(argv, capture_output=True, text=True, check=True, timeout=15)
    assert json.loads(result.stdout.split("RESULT=", 1)[1]) == args

    winpty = pytest.importorskip("winpty")
    child = winpty.PtyProcess.spawn(terminal.wrap_for_windows(str(shim), args), cwd=str(tmp_path), backend="0")
    try:
        output = ""
        while True:
            try:
                output += child.read(4096)
            except EOFError:
                break
        child.wait()
        assert child.exitstatus == 0, output
        assert "RESULT=" in output, repr(output)
        decoded, _ = json.JSONDecoder().raw_decode(output.split("RESULT=", 1)[1])
        assert decoded == args
    finally:
        child.close(force=True)
