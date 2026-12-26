"""
Nenhuma janela de console piscando (Windows): todo processo que o app cria passa pelo helper central
`geppetto_app/proc.py`, que no Windows acrescenta CREATE_NO_WINDOW + STARTUPINFO(SW_HIDE).

Roda em qualquer SO: o Windows é simulado trocando `proc.is_windows` e o `subprocess.run/Popen` é falso.
"""

import ast
import inspect
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from geppetto_app import agy, notify, proc, scratch, settings, terminal, winconsole, winjob  # noqa: E402


def _assert_hidden(kwargs: dict) -> None:
    assert kwargs["creationflags"] & proc.CREATE_NO_WINDOW
    info = kwargs["startupinfo"]
    assert info.dwFlags & proc.STARTF_USESHOWWINDOW
    assert info.wShowWindow == proc.SW_HIDE


@pytest.fixture
def fake_windows(monkeypatch):
    """Windows simulado + subprocess.run/Popen falsos que registram (argv, kwargs)."""
    calls: list[tuple[list[str], dict]] = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0, "", "")

    def fake_popen(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(pid=1, kill=lambda: None, wait=lambda: 0)

    monkeypatch.setattr(proc, "is_windows", lambda: True)
    monkeypatch.setattr(terminal, "IS_WINDOWS", True)
    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    return calls


# ------------------------------------------------------------------ helper central
def test_hidden_kwargs_is_empty_outside_windows(monkeypatch):
    monkeypatch.setattr(proc, "is_windows", lambda: False)
    assert proc.hidden_kwargs() == {}
    assert proc.hidden_kwargs(0x200) == {"creationflags": 0x200}  # flags do chamador passam intactas


def test_hidden_kwargs_on_windows_keeps_caller_flags(monkeypatch):
    monkeypatch.setattr(proc, "is_windows", lambda: True)
    kwargs = proc.hidden_kwargs(0x200)
    _assert_hidden(kwargs)
    assert kwargs["creationflags"] & 0x200
    assert proc.hidden_kwargs()["startupinfo"] is not proc.hidden_kwargs()["startupinfo"]  # um por chamada


def test_run_and_popen_hidden_pass_flags(fake_windows):
    proc.run_hidden(["x"], capture_output=True)
    proc.popen_hidden(["y"], stdin=subprocess.PIPE)
    assert [argv for argv, _ in fake_windows] == [["x"], ["y"]]
    for _, kwargs in fake_windows:
        _assert_hidden(kwargs)
    assert fake_windows[0][1]["capture_output"] is True


def test_run_hidden_outside_windows_is_plain_subprocess(monkeypatch):
    seen = {}
    monkeypatch.setattr(proc, "is_windows", lambda: False)
    monkeypatch.setattr(subprocess, "run", lambda argv, **kw: seen.update(kw))
    proc.run_hidden(["x"], text=True)
    assert seen == {"text": True}


async def test_exec_hidden_passes_flags(monkeypatch):
    import asyncio

    seen = {}

    async def fake_exec(*args, **kwargs):
        seen.update(kwargs)

    monkeypatch.setattr(proc, "is_windows", lambda: True)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    await proc.exec_hidden("git", "--version")
    _assert_hidden(seen)


def test_shim_argv_wraps_only_cmd_shims():
    assert proc.shim_argv("C:/x/agy.exe", ["-v"]) == ["C:/x/agy.exe", "-v"]
    assert proc.shim_argv("C:/x/gemini.CMD", ["-v"]) == ["cmd.exe", "/d", "/s", "/c", "@", "C:/x/gemini.CMD", "-v"]


# ------------------------------------------------------------------ pontos de chamada (Windows simulado)
def test_agy_mcp_add_and_quota_are_hidden(fake_windows, monkeypatch, tmp_path):
    monkeypatch.setattr(agy, "_registered", set())
    monkeypatch.setattr(agy, "quota_cwd", lambda: tmp_path)
    agy.register_mcp("C:/bin/agy.cmd", ["helper.exe"], {})
    agy.read_quota("C:/bin/agy.cmd")
    assert len(fake_windows) == 2
    for argv, kwargs in fake_windows:
        assert argv[:5] == ["cmd.exe", "/d", "/s", "/c", "@"]
        _assert_hidden(kwargs)


def test_cli_version_scan_is_hidden(fake_windows):
    settings._run("C:/bin/claude.exe", ["--version"])
    (argv, kwargs), = fake_windows
    assert argv == ["C:/bin/claude.exe", "--version"]
    _assert_hidden(kwargs)


def test_scratch_git_probe_is_hidden(fake_windows, tmp_path):
    scratch.ensure_git_exclude(tmp_path)
    (argv, kwargs), = fake_windows
    assert argv[:2] == ["git", "rev-parse"]
    _assert_hidden(kwargs)


@pytest.mark.real_notify_backend
def test_windows_toast_is_hidden(fake_windows):
    notify._windows_notify("Geppetto", "ok", urgent=False)
    (argv, kwargs), = fake_windows
    assert argv[0] == "powershell"
    _assert_hidden(kwargs)


def test_taskkill_is_hidden(fake_windows, monkeypatch):
    monkeypatch.setattr(winjob, "sys", SimpleNamespace(platform="win32"))
    winjob.kill_tree(1234)
    (argv, kwargs), = fake_windows
    assert argv[0] == "taskkill"
    _assert_hidden(kwargs)


def test_console_host_process_is_hidden(fake_windows, monkeypatch):
    attached = []
    kernel32 = SimpleNamespace(
        GetConsoleProcessList=lambda buf, size: 0,  # app sem console
        AttachConsole=lambda pid: attached.append(pid) or 1,
    )
    monkeypatch.setattr(winconsole, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(winconsole.ctypes, "windll", SimpleNamespace(kernel32=kernel32), raising=False)
    winconsole.hide_console()
    (argv, kwargs), = fake_windows
    assert argv[:3] == ["cmd.exe", "/d", "/c"]
    _assert_hidden(kwargs)
    assert attached == [1]


def test_pty_spawn_reattaches_hidden_console_first():
    # O FreeConsole do pywinpty ao fechar um terminal desanexa o app do console oculto: sem reanexar,
    # o próximo AllocConsole do pywinpty piscaria uma janela.
    source = inspect.getsource(terminal.PtyTerminal._spawn_windows)
    assert source.index("winconsole.hide_console()") < source.index("PtyProcess.spawn(")


def test_helper_hides_its_own_console_on_windows(monkeypatch):
    from geppetto_app import helper

    called = []
    monkeypatch.setattr(winconsole, "hide_own_console", lambda: called.append(True))
    monkeypatch.setattr(helper, "sys", SimpleNamespace(platform="win32", argv=["h"], stderr=sys.stderr))
    assert helper.main(["?"]) == 2
    assert called == [True]


def test_console_helpers_are_noops_outside_windows(monkeypatch):
    monkeypatch.setattr(winconsole, "sys", SimpleNamespace(platform="darwin"))
    winconsole.hide_console()
    winconsole.hide_own_console()


# ------------------------------------------------------------------ varredura: nada fora do helper
_FORBIDDEN = {
    "subprocess": {"run", "Popen", "call", "check_call", "check_output", "getoutput", "getstatusoutput"},
    "asyncio": {"create_subprocess_exec", "create_subprocess_shell"},
    "os": {"system", "popen", "startfile", "execv", "execvp", "execve", "spawnv", "spawnl", "spawnve",
           "spawnvp", "posix_spawn", "posix_spawnp"},
}
# Exceções justificadas (arquivo relativo → motivo). O próprio helper é o único que chama o subprocess.
_ALLOWED = {
    "geppetto_app/proc.py": "helper central de subprocess oculto",
}


def _offenders(path: Path) -> list[str]:
    found = []
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module in _FORBIDDEN:
            names = {alias.name for alias in node.names} & _FORBIDDEN[node.module]
            found += [f"{path.name}:{node.lineno} from {node.module} import {n}" for n in sorted(names)]
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        func = node.func
        base = func.value
        # subprocess.run(...), asyncio.create_subprocess_exec(...), os.system(...) e agy.subprocess.run(...)
        name = base.id if isinstance(base, ast.Name) else base.attr if isinstance(base, ast.Attribute) else None
        if name in _FORBIDDEN and func.attr in _FORBIDDEN[name]:
            found.append(f"{path.name}:{node.lineno} {name}.{func.attr}(")
    return found


def test_no_raw_subprocess_outside_the_helper():
    files = sorted((ROOT / "geppetto_app").rglob("*.py")) + [ROOT / "core" / "worktree.py"]
    offenders = []
    for path in files:
        rel = path.relative_to(ROOT).as_posix()
        if rel in _ALLOWED:
            continue
        offenders += _offenders(path)
    assert not offenders, (
        "Processo criado fora de geppetto_app/proc.py (no Windows abriria uma janela de console): "
        + ", ".join(offenders)
    )


def test_scan_catches_raw_calls(tmp_path):
    bad = tmp_path / "bad.py"
    bad.write_text("import subprocess, os\nsubprocess.run(['x'])\nos.system('x')\n"
                   "from subprocess import Popen\n", encoding="utf-8")
    assert len(_offenders(bad)) == 3
