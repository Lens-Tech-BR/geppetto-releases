"""PTY POSIX (ptyprocess) do macOS/Linux: saída, entrada, resize e kill do grupo inteiro."""

import os
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="PTY POSIX (macOS/Linux)")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from geppetto_app.terminal import PtyTerminal  # noqa: E402


def _until(cond, timeout: float = 10) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if cond():
            return True
        time.sleep(0.05)
    return False


def _spawn(tmp_path, code: str):
    script = tmp_path / "child.py"
    script.write_text(code, encoding="utf-8")
    out: list[str] = []
    exits: list[int | None] = []
    term = PtyTerminal([sys.executable, str(script)], str(tmp_path), dict(os.environ), 24, 80,
                       out.append, exits.append)
    return term, out, exits


def test_output_input_echo_and_exit_code(tmp_path):
    term, out, exits = _spawn(tmp_path, "print('pronto', flush=True)\nprint('eco:' + input(), flush=True)\n")
    try:
        assert _until(lambda: "pronto" in "".join(out))
        term.write("olá\r")
        assert _until(lambda: "eco:olá" in "".join(out)), "".join(out)
        assert _until(lambda: exits == [0])
    finally:
        term.kill()


def test_resize_reaches_the_child(tmp_path):
    code = "import os\ninput()\nsz = os.get_terminal_size(0)\nprint(f'tam={sz.columns}x{sz.lines}', flush=True)\n"
    term, out, exits = _spawn(tmp_path, code)
    try:
        term.resize(40, 120)
        term.write("\r")
        assert _until(lambda: "tam=120x40" in "".join(out)), "".join(out)
    finally:
        term.kill()


def test_invalid_utf8_does_not_kill_the_reader(tmp_path):
    code = "import sys\nsys.stdout.buffer.write(b'\\xff\\xfe depois\\n'); sys.stdout.flush()\n"
    term, out, exits = _spawn(tmp_path, code)
    assert _until(lambda: "depois" in "".join(out)), "".join(out)
    assert "�" in "".join(out)
    assert _until(lambda: exits == [0])


def test_kill_takes_the_grandchild_too(tmp_path):
    code = (
        "import subprocess, time\n"
        "p = subprocess.Popen(['sleep', '60'])\n"
        "print(f'neto={p.pid}=', flush=True)\n"
        "time.sleep(60)\n"
    )
    term, out, exits = _spawn(tmp_path, code)
    assert _until(lambda: "=" in "".join(out).partition("neto=")[2]), "".join(out)
    grandchild = int("".join(out).partition("neto=")[2].split("=")[0])
    started = time.time()
    term.kill()
    assert time.time() - started < 0.5  # kill() não bloqueia o loop asyncio

    def group_gone() -> bool:
        try:
            os.killpg(term.pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:  # macOS: grupo só com zumbis (já morto, ainda não colhido) dá EPERM
            return True
        return False

    def gone(pid: int) -> bool:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        return False

    assert _until(group_gone), "grupo do CLI sobreviveu ao kill()"
    assert _until(lambda: gone(grandchild)), "neto sobreviveu ao kill()"
    assert _until(lambda: exits == [None])  # morto por sinal: sem código de saída
