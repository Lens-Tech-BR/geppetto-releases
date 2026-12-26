"""
Job Objects do Windows (ctypes): nenhum processo aberto pelo app sobrevive a ele.

- `adopt_app()`: põe o próprio Geppetto.exe num job com KILL_ON_JOB_CLOSE. O handle fica aberto
  pela vida do processo; quando ele morre de qualquer jeito (fechar, crash, Gerenciador de
  Tarefas, instalador), o kernel fecha o handle e mata toda a árvore (OpenConsole, CLIs, netos).
- `Job`: job aninhado por terminal, para matar a árvore de um agente sem esperar o app sair.

Fora do Windows tudo é no-op. Falhas viram log, nunca derrubam o app.
"""

import logging
import subprocess
import sys
import threading

from .proc import run_hidden

log = logging.getLogger(__name__)

_KILL_ON_JOB_CLOSE = 0x2000
_BREAKAWAY_OK = 0x0800  # só saída explícita (CREATE_BREAKAWAY_FROM_JOB); não use SILENT_BREAKAWAY_OK
_EXTENDED_LIMIT_INFORMATION = 9
_PROCESS_SET_QUOTA, _PROCESS_TERMINATE = 0x0100, 0x0001

_app_job = None  # mantém o handle vivo (e não herdável) até o processo morrer

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.CreateJobObjectW.restype = wintypes.HANDLE
    _k32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    _k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    _k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.GetCurrentProcess.restype = wintypes.HANDLE

    class _IoCounters(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in (
            "r_ops", "w_ops", "o_ops", "r_bytes", "w_bytes", "o_bytes")]

    class _BasicLimits(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _BasicLimits), ("IoInfo", _IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]


class Job:
    """Job com KILL_ON_JOB_CLOSE. Aninha no job atual do processo (Windows 8+)."""

    def __init__(self, flags: int = _KILL_ON_JOB_CLOSE):
        self.handle = None
        # kill() (thread do asyncio) e o fim do _read_loop (thread do pty) podem fechar ao mesmo
        # tempo: sem lock, o mesmo handle seria fechado duas vezes (e o Windows pode tê-lo reusado).
        self._lock = threading.Lock()
        if sys.platform != "win32":
            return
        handle = _k32.CreateJobObjectW(None, None)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        info = _ExtendedLimits()
        info.BasicLimitInformation.LimitFlags = flags
        if not _k32.SetInformationJobObject(handle, _EXTENDED_LIMIT_INFORMATION, ctypes.byref(info), ctypes.sizeof(info)):
            err = ctypes.get_last_error()
            _k32.CloseHandle(handle)
            raise ctypes.WinError(err)
        self.handle = handle

    def assign(self, pid: int | None = None) -> bool:
        """Atribui o processo `pid` (ou o atual) ao job. False (com log) se não deu."""
        if not self.handle:
            return False
        proc = _k32.GetCurrentProcess() if pid is None else _k32.OpenProcess(
            _PROCESS_SET_QUOTA | _PROCESS_TERMINATE, False, pid)
        ok = bool(proc) and bool(_k32.AssignProcessToJobObject(self.handle, proc))
        err = ctypes.get_last_error()
        if proc and pid is not None:
            _k32.CloseHandle(proc)
        if not ok:
            log.warning("Job Object: não foi possível atribuir o pid %s (erro %s)", pid or "atual", err)
        return ok

    def terminate(self) -> None:
        with self._lock:
            if self.handle:
                _k32.TerminateJobObject(self.handle, 1)

    def close(self) -> None:
        """Fecha o handle; com KILL_ON_JOB_CLOSE, o que ainda estiver no job morre."""
        with self._lock:
            handle, self.handle = self.handle, None
            if handle:
                _k32.CloseHandle(handle)


def adopt_app() -> None:
    """Põe o processo atual num job que mata todos os descendentes quando ele morrer."""
    global _app_job
    if sys.platform != "win32" or _app_job:
        return
    try:
        job = Job(_KILL_ON_JOB_CLOSE | _BREAKAWAY_OK)
        if job.assign():
            _app_job = job
        else:
            job.close()
    except OSError as exc:
        log.warning("Job Object do app indisponível: %s", exc)


def kill_tree(pid: int) -> None:
    """Fallback quando o job não pôde ser atribuído: encerra a árvore pelo PID."""
    if sys.platform != "win32":
        return
    run_hidden(
        ["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True, timeout=15, stdin=subprocess.DEVNULL,
    )
