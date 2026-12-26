"""
Gerenciamento da pasta de rascunho dos executores dentro do projeto ou worktree.

Cada executor ganha uma pasta de rascunho em `<cwd>/.geppetto/tmp/<agent_id>/`.
Se `cwd` estiver num repositório git (inclusive worktrees), `/.geppetto/` é incluído
em `<git-common-dir>/info/exclude` de forma idempotente, sem tocar no `.gitignore`.
Ao encerrar o executor (exit, kill, remoção ou encerramento da sessão), sua pasta
é apagada e as pastas-pai `.geppetto/tmp` e `.geppetto` são removidas se ficarem vazias.
"""

from pathlib import Path
import shutil
import subprocess

from .proc import run_hidden

EXCLUDE_ENTRY = "/.geppetto/"


def scratch_relpath(agent_id: str) -> str:
    """Caminho relativo da pasta de rascunho do agente (usado nos prompts)."""
    return f".geppetto/tmp/{agent_id}"


def scratch_dir(cwd: str | Path, agent_id: str) -> Path:
    """Caminho absoluto da pasta de rascunho do agente."""
    return Path(cwd) / ".geppetto" / "tmp" / agent_id


def ensure_git_exclude(cwd: str | Path) -> None:
    """Garante de forma idempotente que /.geppetto/ está no info/exclude do repositório git."""
    try:
        proc = run_hidden(
            ["git", "rev-parse", "--git-common-dir"],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except (FileNotFoundError, OSError):
        return

    if proc.returncode != 0:
        return

    common = proc.stdout.strip()
    if not common:
        return

    common_dir = Path(common)
    if not common_dir.is_absolute():
        common_dir = (Path(cwd) / common_dir).resolve()

    exclude_file = common_dir / "info" / "exclude"
    exclude_file.parent.mkdir(parents=True, exist_ok=True)

    existing = ""
    if exclude_file.is_file():
        existing = exclude_file.read_text(encoding="utf-8")
        lines = [line.strip() for line in existing.splitlines()]
        if EXCLUDE_ENTRY in lines or EXCLUDE_ENTRY.rstrip("/") in lines:
            return

    prefix = "\n" if existing and not existing.endswith("\n") else ""
    with exclude_file.open("a", encoding="utf-8") as f:
        f.write(f"{prefix}{EXCLUDE_ENTRY}\n")


def ensure_scratch_dir(cwd: str | Path, agent_id: str) -> Path:
    """Cria a pasta de rascunho do executor e garante a exclusão no git se aplicável."""
    path = scratch_dir(cwd, agent_id)
    path.mkdir(parents=True, exist_ok=True)
    ensure_git_exclude(cwd)
    return path


def cleanup_scratch_dir(cwd: str | Path, agent_id: str) -> None:
    """
    Remove a pasta de rascunho do agente.
    Em seguida, remove .geppetto/tmp e .geppetto se ficarem vazias.
    Nunca apaga nada fora da pasta do próprio agente.
    """
    cwd_path = Path(cwd)
    agent_dir = cwd_path / ".geppetto" / "tmp" / agent_id
    if agent_dir.is_dir():
        shutil.rmtree(agent_dir, ignore_errors=True)

    tmp_dir = cwd_path / ".geppetto" / "tmp"
    try:
        if tmp_dir.is_dir() and not any(tmp_dir.iterdir()):
            tmp_dir.rmdir()
    except OSError:
        pass

    geppetto_dir = cwd_path / ".geppetto"
    try:
        if geppetto_dir.is_dir() and not any(geppetto_dir.iterdir()):
            geppetto_dir.rmdir()
    except OSError:
        pass
