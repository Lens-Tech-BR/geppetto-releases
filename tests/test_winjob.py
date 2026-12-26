"""Job Objects (Windows): a árvore de processos de um agente e do app morre junto, sem sobras."""

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Job Objects são do Windows")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
# Neto com console próprio (como os filhos que os CLIs abrem com windowsHide): não morre com o
# Ctrl+C nem com o fechamento do pseudo-console, só com o job.
SPAWN_GRANDCHILD = (
    "import subprocess,sys;"
    "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(120)'],creationflags=0x08000000);"
)


def _wait_dead(pid: int, timeout: float = 10) -> bool:
    import ctypes

    k32 = ctypes.WinDLL("kernel32")
    k32.OpenProcess.restype = ctypes.c_void_p
    handle = k32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return True  # já não existe
    try:
        return k32.WaitForSingleObject(ctypes.c_void_p(handle), int(timeout * 1000)) == 0
    finally:
        k32.CloseHandle(ctypes.c_void_p(handle))


def _children(parent: int) -> dict[int, str]:
    """PID → executável dos filhos diretos de `parent` (CreateToolhelp32Snapshot)."""
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("pid", wintypes.DWORD),
            ("heap", ctypes.c_size_t), ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
            ("ppid", wintypes.DWORD), ("prio", ctypes.c_long), ("flags", wintypes.DWORD),
            ("exe", ctypes.c_wchar * 260),
        ]

    k32 = ctypes.WinDLL("kernel32")
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snap = k32.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
    entry = Entry(dwSize=ctypes.sizeof(Entry))
    found: dict[int, str] = {}
    ok = k32.Process32FirstW(wintypes.HANDLE(snap), ctypes.byref(entry))
    while ok:
        if entry.ppid == parent:
            found[entry.pid] = entry.exe
        ok = k32.Process32NextW(wintypes.HANDLE(snap), ctypes.byref(entry))
    k32.CloseHandle(wintypes.HANDLE(snap))
    return found


def _cleanup(*pids: int) -> None:
    """Só PIDs criados por este teste."""
    for pid in pids:
        if pid and not _wait_dead(pid, 0):
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True)


@pytest.mark.parametrize("how", ["terminate", "close"])
def test_terminal_job_kills_child_and_grandchild(how):
    from geppetto_app import winjob

    # O filho só cria o neto depois de atribuído ao job (espera uma linha no stdin).
    code = "import sys; sys.stdin.readline();" + SPAWN_GRANDCHILD + "print(p.pid, flush=True); input()"
    child = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    grandchild = 0
    try:
        job = winjob.Job()
        assert job.assign(child.pid)
        child.stdin.write("go\n")
        child.stdin.flush()
        grandchild = int(child.stdout.readline())
        assert not _wait_dead(grandchild, 0)
        if how == "terminate":
            job.terminate()
        job.close()
        assert _wait_dead(child.pid) and _wait_dead(grandchild)
    finally:
        _cleanup(child.pid, grandchild)


def test_app_job_kills_descendants_when_app_dies():
    code = (
        "from geppetto_app import winjob; winjob.adopt_app();" + SPAWN_GRANDCHILD
        + "print(p.pid, flush=True); import time; time.sleep(120)"
    )
    app = subprocess.Popen([sys.executable, "-c", code], cwd=ROOT, stdout=subprocess.PIPE, text=True)
    grandchild = 0
    try:
        grandchild = int(app.stdout.readline())
        assert not _wait_dead(grandchild, 0)
        app.kill()  # TerminateProcess: como um crash ou o Gerenciador de Tarefas
        assert _wait_dead(app.pid) and _wait_dead(grandchild)
    finally:
        _cleanup(app.pid, grandchild)


def test_pty_terminal_kill_leaves_no_process_behind(tmp_path):
    from geppetto_app.terminal import PtyTerminal

    pid_file = tmp_path / "grandchild.pid"
    code = SPAWN_GRANDCHILD + f"open(r'{pid_file}','w').write(str(p.pid)); import time; time.sleep(120)"
    before = _children(os.getpid())
    term = PtyTerminal(
        ["cmd.exe", "/d", "/c", sys.executable, "-c", code], str(tmp_path), dict(os.environ),
        24, 80, lambda _: None, lambda _: None,
    )
    grandchild = 0
    consoles = [pid for pid, exe in _children(os.getpid()).items()
                if pid not in before and exe.lower() == "openconsole.exe"]
    try:
        assert len(consoles) == 1
        deadline = time.time() + 20
        while not pid_file.exists() or not pid_file.read_text():
            assert time.time() < deadline, "o neto não subiu"
            time.sleep(0.1)
        grandchild = int(pid_file.read_text())
        term.kill()
        assert _wait_dead(term.pid) and _wait_dead(grandchild) and _wait_dead(consoles[0])
    finally:
        _cleanup(term.pid, grandchild, *consoles)
