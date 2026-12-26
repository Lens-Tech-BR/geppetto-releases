"""
Suíte de testes da Fase 2 (Worktrees) do geppetto-cli.
Implementada estritamente a partir da especificação em docs/MIGRATION.md (seção 2).

Cobertura:
1. Resolução de trilha (função pura resolve_tracks com DAG de 6+ tarefas 'text' e 'code').
2. Idempotência de remove_track (chamada duplicada não levanta exceção).
3. Ciclo de vida completo de worktree (create_track, escrita de arquivo, diff(), remove_track).
4. integrate() com duas branches tocando arquivos diferentes (merge limpo, sem conflito).
5. integrate() com duas branches tocando a mesma linha do mesmo arquivo (reporta conflito,
   mantém as branches vivas, NÃO aborta a run, e deixa o repositório original 100% intacto).
6. Caminho longo (>260 caracteres) no Windows e tratamento documentado em docs/FINDINGS.md.
"""

import asyncio
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.worktree import (
    create_track,
    diff,
    integrate,
    remove_track,
    resolve_tracks,
)

# ==============================================================================
# Helpers e Fixtures de Repositório Git Isolado
# ==============================================================================

async def _async_git(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess:
    """Executa comando Git assincronamente via thread pool para evitar bloqueio do loop."""
    return await asyncio.to_thread(
        subprocess.run,
        ["git"] + cmd,
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.fixture
def temp_git_repo(tmp_path: Path) -> Path:
    """
    Cria um repositório Git isolado e limpo em diretório temporário
    com branch inicial 'main' e commit base.
    """
    repo = tmp_path / "origin_repo"
    repo.mkdir(parents=True, exist_ok=True)

    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Geppetto Tester"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "geppetto@test.local"], cwd=repo, check=True)
    subprocess.run(["git", "config", "core.longpaths", "true"], cwd=repo, check=True)

    # Cria arquivo inicial na branch main
    initial_file = repo / "README.md"
    initial_file.write_text("# Repositorio Base Geppetto\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "commit inicial na main"], cwd=repo, check=True)

    return repo


# ==============================================================================
# 1. Resolução de Trilhas (Função Pura: resolve_tracks)
# ==============================================================================

def test_resolve_tracks_pure_function():
    """
    Requisito 1: A função pura resolve_tracks recebe o DAG e devolve {task_id: track}.
    
    Casos testados com DAG de 7 tarefas:
    - task 'text' (t1, t4) não recebe worktree (None / ausente do mapeamento).
    - task 'code' sem dependência 'code' (t2, t5) abre trilha nova nomeada após si mesma.
    - task 'code' com dependência 'code' única (t3) herda a trilha da dependência.
    - task 'code' que depende de duas trilhas 'code' diferentes (t6):
      NOTA SOBRE AMBIGUIDADE NA SPEC:
      docs/MIGRATION.md seção 2.1 diz: "kind: 'code' -> herda a trilha da primeira
      dependência code; se não houver, abre trilha nova."
      Portanto, t6 dependendo de t3 (trilha 't2') e t5 (trilha 't5') deve herdar estritamente
      da primeira dependência 'code' encontrada na lista depends_on, ou seja, trilha 't2'.
    - task 'code' dependendo de 'text' (t7): como a dependência é 'text', abre trilha nova 't7'.
    """
    dag = [
        {"id": "t1", "kind": "text", "depends_on": []},
        {"id": "t2", "kind": "code", "depends_on": ["t1"]},
        {"id": "t3", "kind": "code", "depends_on": ["t2"]},
        {"id": "t4", "kind": "text", "depends_on": ["t3"]},
        {"id": "t5", "kind": "code", "depends_on": []},
        {"id": "t6", "kind": "code", "depends_on": ["t3", "t5"]},
        {"id": "t7", "kind": "code", "depends_on": ["t4"]},
    ]

    tracks = resolve_tracks(dag)

    # Casos 'text': Não recebem trilha (retornam None e 'in tracks' é False)
    assert tracks["t1"] is None
    assert "t1" not in tracks
    assert tracks["t4"] is None
    assert "t4" not in tracks

    # Casos 'code' sem dependência 'code': abrem trilha nova
    assert tracks["t2"] == "t2"
    assert "t2" in tracks
    assert tracks["t5"] == "t5"
    assert "t5" in tracks

    # Caso 'code' com dependência 'code': herda a trilha
    assert tracks["t3"] == "t2"

    # Caso ambíguo com múltiplas dependências 'code': herda da primeira dependência 'code'
    assert tracks["t6"] == "t2"

    # Caso 'code' que depende apenas de 'text': não herda trilha, abre nova 't7'
    assert tracks["t7"] == "t7"


# ==============================================================================
# 2. Idempotência de remove_track
# ==============================================================================

@pytest.mark.asyncio
async def test_remove_track_idempotence(temp_git_repo: Path, tmp_path: Path):
    """
    Requisito 2: remove_track chamado duas vezes seguidas no mesmo caminho
    ou em caminho inexistente não levanta exceção.
    """
    run_id = "run_idem_test"
    wt_root = tmp_path / "custom_worktrees"

    # Cria worktree válido
    wt_path = await create_track(temp_git_repo, run_id, "track_idem", base_ref="main", root=wt_root)
    assert wt_path.exists()

    # Primeira remoção: deve remover com sucesso
    await remove_track(temp_git_repo, wt_path, keep_branch=True)
    assert not wt_path.exists()

    # Segunda remoção no mesmo caminho: deve ser no-op e não levantar exceção
    await remove_track(temp_git_repo, wt_path, keep_branch=True)

    # Terceira remoção em diretório arbitrário que nunca foi worktree
    fake_path = tmp_path / "never_existed_dir"
    await remove_track(temp_git_repo, fake_path, keep_branch=True)


# ==============================================================================
# 3. Ciclo de Vida: create_track, escrita, diff() e remove_track
# ==============================================================================

@pytest.mark.asyncio
async def test_worktree_lifecycle_create_write_diff_remove(temp_git_repo: Path, tmp_path: Path):
    """
    Requisito 3: Ciclo de vida completo do worktree fora da árvore do repositório:
    - create_track() cria o diretório e a branch geppetto/<run_id>/<track>
    - Novos arquivos e modificações são refletidos no diff() contra base_ref
    - remove_track() limpa o worktree sem corromper o repo original.
    """
    run_id = "run_lifecycle"
    wt_root = tmp_path / "lifecycle_wts"

    wt_path = await create_track(temp_git_repo, run_id, "backend", base_ref="main", root=wt_root)
    assert wt_path.exists()
    assert wt_path.is_dir()

    # Garante que está fora da árvore do repositório original
    assert not str(wt_path.resolve()).startswith(str(temp_git_repo.resolve()))

    # Escreve arquivo novo no worktree
    new_file = wt_path / "server.py"
    new_file.write_text("print('servidor rodando')\n", encoding="utf-8")

    # Modifica arquivo existente
    readme = wt_path / "README.md"
    readme.write_text("# Repositorio Base Geppetto\nAdicionado backend.\n", encoding="utf-8")

    # diff() deve capturar tanto o arquivo novo (untracked) quanto a modificação
    diff_output = await diff(wt_path, "main")
    assert "server.py" in diff_output
    assert "print('servidor rodando')" in diff_output
    assert "Adicionado backend" in diff_output

    # Limpeza do worktree
    await remove_track(temp_git_repo, wt_path, keep_branch=True)
    assert not wt_path.exists()


# ==============================================================================
# 4. integrate() com Duas Branches Tocando Arquivos Diferentes
# ==============================================================================

@pytest.mark.asyncio
async def test_integrate_clean_merge_different_files(temp_git_repo: Path, tmp_path: Path):
    """
    Requisito 4: integrate() com duas branches de trilha que alteram arquivos diferentes
    conclui com sucesso total (merge limpo, sem conflitos).
    """
    run_id = "run_clean_merge"
    wt_root = tmp_path / "clean_wts"

    # Cria Trilha 1 (branch geppetto/run_clean_merge/api)
    wt_api = await create_track(temp_git_repo, run_id, "api", base_ref="main", root=wt_root)
    (wt_api / "api.py").write_text("def get_data(): return [1, 2, 3]\n", encoding="utf-8")
    await _async_git(["add", "."], wt_api)
    await _async_git(["commit", "-m", "feat: adiciona api.py"], wt_api)

    # Cria Trilha 2 (branch geppetto/run_clean_merge/docs)
    wt_docs = await create_track(temp_git_repo, run_id, "docs", base_ref="main", root=wt_root)
    (wt_docs / "API_DOCS.md").write_text("# Documentacao da API\n", encoding="utf-8")
    await _async_git(["add", "."], wt_docs)
    await _async_git(["commit", "-m", "docs: adiciona API_DOCS.md"], wt_docs)

    branches_to_merge = [
        f"geppetto/{run_id}/api",
        f"geppetto/{run_id}/docs",
    ]

    report = await integrate(temp_git_repo, branches_to_merge)

    assert report.success is True
    assert report.ok is True
    assert len(report.conflicts) == 0
    assert len(report.errors) == 0
    assert report.merged_branches == branches_to_merge

    # Verifica que ambos os arquivos existem agora no repositório original
    assert (temp_git_repo / "api.py").exists()
    assert (temp_git_repo / "API_DOCS.md").exists()

    # Limpa worktrees
    await remove_track(temp_git_repo, wt_api)
    await remove_track(temp_git_repo, wt_docs)


# ==============================================================================
# 5. integrate() com Conflito na Mesma Linha do Mesmo Arquivo
# ==============================================================================

@pytest.mark.asyncio
async def test_integrate_conflict_handling_leaves_repo_clean(temp_git_repo: Path, tmp_path: Path):
    """
    Requisito 5: integrate() com duas branches que alteram a MESMA linha do MESMO arquivo:
    - Reporta conflito no IntegrationReport
    - Marca a branch conflitante em report.conflicts e lista o arquivo
    - NÃO aborta a execução do orquestrador
    - CRÍTICO: O repositório original fica 100% limpo e intacto (merge abortado,
      git status vazio, sem arquivos com marcadores <<<<<<< HEAD).
    """
    run_id = "run_conflict_test"
    wt_root = tmp_path / "conflict_wts"

    # Prepara um arquivo base compartilhado na main
    shared_file = temp_git_repo / "shared_config.py"
    shared_file.write_text("DATABASE_URL = 'sqlite:///local.db'\n", encoding="utf-8")
    await _async_git(["add", "."], temp_git_repo)
    await _async_git(["commit", "-m", "base: cria shared_config.py"], temp_git_repo)

    # Trilha A: Altera a linha para postgres
    wt_a = await create_track(temp_git_repo, run_id, "track_pg", base_ref="main", root=wt_root)
    (wt_a / "shared_config.py").write_text("DATABASE_URL = 'postgresql://pg:5432/db'\n", encoding="utf-8")
    await _async_git(["add", "."], wt_a)
    await _async_git(["commit", "-m", "feat: muda para postgres"], wt_a)

    # Trilha B: Altera a mesma linha para mysql
    wt_b = await create_track(temp_git_repo, run_id, "track_my", base_ref="main", root=wt_root)
    (wt_b / "shared_config.py").write_text("DATABASE_URL = 'mysql://my:3306/db'\n", encoding="utf-8")
    await _async_git(["add", "."], wt_b)
    await _async_git(["commit", "-m", "feat: muda para mysql"], wt_b)

    branch_a = f"geppetto/{run_id}/track_pg"
    branch_b = f"geppetto/{run_id}/track_my"

    report = await integrate(temp_git_repo, [branch_a, branch_b])

    # 1. Integração geral reporta que houve conflito
    assert report.success is False
    assert not report.ok

    # 2. Primeira branch foi integrada com sucesso
    assert branch_a in report.merged_branches

    # 3. Segunda branch entrou em conflito e foi mantida viva
    assert branch_b in report.conflicts
    assert "shared_config.py" in report.conflict_files[branch_b]

    # 4. VERIFICAÇÃO CRÍTICA DO REPOSITÓRIO ORIGINAL:
    # O repo deve estar totalmente limpo, sem resquícios de merge inacabado
    status_proc = await _async_git(["status", "--porcelain"], temp_git_repo)
    assert status_proc.stdout.strip() == "", (
        f"Repositório original deveria estar limpo, mas git status reportou:\n{status_proc.stdout}"
    )

    # Não deve existir .git/MERGE_HEAD residual
    assert not (temp_git_repo / ".git" / "MERGE_HEAD").exists()

    # O arquivo no repo deve conter a alteração da branch que passou (track_pg),
    # e NUNCA marcadores de conflito '<<<<<<<'
    current_content = (temp_git_repo / "shared_config.py").read_text(encoding="utf-8")
    assert "<<<<<<" not in current_content
    assert "postgresql://pg:5432/db" in current_content

    # Limpa worktrees
    await remove_track(temp_git_repo, wt_a)
    await remove_track(temp_git_repo, wt_b)


# ==============================================================================
# 6. Caminho Longo (> 260 caracteres) no Windows
# ==============================================================================

@pytest.mark.asyncio
async def test_long_path_handling(temp_git_repo: Path, tmp_path: Path):
    """
    Requisito 6: Criação de worktree cujo caminho completo ultrapassa 260 caracteres.
    
    Conforme detalhado no relatório empírico docs/FINDINGS.md:
    No Windows, o comando 'git worktree add' possui limites de buffer interno na API
    em C para a estrutura '$GIT_DIR/worktrees/<name>', levantando 'fatal: $GIT_DIR too big'
    quando a branch/trilha excede esses limites.
    
    Este teste valida a detecção e reporte desse limite sem crash descontrolado do Python.
    """
    run_id = "run_long_path_test"
    long_track = "subtrack_" + ("segment_" * 25)  # Gera mais de 200 caracteres de nome de trilha

    wt_root = tmp_path / "long_wts"
    projected_path = wt_root / run_id / long_track
    assert len(str(projected_path)) > 260, f"Caminho projetado ({len(str(projected_path))}) deveria exceder 260 chars"

    if os.name == "nt":
        # No Windows, Git falha com 'fatal: $GIT_DIR too big' (código 128)
        # O teste valida que create_track captura e levanta RuntimeError descritivo
        with pytest.raises(RuntimeError) as exc_info:
            await create_track(temp_git_repo, run_id, long_track, base_ref="main", root=wt_root)

        error_message = str(exc_info.value).lower()
        assert "git" in error_message or "too big" in error_message or "falha ao criar worktree" in error_message
    else:
        # Em Linux/macOS, caminhos longos são suportados nativamente
        wt_path = await create_track(temp_git_repo, run_id, long_track, base_ref="main", root=wt_root)
        assert wt_path.exists()
        await remove_track(temp_git_repo, wt_path)


# ==============================================================================
# 7. Sem janela de console: o app desktop é GUI sem console
# ==============================================================================

async def test_run_git_no_console_window(monkeypatch, tmp_path: Path):
    """_run_git passa CREATE_NO_WINDOW no Windows (sem ele, cada git piscaria uma janela)."""
    from core import worktree

    seen = {}

    class _Proc:
        returncode = 0

        async def communicate(self):
            return b"ok", b""

    async def fake_exec(*args, **kwargs):
        seen.update(kwargs)
        return _Proc()

    monkeypatch.setattr(worktree.asyncio, "create_subprocess_exec", fake_exec)
    await worktree._run_git(["--version"], cwd=tmp_path)
    if sys.platform == "win32":
        assert seen["creationflags"] & subprocess.CREATE_NO_WINDOW
        assert seen["startupinfo"].wShowWindow == 0  # SW_HIDE
    else:
        assert "creationflags" not in seen and "startupinfo" not in seen  # idêntico ao subprocess puro

    # Windows simulado: o git recebe as flags de ocultação do helper central.
    from geppetto_app import proc

    seen.clear()
    monkeypatch.setattr(proc, "is_windows", lambda: True)
    await worktree._run_git(["--version"], cwd=tmp_path)
    assert seen["creationflags"] & proc.CREATE_NO_WINDOW
    assert seen["startupinfo"].dwFlags & proc.STARTF_USESHOWWINDOW
    assert seen["startupinfo"].wShowWindow == proc.SW_HIDE
