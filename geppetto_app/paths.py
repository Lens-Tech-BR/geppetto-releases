"""
Caminhos de runtime do app e resolução do executável auxiliar (MCP + statusline).

Em desenvolvimento o auxiliar é `python -m geppetto_app.helper`; empacotado pelo PyInstaller ele
fica ao lado do executável principal: `geppetto-helper.exe` junto do `Geppetto.exe` no Windows,
`geppetto-helper` em `Geppetto.app/Contents/MacOS/` no macOS. O auxiliar é um executável de console
separado porque o executável da janela é `--windowed` e não tem stdio confiável para o MCP.
"""

import os
import shlex
import subprocess
import sys
from pathlib import Path

from .secure_fs import ensure_private_dir

HELPER_EXE_NAME = "geppetto-helper.exe" if sys.platform == "win32" else "geppetto-helper"


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def home_dir() -> Path:
    """Diretório de estado do usuário (~/.geppetto), sobrescrevível por GEPPETTO_HOME."""
    override = os.environ.get("GEPPETTO_HOME")
    base = Path(override) if override else Path.home() / ".geppetto"
    ensure_private_dir(base)
    # resolve() expande nomes curtos 8.3 (GUILHE~1): o Claude compara --add-dir pelo caminho longo.
    return base.resolve()


def sessions_dir() -> Path:
    return ensure_private_dir(home_dir() / "sessions")


def repo_root() -> Path:
    """Raiz do código-fonte em desenvolvimento (pai do pacote)."""
    return Path(__file__).resolve().parent.parent


def ui_dist_dir() -> Path:
    """Build estático da interface (ui/dist). Empacotado, fica em sys._MEIPASS/ui."""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "ui"
    return repo_root() / "ui" / "dist"


def helper_argv() -> list[str]:
    """argv que executa o auxiliar, sem shell."""
    if is_frozen():
        return [str(Path(sys.executable).with_name(HELPER_EXE_NAME))]
    return [sys.executable, "-m", "geppetto_app.helper"]


def helper_env() -> dict[str, str]:
    """Variáveis necessárias para o auxiliar achar o pacote em modo de desenvolvimento."""
    if is_frozen():
        return {}
    existing = os.environ.get("PYTHONPATH", "")
    root = str(repo_root())
    return {"PYTHONPATH": root + (os.pathsep + existing if existing else "")}


def helper_shell_command(*args: str) -> str:
    """
    Linha de comando do auxiliar para campos que o Claude Code executa via shell (statusLine).
    POSIX: shlex.quote, para que espaço, `$`, aspas e `&` no caminho continuem literais no /bin/sh.
    Windows: subprocess.list2cmdline, só a regra de aspas do argv (nada é executado aqui).
    Barras normais continuam nos caminhos.
    """
    parts = [p.replace("\\", "/") for p in helper_argv()] + list(args)
    if os.name == "nt":
        return subprocess.list2cmdline(parts)
    return " ".join(shlex.quote(p) for p in parts)
