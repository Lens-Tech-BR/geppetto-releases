"""Ambiente dos CLIs fora do Windows (shell de login, PATH, locale): lógica pura, roda em qualquer SO."""

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from geppetto_app import paths, terminal  # noqa: E402


@pytest.fixture
def posix(monkeypatch):
    """Simula macOS: sem registro, ambiente do shell de login fixo."""
    monkeypatch.setattr(terminal, "IS_WINDOWS", False)
    monkeypatch.setattr(terminal, "_KNOWN_BIN_DIRS", ())
    monkeypatch.setattr(terminal, "_login_env", None)
    return monkeypatch


def test_env_dump_ignores_rc_noise_around_markers():
    raw = (b"Bem-vindo ao oh-my-zsh!\n\x1b[1mavisos\x1b[0m"
           b"__GEPPETTO_ENV__A=1\0MULTI=x\ny\0VAZIO=\0sem_igual\0EQ=a=b\0"
           b"__GEPPETTO_ENV__tchau do zlogout\n")
    assert terminal.parse_env_dump(raw) == {"A": "1", "MULTI": "x\ny", "VAZIO": "", "EQ": "a=b"}
    assert terminal.parse_env_dump(b"zsh: command not found: env") == {}
    assert terminal.parse_env_dump(b"__GEPPETTO_ENV__A=1") == {}  # sem o marcador final


def test_merge_path_dedupes_in_order():
    entries = ["/login/bin", "/usr/bin/", "", " /usr/bin ", "/bin", "/login/bin", "/"]
    assert terminal.merge_path(entries, fold_case=False) == ["/login/bin", "/usr/bin/", "/bin", "/"]
    assert terminal.merge_path(["/A", "/a"], fold_case=False) == ["/A", "/a"]
    assert terminal.merge_path([r"C:\Tools", "c:\\tools\\"], fold_case=True) == [r"C:\Tools"]


def test_fresh_path_posix_order_login_inherited_known(posix, tmp_path):
    known = tmp_path / "homebrew-bin"
    known.mkdir()
    posix.setattr(terminal, "_KNOWN_BIN_DIRS", (str(known), str(tmp_path / "nao-existe")))
    posix.setattr(terminal, "login_shell_env", lambda: {"PATH": "/Users/u/.local/bin:/usr/bin"})
    posix.setenv("PATH", "/usr/bin:/bin")
    assert terminal.fresh_path() == f"/Users/u/.local/bin:/usr/bin:/bin:{known}"


def test_build_env_posix_completes_from_login_shell(posix):
    login = {"PATH": "/nvm/bin", "NVM_DIR": "/nvm", "CLAUDE_CONFIG_DIR": "/rc", "PWD": "/rc-pwd",
             "SHLVL": "3", "HOME": "/outra-home"}
    posix.setattr(terminal, "login_shell_env", lambda: dict(login))
    posix.setenv("PATH", "/usr/bin")
    posix.setenv("HOME", "/home-herdada")
    posix.setenv("CLAUDECODE", "1")  # marcador de uma sessão Claude pai
    posix.setenv("CLAUDE_CONFIG_DIR", "/herdada")  # definida no rc: configuração do usuário
    for name in ("LANG", "LC_ALL", "LC_CTYPE", "NVM_DIR", "PWD", "SHLVL"):
        posix.delenv(name, raising=False)
    env = terminal.build_env({"EXTRA": "x"})
    assert "CLAUDECODE" not in env
    assert env["CLAUDE_CONFIG_DIR"] == "/herdada"  # herdado vence; só completa o que falta
    assert env["HOME"] == "/home-herdada"
    assert env["NVM_DIR"] == "/nvm"
    assert "PWD" not in env and "SHLVL" not in env  # voláteis do shell da sonda
    assert env["LANG"] == "en_US.UTF-8"
    assert env["PATH"].split(":")[:2] == ["/nvm/bin", "/usr/bin"]
    assert env["EXTRA"] == "x" and env["TERM"] == "xterm-256color"


def test_build_env_posix_keeps_existing_locale(posix):
    posix.setattr(terminal, "login_shell_env", dict)
    posix.delenv("LANG", raising=False)
    posix.setenv("LC_ALL", "pt_BR.UTF-8")
    assert "LANG" not in terminal.build_env({})


def test_login_shell_env_probe_is_cached_and_never_raises(posix):
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0, stdout=b"rc!__GEPPETTO_ENV__PATH=/x\0__GEPPETTO_ENV__")

    posix.setattr(terminal.subprocess, "run", fake_run)
    posix.setenv("SHELL", "/bin/bash")
    posix.setenv("CLAUDECODE", "1")
    assert terminal.login_shell_env() == {"PATH": "/x"}
    assert terminal.login_shell_env() == {"PATH": "/x"}
    assert len(calls) == 1  # uma sonda só
    argv, kwargs = calls[0]
    assert argv[:4] == ["/bin/bash", "-l", "-i", "-c"]
    assert kwargs["stdin"] == subprocess.DEVNULL and kwargs["timeout"] <= 10
    assert "CLAUDECODE" not in kwargs["env"]  # a sonda não herda marcadores da sessão pai

    def timeout(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, 10)

    posix.setattr(terminal, "_login_env", None)
    posix.setattr(terminal.subprocess, "run", timeout)
    assert terminal.login_shell_env() == {}


def test_login_shell_env_is_empty_on_windows(monkeypatch):
    monkeypatch.setattr(terminal, "IS_WINDOWS", True)
    assert terminal.login_shell_env() == {}


def test_helper_exe_name_matches_platform():
    expected = "geppetto-helper.exe" if sys.platform == "win32" else "geppetto-helper"
    assert paths.HELPER_EXE_NAME == expected
