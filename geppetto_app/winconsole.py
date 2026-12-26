"""Console oculto para o processo da janela (Windows, GUI sem console).

O pywinpty (winpty-rs) chama AllocConsole() + ShowWindow(SW_HIDE) a cada ConPTY aberto quando o
processo não tem console, e FreeConsole() ao fechar: uma janela pisca (ou abre o Windows Terminal,
se for o terminal padrão). Anexar o app a um console criado com CREATE_NO_WINDOW faz o AllocConsole
falhar sem efeito, e filhos sem flag herdam esse console invisível em vez de abrir um novo.

Como o FreeConsole() do pywinpty ao fechar um terminal pode desanexar o app desse console, o
`hide_console()` é idempotente e roda de novo antes de cada ConPTY (`terminal.PtyTerminal`): se o app
ficou sem console, ganha outro oculto — senão o próximo AllocConsole do pywinpty piscaria.
"""
from __future__ import annotations

import ctypes
import logging
import subprocess
import sys
import threading
import time

from .proc import popen_hidden

log = logging.getLogger(__name__)
_lock = threading.Lock()


def _attached_processes(kernel32, size: int = 1) -> int:
    """Quantos processos dividem o console deste processo (0 = sem console)."""
    return int(kernel32.GetConsoleProcessList((ctypes.c_uint32 * size)(), size))


def hide_console() -> None:
    """Garante que o processo da janela está anexado a um console sem janela (idempotente)."""
    if sys.platform != "win32":
        return
    kernel32 = ctypes.windll.kernel32
    with _lock:
        if _attached_processes(kernel32):
            return  # já tem console (o oculto, python.exe, testes): nada a fazer
        # Processo efêmero só para hospedar um console sem janela; o console sobrevive a ele porque o
        # app continua anexado. stdin em PIPE mantém o `pause` vivo até o AttachConsole.
        proc = popen_hidden(
            ["cmd.exe", "/d", "/c", "pause"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        attached = False
        try:
            for _ in range(50):  # o console do filho pode ainda não estar pronto logo após o CreateProcess
                if kernel32.AttachConsole(proc.pid):
                    attached = True
                    break
                time.sleep(0.02)
        finally:
            proc.kill()
            proc.wait()
        if not attached:
            log.warning("Não foi possível anexar o app a um console oculto: o ConPTY pode piscar uma janela")


def hide_own_console() -> None:
    """
    Para o auxiliar de console (`geppetto-helper.exe`): se o Windows criou um console só para ele —
    porque quem o lançou era GUI ou desacoplado (ex.: o host de MCP de um CLI) —, esconde a janela na
    hora, para ela não ficar aberta enquanto o servidor MCP vive. Num PTY/terminal compartilhado
    (statusLine do Claude Code no ConPTY, terminal do usuário) não faz nada.
    """
    if sys.platform != "win32":
        return
    try:
        kernel32 = ctypes.windll.kernel32
        user32 = ctypes.windll.user32
        if _attached_processes(kernel32, 2) != 1:
            return
        kernel32.GetConsoleWindow.restype = ctypes.c_void_p
        hwnd = kernel32.GetConsoleWindow()
        if hwnd and user32.IsWindowVisible(ctypes.c_void_p(hwnd)):
            user32.ShowWindow(ctypes.c_void_p(hwnd), 0)  # SW_HIDE
    except Exception:  # noqa: BLE001 - nunca derruba o auxiliar
        pass
