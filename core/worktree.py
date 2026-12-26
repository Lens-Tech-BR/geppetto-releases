"""
Módulo de gerenciamento e ciclo de vida de Git Worktrees por trilha de tarefas.
Implementa a Fase 2 (Worktrees) do docs/MIGRATION.md.

Garante isolamento entre agentes com execução paralela segura, merge sequencial
com detecção e reporte de conflitos (sem corromper o repositório original) e
proteções específicas para o ambiente Windows (core.longpaths, handles abertos e idempotência).
"""

import asyncio
from dataclasses import dataclass, field
import logging
from pathlib import Path
import shutil
import subprocess
from typing import Any, Dict, List, Optional, Set
import yaml

from geppetto_app.proc import exec_hidden

logger = logging.getLogger("geppetto.worktree")


class TrackDict(dict):
    """
    Dicionário especializado para resolução de trilhas.
    Trata tarefas 'text' de forma que:
    - tracks['task_text'] retorna None sem levantar KeyError.
    - 'task_text' in tracks retorna False (pois não recebe worktree).
    - 'task_text' not in tracks retorna True.
    - Comparações de igualdade (==) funcionam tanto contra dicts que omitem
      tarefas 'text' quanto contra dicts que associam 'text' explicitamente a None.
    """

    def __getitem__(self, key: str) -> Optional[str]:
        return super().get(key, None)

    def __contains__(self, key: object) -> bool:
        val = super().get(str(key), None)
        return val is not None

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, dict):
            return False
        clean_self = {k: v for k, v in self.items() if v is not None}
        clean_other = {k: v for k, v in other.items() if v is not None}
        if clean_self == clean_other:
            return True
        return super().__eq__(other)


@dataclass
class IntegrationReport:
    """
    Relatório consolidado do processo de integração sequencial de branches.
    """
    success: bool
    merged_branches: List[str] = field(default_factory=list)
    conflicts: List[str] = field(default_factory=list)
    conflict_files: Dict[str, List[str]] = field(default_factory=dict)
    errors: List[str] = field(default_factory=list)
    details: Dict[str, Any] = field(default_factory=dict)

    @property
    def conflict_branches(self) -> List[str]:
        """Alias para compatibilidade."""
        return self.conflicts

    @property
    def ok(self) -> bool:
        """Indica se a integração ocorreu sem conflitos ou erros."""
        return self.success and not self.conflicts and not self.errors

    def __bool__(self) -> bool:
        return self.ok

    def __getitem__(self, item: str) -> Any:
        return getattr(self, item)


def resolve_tracks(tasks: List[Dict[str, Any]]) -> TrackDict:
    """
    Função pura que recebe o DAG de tarefas e devolve o mapeamento {task_id: track}.
    Regra:
    - Tarefas com kind 'text' não recebem worktree (mapeadas para None).
    - Tarefas com kind 'code' herdam a trilha da primeira dependência 'code';
      se não houver dependência 'code', abrem uma trilha nova nomeada com o próprio task_id.
    - Se depender de duas trilhas 'code' diferentes, herda estritamente da primeira dependência 'code'.
    """
    task_by_id = {str(t["id"]): t for t in tasks}

    # Ordenação topológica para garantir que dependências sejam resolvidas antes
    visited: Set[str] = set()
    ordered_tasks: List[Dict[str, Any]] = []

    def visit(tid: str, path: Set[str]) -> None:
        if tid in path:
            return  # Ciclo detectado, evita loop infinito
        if tid not in visited:
            path.add(tid)
            t = task_by_id.get(tid)
            if t:
                for dep in t.get("depends_on", []):
                    if str(dep) in task_by_id:
                        visit(str(dep), path)
            visited.add(tid)
            path.remove(tid)
            if t:
                ordered_tasks.append(t)

    for t in tasks:
        tid = str(t["id"])
        if tid not in visited:
            visit(tid, set())

    for t in tasks:
        if t not in ordered_tasks:
            ordered_tasks.append(t)

    result = TrackDict()

    for task in ordered_tasks:
        tid = str(task["id"])
        kind = str(task.get("kind", "text")).lower()

        if kind != "code":
            result[tid] = None
            continue

        inherited_track = None
        for dep_id in task.get("depends_on", []):
            dep_id_str = str(dep_id)
            dep_task = task_by_id.get(dep_id_str)
            if dep_task and str(dep_task.get("kind", "")).lower() == "code":
                inherited_track = result.get(dep_id_str)
                if inherited_track:
                    break

        if inherited_track:
            result[tid] = inherited_track
        else:
            result[tid] = tid

    return result


# Aliases para a função pura de resolução de trilhas
resolve_dag_tracks = resolve_tracks
get_tracks = resolve_tracks


