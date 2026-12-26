"""Operações de sistema de arquivos com permissões restritas ao usuário (0600/0700 em POSIX)."""

import os
import sys
import tempfile
from pathlib import Path


def ensure_private_dir(path: Path) -> Path:
    """Garante que o diretório existe e, em POSIX, tem permissão 0700. No Windows é no-op de chmod."""
    path.mkdir(parents=True, exist_ok=True)
    if sys.platform != "win32":
        os.chmod(path, 0o700)
    return path


def write_private_text(path: Path, text: str) -> None:
    """Gravação atômica em UTF-8 com permissão 0600 em POSIX (no Windows mantém ACL padrão)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp = Path(tmp_name)
    fd_owned = False
    try:
        if sys.platform != "win32":
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fd_owned = True
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        if not fd_owned:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def chmod_private(path: Path) -> None:
    """Aplica permissão 0600 em POSIX se o arquivo existir; no-op no Windows."""
    if sys.platform == "win32":
        return
    try:
        os.chmod(path, 0o600)
    except FileNotFoundError:
        pass


def write_private_bytes(path: Path, data: bytes) -> None:
    """Gravação atômica de bytes com permissão 0600 em POSIX (no Windows mantém ACL padrão)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp = Path(tmp_name)
    fd_owned = False
    try:
        if sys.platform != "win32":
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fd_owned = True
            fh.write(data)
        os.replace(tmp, path)
    except BaseException:
        if not fd_owned:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
