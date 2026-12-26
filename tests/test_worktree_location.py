"""
Localização dos worktrees isolados: tudo do Geppetto dentro do projeto, em `<repo>/.geppetto/`.

Cobre:
1. create_track no padrão `<repo>/.geppetto/worktrees/<run>/<track>` (repo git temporário).
2. `git status --porcelain` do repo principal e do próprio worktree ficam limpos com `.geppetto/`
   em `info/exclude` (o que `ensure_git_exclude` garante antes de criar o worktree).
3. `_get_worktree_root`: padrão dentro do repo, sem ler config.yaml de pasta-pai; config do próprio
   repo honrado; `root` explícito não lê config.yaml.
4. `cleanup_scratch_dir` não apaga `.geppetto/` enquanto `worktrees/` tiver worktree.
"""

import asyncio
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.worktree import _get_worktree_root, create_track
from geppetto_app.scratch import cleanup_scratch_dir, ensure_git_exclude, ensure_scratch_dir


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def _init_repo(tmp_path: Path) -> Path:
    """Repo git em `tmp_path/projeto`, com branch main e um commit base."""
    repo = tmp_path / "projeto"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Geppetto Tester")
    _git(repo, "config", "user.email", "geppetto@test.local")
    (repo / "README.md").write_text("base\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "init")
    return repo


def test_create_track_sem_root_usa_geppetto_worktrees_dentro_do_projeto(tmp_path):
    repo = _init_repo(tmp_path)
    # config.yaml de pasta-pai com outro root: não pode mais ser lido.
    (tmp_path / "config.yaml").write_text('worktree:\n  root: "../fora-do-projeto"\n', encoding="utf-8")

    path = asyncio.run(create_track(repo, run_id="ws1", track="ag_1", base_ref="main"))

    assert path == (repo / ".geppetto" / "worktrees" / "ws1" / "ag_1").resolve()
    assert (path / "README.md").is_file()
    assert "geppetto/ws1/ag_1" in _git(repo, "branch", "--list", "geppetto/ws1/ag_1")
    assert not (tmp_path / "fora-do-projeto").exists()
    assert not (tmp_path / ".geppetto-worktrees").exists()


def test_git_status_do_projeto_e_do_worktree_ficam_limpos(tmp_path):
    repo = _init_repo(tmp_path)
    ensure_git_exclude(repo)  # o que o manager faz antes de criar o worktree
    root = repo / ".geppetto" / "worktrees"

    path = asyncio.run(create_track(repo, run_id="ws1", track="ag_1", base_ref="main", root=root))
    scratch = ensure_scratch_dir(path, "ag_1")
    (scratch / "rascunho.txt").write_text("temp", encoding="utf-8")

    assert _git(repo, "status", "--porcelain") == ""
    assert _git(path, "status", "--porcelain") == ""


def test_sem_exclude_o_git_do_projeto_lista_a_pasta_geppetto(tmp_path):
    # Premissa do exclude: sem `/.geppetto/` em info/exclude, o worktree aninhado aparece como não rastreado.
    repo = _init_repo(tmp_path)
    asyncio.run(create_track(repo, run_id="ws1", track="ag_1", base_ref="main", root=repo / ".geppetto" / "worktrees"))

    assert "?? .geppetto/" in _git(repo, "status", "--porcelain")


def test_get_worktree_root_padrao_fica_no_repo_e_ignora_config_de_pasta_pai(tmp_path):
    repo = _init_repo(tmp_path)
    (tmp_path / "config.yaml").write_text('worktree:\n  root: "../qualquer"\n', encoding="utf-8")

    assert _get_worktree_root(repo) == (repo / ".geppetto" / "worktrees").resolve()


def test_get_worktree_root_honra_config_yaml_do_proprio_repo(tmp_path):
    repo = _init_repo(tmp_path)
    (repo / "config.yaml").write_text('worktree:\n  root: ".meu/wt"\n', encoding="utf-8")

    assert _get_worktree_root(repo) == (repo / ".meu" / "wt").resolve()


def test_get_worktree_root_com_root_explicito_nao_le_config_yaml(tmp_path):
    repo = _init_repo(tmp_path)
    (repo / "config.yaml").write_text('worktree:\n  root: "../lixo"\n', encoding="utf-8")
    explicit = tmp_path / "explicito"

    assert _get_worktree_root(repo, explicit) == explicit


def test_cleanup_scratch_mantem_geppetto_enquanto_houver_worktree(tmp_path):
    repo = _init_repo(tmp_path)
    ensure_git_exclude(repo)
    scratch = ensure_scratch_dir(repo, "ag_1")
    wt = asyncio.run(create_track(repo, run_id="ws1", track="ag_2", base_ref="main", root=repo / ".geppetto" / "worktrees"))

    cleanup_scratch_dir(repo, "ag_1")

    assert not scratch.exists()
    assert (repo / ".geppetto").is_dir()  # worktrees/ ainda tem conteúdo: não remove .geppetto
    assert (wt / "README.md").is_file()