def _git_name(value: str, what: str) -> str:
    """
    Recusa nome de trilha, branch ou ref que o git leria como opção (ex.: `--upload-pack=x`).
    Valor vazio ou iniciado por '-' levanta ValueError antes de qualquer chamada ao git.
    """
    text = str(value)
    if not text or text.startswith("-"):
        raise ValueError(f"{what} recusado para o git: {value!r} (não pode ser vazio nem começar com '-')")
    return text


def _get_worktree_root(repo: Path, override_root: Optional[Path | str] = None) -> Path:
    """
    Determina o diretório raiz para criação dos worktrees.
    Prioridade: override_root -> '<repo>/config.yaml' ('worktree.root') -> fallback '.geppetto/worktrees'.
    Padrão dentro do projeto (`<repo>/.geppetto/worktrees`), para tudo do Geppetto ficar em `.geppetto/`.
    Com override_root explícito não lê config.yaml. Nunca procura config.yaml nas pastas-pai do repo.
    """
    if override_root:
        p = Path(override_root)
        return p if p.is_absolute() else (repo / p).resolve()

    config_path = repo / "config.yaml"

    root_str = ".geppetto/worktrees"
    if config_path.exists():
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
                if isinstance(data, dict) and "worktree" in data:
                    root_str = data["worktree"].get("root", root_str)
        except Exception as e:
            logger.debug("Falha ao ler worktree.root de config.yaml: %s", e)

    p = Path(root_str)
    return p if p.is_absolute() else (repo / p).resolve()


