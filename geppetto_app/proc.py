"""
Subprocessos sem janela (Windows) — o ÚNICO lugar do app que chama `subprocess.run/Popen`.

O `Geppetto.exe` é GUI sem console: um filho de console criado sem flag abre uma janela que pisca.
Todo processo que o app cria passa por aqui e recebe, no Windows:

- `creationflags |= CREATE_NO_WINDOW`: o filho ganha um console *sem janela*, que os netos de console
  (node dos shims `.cmd`, git, agy…) herdam — também sem janela;
- `startupinfo` com `STARTF_USESHOWWINDOW` + `SW_HIDE`: cobre o que ignora o CREATE_NO_WINDOW (filho
  GUI, ou `.cmd`/`.bat` que o CreateProcess embrulha num cmd.exe) e a primeira janela que o filho abrir.

Fora do Windows, `hidden_kwargs()` é `{}` e as chamadas ficam idênticas ao `subprocess` puro.

Limite: nenhuma flag se propaga a um neto que o filho cria com CREATE_NEW_CONSOLE/DETACHED_PROCESS ou
a partir de um processo GUI/desacoplado (ex.: um daemon do próprio CLI). Isso foge do controle do app;
o auxiliar de console se esconde sozinho nesses casos (`winconsole.hide_own_console`).
"""

from __future__ import annotations

import subprocess
import sys
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import asyncio

# Valores do Win32, para que o código e os testes funcionem fora do Windows (onde o módulo
# `subprocess` não define essas constantes).
CREATE_NO_WINDOW = 0x08000000
STARTF_USESHOWWINDOW = 0x00000001
SW_HIDE = 0


class _StartupInfo:
    """Substituto de `subprocess.STARTUPINFO` quando o Windows é simulado nos testes (macOS/Linux)."""

    def __init__(self) -> None:
        self.dwFlags = 0
        self.wShowWindow = 0


def is_windows() -> bool:
    return sys.platform == "win32"


def hidden_kwargs(creationflags: int = 0, startupinfo: Any = None) -> dict[str, Any]:
    """Argumentos extras de ocultação para `subprocess`/`asyncio` (vazio fora do Windows)."""
    if not is_windows():
        out: dict[str, Any] = {}
        if creationflags:
            out["creationflags"] = creationflags
        if startupinfo is not None:
            out["startupinfo"] = startupinfo
        return out
    if startupinfo is None:
        startupinfo = getattr(subprocess, "STARTUPINFO", _StartupInfo)()
    startupinfo.dwFlags |= STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = SW_HIDE
    return {"creationflags": creationflags | CREATE_NO_WINDOW, "startupinfo": startupinfo}


def _merge(kwargs: dict[str, Any]) -> dict[str, Any]:
    flags = kwargs.pop("creationflags", 0) or 0
    info = kwargs.pop("startupinfo", None)
    return {**kwargs, **hidden_kwargs(flags, info)}


def run_hidden(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
    """`subprocess.run` sem janela de console no Windows."""
    return subprocess.run(argv, **_merge(kwargs))


def popen_hidden(argv: list[str], **kwargs: Any) -> subprocess.Popen:
    """`subprocess.Popen` sem janela de console no Windows."""
    return subprocess.Popen(argv, **_merge(kwargs))


async def exec_hidden(program: str, *args: str, **kwargs: Any) -> asyncio.subprocess.Process:
    """`asyncio.create_subprocess_exec` sem janela de console no Windows."""
    import asyncio  # tardio: o auxiliar (statusLine) importa este módulo e precisa abrir rápido

    return await asyncio.create_subprocess_exec(program, *args, **_merge(kwargs))


def shim_argv(path: str, args: list[str]) -> list[str]:
    """
    argv para executar `path`: shims `.cmd`/`.bat` (npm) passam explicitamente por `cmd.exe /d /c`,
    que recebe o CREATE_NO_WINDOW e repassa o console oculto ao node. Executáveis reais vão direto.
    """
    if path.lower().endswith((".cmd", ".bat")):
        # O @ impede /s /c de remover as aspas do executável com espaços (inclusive no pywinpty).
        return ["cmd.exe", "/d", "/s", "/c", "@", path, *args]
    return [path, *args]