async def _run_git(cmd: List[str], cwd: Path, check: bool = False) -> subprocess.CompletedProcess:
    """
    Executa comandos git assincronamente via asyncio.subprocess.
    Sempre passa -c core.longpaths=true para assegurar suporte a paths longos no Windows.
    """
    full_cmd = ["-c", "core.longpaths=true"] + cmd
    # O app desktop é GUI sem console: sem ocultação, cada git abriria uma janela de console.
    proc = await exec_hidden(
        "git",
        *full_cmd,
        cwd=str(cwd),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate()
    out_str = stdout.decode("utf-8", errors="replace")
    err_str = stderr.decode("utf-8", errors="replace")

    res = subprocess.CompletedProcess(
        args=["git"] + full_cmd,
        returncode=proc.returncode or 0,
        stdout=out_str,
        stderr=err_str,
    )
    if check and res.returncode != 0:
        raise RuntimeError(f"Comando git {' '.join(cmd)} falhou (rc={res.returncode}):\n{err_str or out_str}")
    return res


async def ensure_windows_protections(repo: Path) -> None:
    """
    Aplica as proteções obrigatórias para Windows:
    - Habilita core.longpaths no repositório para evitar estouro de 260 caracteres.
    - Tenta habilitar core.longpaths globalmente quando possível.
    """
    try:
        await _run_git(["config", "core.longpaths", "true"], cwd=repo)
    except Exception as e:
        logger.debug("Não foi possível ajustar core.longpaths local: %s", e)

    try:
        await _run_git(["config", "--global", "core.longpaths", "true"], cwd=repo)
    except Exception as e:
        logger.debug("Não foi possível ajustar core.longpaths global: %s", e)


async def create_track(
    repo: Path,
    run_id: str,
    track: str,
    base_ref: str = "main",
    root: Optional[Path | str] = None,
) -> Path:
    """
    Cria um Git Worktree para uma trilha específica da run, dentro do projeto em `.geppetto/`.
    Comando base: git worktree add -b geppetto/<run_id>/<track> <path> <base_ref>.
    Localização padrão: <repo>/.geppetto/worktrees/<run_id>/<track> (ou `root`, quando informado).
    A pasta `.geppetto/` deve estar em `info/exclude` do repo (`geppetto_app.scratch.ensure_git_exclude`).
    
    Proteções de Windows aplicadas:
    - Verifica/habilita core.longpaths.
    - Executa git worktree prune antes de criar.
    - Limpa worktree órfão anterior de forma idempotente.
    """
    # Valida antes de qualquer chamada ao git: trilha e base_ref iniciados por '-' viram opção.
    track = _git_name(track, "Nome de trilha")
    base_ref = _git_name(base_ref, "base_ref")

    repo = Path(repo).resolve()
    await ensure_windows_protections(repo)

    # Prune para limpar worktrees podres ou órfãos
    await _run_git(["worktree", "prune"], cwd=repo)

    wt_base_root = _get_worktree_root(repo, root)
    target_path = (wt_base_root / run_id / track).resolve()
    target_path.parent.mkdir(parents=True, exist_ok=True)

    branch_name = f"geppetto/{run_id}/{track}"

    # Se já existir worktree registrado ou diretório órfão, remove primeiro
    if target_path.exists():
        await remove_track(repo, target_path, keep_branch=True)

    # Verifica se a branch já existe
    branch_check = await _run_git(["rev-parse", "--verify", branch_name], cwd=repo)
    branch_exists = (branch_check.returncode == 0)

    # `--` separa o caminho e o ref dos argumentos do próprio git (ex.: um ref que comece com '-').
    if branch_exists:
        cmd = ["worktree", "add", "--", str(target_path), branch_name]
    else:
        cmd = ["worktree", "add", "-b", branch_name, "--", str(target_path), base_ref]

    add_res = await _run_git(cmd, cwd=repo)
    if add_res.returncode != 0:
        # Fallback de segurança caso a branch tenha ficado órfã ou bloqueada
        if "already exists" in add_res.stderr:
            cmd_retry = ["worktree", "add", "--", str(target_path), branch_name]
            add_res = await _run_git(cmd_retry, cwd=repo)

        if add_res.returncode != 0:
            raise RuntimeError(
                f"Falha ao criar worktree em {target_path} (rc={add_res.returncode}):\n{add_res.stderr}"
            )

    return target_path


async def remove_track(repo: Path, path: Path, keep_branch: bool = True) -> None:
    """
    Remove o worktree de forma estritamente idempotente e segura.
    Se algum processo mantiver handle aberto no diretório, tenta com --force como fallback
    e registra log explícito.
    Executa git worktree prune e garante que rodar duas vezes seguidas não levante exceção.
    """
    repo = Path(repo).resolve()
    path = Path(path).resolve()

    # Obtém a lista atual de worktrees conhecidos
    wt_list_res = await _run_git(["worktree", "list", "--porcelain"], cwd=repo)
    output_lines = wt_list_res.stdout.splitlines()

    is_registered = False
    associated_branch = None
    curr_wt = None

    for line in output_lines:
        if line.startswith("worktree "):
            curr_wt = Path(line.split(" ", 1)[1].strip()).resolve()
            if curr_wt == path:
                is_registered = True
        elif line.startswith("branch ") and is_registered and associated_branch is None:
            raw_b = line.split(" ", 1)[1].strip()
            if raw_b.startswith("refs/heads/"):
                associated_branch = raw_b[len("refs/heads/") :]
            else:
                associated_branch = raw_b

    # Idempotência total: se não está registrado e não existe no disco, no-op
    if not is_registered and not path.exists():
        await _run_git(["worktree", "prune"], cwd=repo)
        return

    # Tenta remoção padrão do worktree se estiver registrado
    if is_registered:
        rem_res = await _run_git(["worktree", "remove", "--", str(path)], cwd=repo)
        if rem_res.returncode != 0:
            logger.warning(
                "Falha ao remover worktree em %s (rc=%s): %s. Tentando com --force...",
                path,
                rem_res.returncode,
                rem_res.stderr.strip(),
            )
            force_res = await _run_git(["worktree", "remove", "--force", "--", str(path)], cwd=repo)
            if force_res.returncode != 0:
                logger.warning(
                    "git worktree remove --force retornou código %s: %s",
                    force_res.returncode,
                    force_res.stderr.strip(),
                )

    # Prune para desregistrar eventuais metadados residuais
    await _run_git(["worktree", "prune"], cwd=repo)

    # Se a pasta física ainda existir no disco (comum no Windows quando sobra lixo ou handle fechou logo após)
    if path.exists():
        try:
            shutil.rmtree(path, ignore_errors=True)
        except Exception as e:
            logger.debug("Tentativa de shutil.rmtree para %s gerou: %s", path, e)

    # Se keep_branch for False, remove a branch associada
    if not keep_branch and associated_branch:
        await _run_git(["branch", "-D", "--", associated_branch], cwd=repo)


async def diff(path: Path, base_ref: str) -> str:
    """
    Retorna o diff completo do worktree em relação a base_ref.
    Inclui arquivos recém-criados (untracked) registrando-os previamente via 'git add -N .',
    além de modificações em arquivos existentes e commits locais da branch.
    """
    base_ref = _git_name(base_ref, "base_ref")
    path = Path(path).resolve()
    if not path.exists():
        return ""

    # Adiciona novos arquivos ao tracking do índice temporariamente (intent to add)
    await _run_git(["add", "-N", "--", "."], cwd=path)

    diff_res = await _run_git(["diff", base_ref, "--"], cwd=path)
    return diff_res.stdout


async def commit_track(path: Path, message: str) -> bool:
    """
    Materializa em um commit o que o agente escreveu no worktree da trilha.

    Sem isto a integração é vazia: o agente edita a árvore de trabalho mas não commita,
    então a branch da trilha continua apontando para `base_ref` e o `git merge` da
    integração vira no-op — o trabalho ficaria só no diretório do worktree e seria perdido
    no `remove_track`. Inclui arquivos novos (`add -A`), não só os modificados.

    Retorna True se um commit foi criado, False se não havia nada para commitar.
    """
    path = Path(path).resolve()
    if not path.exists():
        return False

    await _run_git(["add", "-A"], cwd=path)

    # `diff --cached --quiet` sai com 1 quando há algo staged.
    staged = await _run_git(["diff", "--cached", "--quiet"], cwd=path)
    if staged.returncode == 0:
        logger.info("Trilha em %s não tem alterações para commitar.", path)
        return False

    commit_res = await _run_git(["commit", "-m", message], cwd=path)
    if commit_res.returncode != 0:
        logger.error(
            "Falha ao commitar a trilha em %s (rc=%s): %s",
            path, commit_res.returncode, commit_res.stderr.strip() or commit_res.stdout.strip(),
        )
        return False

    logger.info("Trilha em %s commitada.", path)
    return True


async def integrate(repo: Path, branches: List[str]) -> IntegrationReport:
    """
    Realiza o merge sequencial das branches no repositório original em ordem topológica.
    
    Regras estritas:
    - Conflito NÃO é erro fatal: a branch é marcada como 'conflict', mantida viva
      e o repositório original é restaurado imediatamente via 'git merge --abort',
      permanecendo totalmente intacto.
    - NUNCA tenta resolver conflito automaticamente.
    - Retorna um IntegrationReport com status, branches integradas e detalhes dos conflitos.
    """
    repo = Path(repo).resolve()
    if not branches:
        return IntegrationReport(success=True, merged_branches=[], conflicts=[])

    # Garante proteções no repositório
    await ensure_windows_protections(repo)

    merged: List[str] = []
    conflicts: List[str] = []
    conflict_files: Dict[str, List[str]] = {}
    errors: List[str] = []

    for branch in branches:
        branch_name = branch.strip()
        if not branch_name:
            continue
        try:
            _git_name(branch_name, "Branch")
        except ValueError as exc:
            errors.append(str(exc))
            continue

        # Tentativa de merge sequencial sem fast-forward para manter histórico explícito
        merge_res = await _run_git(
            ["merge", "--no-ff", "-m", f"Merge branch '{branch_name}'", "--", branch_name],
            cwd=repo,
        )

        if merge_res.returncode == 0:
            merged.append(branch_name)
            continue

        # Verifica se houve conflito de merge
        combined_output = f"{merge_res.stdout}\n{merge_res.stderr}"
        is_conflict = (
            "CONFLICT" in combined_output
            or "Automatic merge failed" in combined_output
            or "fix conflicts" in combined_output
        )

        if is_conflict:
            # Identifica os arquivos conflitantes
            diff_unmerged = await _run_git(
                ["diff", "--name-only", "--diff-filter=U"],
                cwd=repo,
            )
            files = [f.strip() for f in diff_unmerged.stdout.splitlines() if f.strip()]
            if not files:
                # Fallback pelo status porcelain
                status_res = await _run_git(["status", "--porcelain"], cwd=repo)
                for line in status_res.stdout.splitlines():
                    if line.startswith(("UU", "AA", "UD", "DU", "AU", "UA", "DD")):
                        files.append(line[3:].strip())

            conflicts.append(branch_name)
            conflict_files[branch_name] = files

            logger.warning(
                "Conflito detectado ao integrar branch '%s'. Arquivos conflitantes: %s. Abortando merge...",
                branch_name,
                files,
            )

            # CRÍTICO: Aborta o merge imediatamente para deixar o repositório original 100% limpo e intacto
            abort_res = await _run_git(["merge", "--abort"], cwd=repo)
            if abort_res.returncode != 0:
                # Fallback com reset hard se abort falhar
                await _run_git(["reset", "--hard", "HEAD"], cwd=repo)

            # Validação pós-abort: repo deve estar limpo
            check_status = await _run_git(["status", "--porcelain"], cwd=repo)
            if check_status.stdout.strip():
                logger.error("Repositório não ficou limpo após abort de merge: %s", check_status.stdout)
        else:
            # Falha de merge por outro motivo (ex: branch inexistente)
            errors.append(f"Erro ao integrar {branch_name}: {merge_res.stderr.strip() or merge_res.stdout.strip()}")
            # Garante que não ficou em estado de merge
            await _run_git(["merge", "--abort"], cwd=repo)

    success = (len(conflicts) == 0 and len(errors) == 0)
    return IntegrationReport(
        success=success,
        merged_branches=merged,
        conflicts=conflicts,
        conflict_files=conflict_files,
        errors=errors,
        details={"total": len(branches), "merged": len(merged), "conflicted": len(conflicts)},
    )
