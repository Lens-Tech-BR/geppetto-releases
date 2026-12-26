"""
Servidor Daemon local em FastAPI + Uvicorn para o orquestrador Geppetto.
Implementa a Fase 3 (Daemon) descrita em docs/MIGRATION.md (seções 3.1 a 3.4).

Funcionalidades principais:
- Bind SOMENTE em loopback (127.0.0.1) por razões críticas de segurança.
- Autenticação obrigatória via token secreto gravado em ~/.geppetto/daemon.token (0o600).
- Pub/Sub in-process com descarte de assinantes lentos via core/bus.py.
- Persistência em dois níveis: eventos estruturais no SQLite e stream bruto via core/tasklog.py.
- WebSocket /runs/{id}/events?from_seq=N resiliente com bufferização prévia e deduplicação por seq.
"""

import asyncio
import json
import logging
import os
import re
import secrets
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import uvicorn
import yaml
from fastapi import (
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Query,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator
from typing import Annotated

from core import state, tasklog, worktree
from core.bus import EventBus, get_bus
from core.events import SessionEvent
from core.planner import generate_plan
from core.scheduler import Scheduler
# STRUCTURAL_EVENT_TYPES é reexportado: era um nome público deste módulo antes de a
# política de dois níveis migrar para core.sink.
from core.sink import STRUCTURAL_EVENT_TYPES as STRUCTURAL_EVENT_TYPES  # noqa: PLC0414
from core.sink import record_and_broadcast_event as _sink_record

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("geppetto.daemon")

# STRUCTURAL_EVENT_TYPES vem de core.sink: é a MESMA política de dois níveis que o
# Scheduler aplica, para que daemon e scheduler nunca divirjam sobre o que vai ao SQLite.

# Estado volátil de telemetria / rate limit corrente
_current_rate_limit_info: dict[str, Any] | None = None

# Runs em execução nesta instância do daemon: run_id -> (asyncio.Task, Scheduler | None)
_active_runs: dict[str, dict[str, Any]] = {}

# Cache do token de autenticação
_cached_token: str | None = None

# run_id e task_id chegam pela URL: só caracteres seguros, sem separador de caminho nem "..".
ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,128}")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def config_file(config_path: Path = Path("config.yaml")) -> Path:
    if not config_path.exists():
        for parent in Path.cwd().parents:
            candidate = parent / "config.yaml"
            if candidate.exists():
                config_path = candidate
                break
    return config_path.resolve()


def load_config(config_path: Path = Path("config.yaml")) -> dict[str, Any]:
    """Carrega as configurações locais do projeto."""
    config_path = config_file(config_path)

    if config_path.exists():
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                return yaml.safe_load(f) or {}
        except (OSError, yaml.YAMLError) as e:
            logger.warning("Falha ao carregar config.yaml: %s. Usando defaults.", e)
    return {}


def get_runs_dir() -> Path:
    """Retorna o diretório base para armazenamento das runs."""
    cfg = load_config()
    runs_dir_str = cfg.get("paths", {}).get("runs_dir", "runs")
    return Path(runs_dir_str).resolve()


def _run_db_path(run_id: str) -> Path:
    """
    Caminho do state.sqlite de uma run vinda de uma URL. Recusa ids fora do padrão e qualquer
    caminho que escape de runs_dir (ex.: uma pasta de run que seja link simbólico para fora).
    """
    if not ID_PATTERN.fullmatch(run_id):
        raise HTTPException(status_code=400, detail="run_id inválido")
    runs_dir = get_runs_dir().resolve()
    run_dir = (runs_dir / run_id).resolve()
    if not run_dir.is_relative_to(runs_dir):
        raise HTTPException(status_code=400, detail="run_id inválido")
    return run_dir / "state.sqlite"


def get_daemon_token() -> str:
    """
    Recupera ou gera o token criptográfico de autenticação do daemon.
    Armazenado em ~/.geppetto/daemon.token com permissão restritiva (0o600).
    """
    global _cached_token
    if _cached_token:
        return _cached_token

    cfg = load_config()
    token_path_str = cfg.get("daemon", {}).get("token_path", "~/.geppetto/daemon.token")
    token_path = Path(token_path_str).expanduser().resolve()

    if token_path.exists():
        try:
            _cached_token = token_path.read_text(encoding="utf-8").strip()
            if _cached_token:
                return _cached_token
        except OSError as e:
            logger.warning("Erro ao ler token existente em %s: %s. Gerando novo.", token_path, e)

    token_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if os.name != "nt":
            os.chmod(token_path.parent, 0o700)
    except OSError as e:
        logger.debug("Não foi possível ajustar permissão da pasta %s: %s", token_path.parent, e)

    new_token = secrets.token_urlsafe(32)
    # O arquivo nasce com 0o600: o token nunca existe com permissão aberta (o que aconteceria
    # com write_text seguido de chmod). fchmod cobre um arquivo vazio pré-existente mais aberto.
    fd = os.open(token_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        if os.name != "nt":
            os.fchmod(fh.fileno(), 0o600)
        fh.write(new_token)

    _cached_token = new_token
    logger.info("Novo token de autenticação gravado em %s", token_path)
    return _cached_token


async def verify_auth_header(authorization: str | None = Header(None)) -> str:
    """
    Dependência FastAPI para verificar o header Authorization em requisições HTTP.
    Exige 'Bearer <token>' ou '<token>' correspondente ao daemon.token.
    """
    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Header Authorization ausente",
            headers={"WWW-Authenticate": "Bearer"},
        )

    parts = authorization.split()
    if len(parts) == 2 and parts[0].lower() == "bearer":
        provided_token = parts[1]
    else:
        provided_token = authorization

    expected_token = get_daemon_token()
    if not secrets.compare_digest(provided_token, expected_token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token de autorização inválido",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return provided_token


def verify_ws_auth(websocket: WebSocket, query_token: str | None = None) -> bool:
    """
    Valida a autenticação para conexões WebSocket via header ou query param.
    """
    expected_token = get_daemon_token()

    auth_header = websocket.headers.get("authorization")
    if auth_header:
        parts = auth_header.split()
        tok = parts[1] if len(parts) == 2 and parts[0].lower() == "bearer" else auth_header
        if secrets.compare_digest(tok, expected_token):
            return True

    tok_param = query_token or websocket.query_params.get("token")
    return bool(tok_param and secrets.compare_digest(tok_param, expected_token))


async def record_and_broadcast_event(
    run_id: str,
    task_id: str,
    event: SessionEvent,
    runs_dir: Path,
    bus: EventBus | None = None,
) -> dict[str, Any]:
    """
    Emissão avulsa de evento pelo daemon (interrupt, retry). Delega a política de dois
    níveis + fan-out para core.sink, o mesmo caminho que o Scheduler usa, e só acrescenta
    o efeito colateral que é do daemon: manter o rate_limit corrente para o /health.
    """
    global _current_rate_limit_info
    if event.type == "rate_limit":
        _current_rate_limit_info = event.data
    return await _sink_record(run_id, task_id, event, Path(runs_dir), bus=bus)


async def find_task_info(task_id: str) -> tuple[str | None, Path | None, dict[str, Any] | None]:
    """
    Localiza em qual run uma tarefa reside pelo seu ID, escaneando os bancos das runs.
    """
    if not ID_PATTERN.fullmatch(str(task_id)):
        return None, None, None
    runs_dir = get_runs_dir()
    if not runs_dir.exists():
        return None, None, None

    for run_folder in runs_dir.iterdir():
        if run_folder.is_dir():
            db_path = run_folder / "state.sqlite"
            if db_path.exists():
                try:
                    tasks = await state.get_all_tasks(db_path, run_folder.name)
                    for t in tasks:
                        if str(t.get("task_id")) == str(task_id):
                            return run_folder.name, run_folder, t
                except (sqlite3.Error, OSError) as e:
                    logger.debug("Falha ao ler tasks da run %s: %s", run_folder.name, e)
                    continue
    return None, None, None


# ==============================================================================
# Execução real de uma run (substitui a injeção manual de eventos)
# ==============================================================================

async def _execute_run(run_id: str, demand: str | None, repo_path: str, base_ref: str, orchestrator_model: str | None) -> None:
    """
    Produtor REAL de eventos da run: se houver demand inicial, planeja.
    Caso contrário, apenas inicia o Scheduler em modo contínuo.
    """
    runs_dir = get_runs_dir()
    run_dir = runs_dir / run_id
    db_path = run_dir / "state.sqlite"
    cfg = load_config()

    async def _run_event(ev_type: str, data: dict[str, Any]) -> None:
        await record_and_broadcast_event(
            run_id, "", SessionEvent(type=ev_type, task_id="", ts=_now_iso(), data=data), runs_dir, bus=get_bus()
        )

    try:
        tasks = []
        if demand:
            await state.upsert_run(db_path, run_id, status="planning")
            await _run_event("status_change", {"scope": "run", "status": "planning"})

            commands = cfg.get("commands", {})
            orchestrator = cfg.get("models", {}).get("orchestrator", {})
            tasks = await generate_plan(
                demand=demand,
                claude_command=commands.get("claude", "claude"),
                model=orchestrator_model or orchestrator.get("model", "opus"),
                plan_output_path=run_dir / "plan.json",
                timeout_seconds=cfg.get("execution", {}).get("task_timeout_seconds", 300),
            )

            await state.insert_tasks(db_path, run_id, tasks)
            await _run_event("status_change", {
                "scope": "run", "status": "running", "task_count": len(tasks),
            })
            await state.upsert_run(db_path, run_id, status="running")
        else:
            await state.upsert_run(db_path, run_id, status="idle")
            await _run_event("status_change", {"scope": "run", "status": "idle"})

        # 2. Execução — o Scheduler publica no bus via core.sink
        scheduler = Scheduler(
            run_id=run_id,
            db_path=db_path,
            config=cfg,
            run_dir=run_dir,
            repo_path=Path(repo_path),
            base_ref=base_ref,
            bus=get_bus(),
            continuous_mode=bool(not demand),
        )
        _active_runs.setdefault(run_id, {})["scheduler"] = scheduler

        final_tasks = await scheduler.run()

        totals = {
            "tokens_in": sum(int(t.get("tokens_in") or 0) for t in final_tasks),
            "tokens_out": sum(int(t.get("tokens_out") or 0) for t in final_tasks),
            "cost_usd": sum(float(t.get("cost_usd") or 0.0) for t in final_tasks),
        }
        failed = sum(1 for t in final_tasks if t.get("status") in ("failed", "blocked"))
        final_status = "completed" if failed == 0 else "completed_with_failures"

        await state.upsert_run(db_path, run_id, status=final_status)
        await _run_event("result", {
            "scope": "run",
            "status": final_status,
            "totals": totals,
            "governor": scheduler.governor.snapshot(),
            "integration": (
                {
                    "success": scheduler.integration_report.success,
                    "merged_branches": scheduler.integration_report.merged_branches,
                    "conflicts": scheduler.integration_report.conflicts,
                }
                if scheduler.integration_report else None
            ),
        })
    except asyncio.CancelledError:
        await state.upsert_run(db_path, run_id, status="cancelled")
        await _run_event("status_change", {"scope": "run", "status": "cancelled"})
        raise
    except Exception as exc:  # noqa: BLE001 - falha da run nunca derruba o daemon
        logger.exception("Run %s falhou", run_id)
        await state.upsert_run(db_path, run_id, status="failed")
        await _run_event("error", {"scope": "run", "message": f"{exc.__class__.__name__}: {exc}"})
    finally:
        _active_runs.pop(run_id, None)


# ==============================================================================
# Schemas Pydantic
# ==============================================================================

class CreateRunRequest(BaseModel):
    demand: str | None = None
    repo_path: str | None = None
    base_ref: str | None = "main"
    orchestrator_model: str | None = None

    @field_validator("base_ref")
    @classmethod
    def base_ref_is_not_an_option(cls, value: str | None) -> str | None:
        # Um ref iniciado por '-' seria lido pelo git como opção (ex.: --upload-pack=...).
        if value is not None and value.startswith("-"):
            raise ValueError("base_ref não pode começar com '-'")
        return value

class ChatRequest(BaseModel):
    message: str
    model: str | None = None

class TaskInputRequest(BaseModel):
    text: str


class ModelChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cli: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)]
    model: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]
    adapter: Literal["claude", "agy"]

    @field_validator("cli", "model")
    @classmethod
    def reject_control_characters(cls, value: str) -> str:
        if any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("não pode conter caracteres de controle")
        return value


class ModelSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    orchestrator: ModelChoice
    executor: ModelChoice
    general_executor: ModelChoice


DEFAULT_MODEL_CATALOG = [
    {"cli": "claude", "model": "sonnet", "adapter": "claude"},
    {"cli": "agy", "model": "gemini-4-hydrogen-medium", "adapter": "agy"},
    {"cli": "claude", "model": "opus", "adapter": "claude"},
    {"cli": "claude", "model": "haiku", "adapter": "claude"},
    {"cli": "agy", "model": "default", "adapter": "agy"},
    {"cli": "agy", "model": "gemini-4-neon-medium", "adapter": "agy"},
    {"cli": "agy", "model": "gemini-4-carbon-high", "adapter": "agy"},
    {"cli": "agy", "model": "gemini-helium-medium", "adapter": "agy"},
]


def model_catalog_path() -> Path:
    configured = load_config().get("paths", {}).get("model_catalog", "~/.geppetto/models.json")
    return Path(configured).expanduser().resolve()


def get_model_catalog() -> list[dict[str, str]]:
    candidates = list(DEFAULT_MODEL_CATALOG)
    path = model_catalog_path()
    if path.exists():
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(saved, list):
                candidates.extend(saved)
        except (OSError, json.JSONDecodeError):
            logger.warning("Catálogo local de modelos inválido em %s; usando presets.", path)
    candidates.extend(get_model_settings().values())
    catalog = []
    seen = set()
    for candidate in candidates:
        try:
            choice = ModelChoice.model_validate(candidate).model_dump()
        except (TypeError, ValueError):
            continue
        key = (choice["cli"], choice["model"], choice["adapter"])
        if key not in seen:
            seen.add(key)
            catalog.append(choice)
    return catalog


def save_model_catalog(choices: list[ModelChoice]) -> None:
    path = model_catalog_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    catalog = get_model_catalog()
    seen = {(item["cli"], item["model"], item["adapter"]) for item in catalog}
    for choice in choices:
        item = choice.model_dump()
        key = (item["cli"], item["model"], item["adapter"])
        if key not in seen:
            seen.add(key)
            catalog.append(item)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
            temporary = Path(f.name)
            json.dump(catalog, f, indent=2, ensure_ascii=False)
        os.replace(temporary, path)
    finally:
        if temporary and temporary.exists():
            temporary.unlink()


# ==============================================================================
# Aplicação FastAPI
# ==============================================================================

app = FastAPI(
    title="Geppetto CLI Daemon",
    description="Servidor local do orquestrador de agentes de IA para controle e streaming de missões.",
    version="0.1.0",
)


@app.get("/settings/models", dependencies=[Depends(verify_auth_header)])
def get_model_settings():
    defaults = {"orchestrator": {"cli": "claude", "model": "opus", "adapter": "claude"},
                "executor": {"cli": "claude", "model": "sonnet", "adapter": "claude"},
                "general_executor": {"cli": "agy", "model": "default", "adapter": "agy"}}
    configured = load_config().get("models", {})
    legacy_roles = {"executor": "sonnet", "general_executor": "gemini"}
    result = {}
    for role, values in defaults.items():
        selected = configured.get(role) or configured.get(legacy_roles.get(role, ""), {})
        merged = {**values, **selected}
        if "adapter" not in selected:
            merged["adapter"] = "agy" if Path(str(merged["cli"])).stem.lower() in ("agy", "gemini") else "claude"
        result[role] = merged
    return result


@app.get("/settings/model-catalog", dependencies=[Depends(verify_auth_header)])
def read_model_catalog():
    return get_model_catalog()


@app.put("/settings/models", dependencies=[Depends(verify_auth_header)])
async def save_model_settings(req: ModelSettings):
    path = config_file()
    temporary = None
    try:
        original = path.read_text(encoding="utf-8")
        root = yaml.compose(original)
        if not isinstance(root, yaml.MappingNode):
            raise ValueError("Configuração deve ser um mapa YAML")
        matches = [(key, value) for key, value in root.value if key.value == "models"]
        if len(matches) > 1:
            raise ValueError("Seção models duplicada")
        replacement = yaml.safe_dump({"models": req.model_dump()}, sort_keys=False, allow_unicode=True)
        if matches:
            key, value = matches[0]
            # Preserve comments and all configuration outside the models mapping.
            def content_end(node):
                if isinstance(node, yaml.MappingNode) and node.value:
                    return max(content_end(v) for _, v in node.value)
                return node.end_mark.index
            end = content_end(value)
            updated = original[:key.start_mark.index] + replacement.rstrip() + original[end:]
        else:
            updated = original.rstrip() + "\n\n" + replacement
        parsed = yaml.safe_load(updated)
        if parsed.get("models") != req.model_dump():
            raise ValueError("Não foi possível atualizar a seção models")
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
            temporary = Path(f.name)
            f.write(updated)
        os.replace(temporary, path)
        save_model_catalog([req.orchestrator, req.executor, req.general_executor])
    except (OSError, yaml.YAMLError, ValueError) as exc:
        logger.warning("Falha ao salvar modelos: %s", exc)
        raise HTTPException(500, "Não foi possível salvar config.yaml; verifique o arquivo e suas permissões.") from exc
    finally:
        if temporary and temporary.exists():
            temporary.unlink()
    return req.model_dump()


@app.get("/health")
async def health_check():
    """
    Verificação de vida pública e mínima (o CLI usa para saber se o daemon responde).
    Não expõe runs, cota nem estado interno: isso fica em /status, com autenticação.
    """
    return {"status": "ok"}


@app.get("/status", dependencies=[Depends(verify_auth_header)])
async def daemon_status():
    """
    Estado interno do daemon: runs ativas, governor de cada run e último rate limit observado.
    """
    governors = {
        rid: entry["scheduler"].governor.snapshot()
        for rid, entry in _active_runs.items()
        if entry.get("scheduler") is not None
    }
    return {
        "status": "ok",
        "rate_limit_info": _current_rate_limit_info,
        "active_runs": list(_active_runs),
        "governors": governors,
        "timestamp": _now_iso(),
    }


@app.post("/runs", status_code=status.HTTP_201_CREATED, dependencies=[Depends(verify_auth_header)])
async def create_run(req: CreateRunRequest):
    """
    Cria uma nova execução (run), inicializa o banco SQLite e registra metadados.
    """
    runs_dir = get_runs_dir()
    run_id = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")

    # Garante unicidade caso múltiplas runs sejam disparadas no mesmo segundo
    candidate_dir = runs_dir / run_id
    if candidate_dir.exists():
        run_id = f"{run_id}_{secrets.token_hex(2)}"
        candidate_dir = runs_dir / run_id

    candidate_dir.mkdir(parents=True, exist_ok=True)
    db_path = candidate_dir / "state.sqlite"

    await state.init_db(db_path)
    run_record = await state.upsert_run(
        db_path,
        run_id,
        demand=req.demand,
        status="pending",
        repo_path=req.repo_path or str(Path.cwd()),
        base_ref=req.base_ref or "main",
    )

    repo_path = run_record.get("repo_path") or str(Path.cwd())
    base_ref = run_record.get("base_ref") or "main"

    task = asyncio.create_task(_execute_run(run_id, req.demand, repo_path, base_ref, req.orchestrator_model))
    _active_runs[run_id] = {"task": task, "scheduler": None}

    return {
        "run_id": run_id,
        "demand": req.demand,
        "status": "idle",
        "repo_path": repo_path,
        "base_ref": base_ref,
        "created_at": run_record.get("created_at"),
    }

@app.post("/runs/{run_id}/chat", dependencies=[Depends(verify_auth_header)])
async def chat_run(run_id: str, req: ChatRequest):
    """
    Envia uma mensagem para o orquestrador na sessão ativa.
    """
    db_path = _run_db_path(run_id)
    runs_dir = get_runs_dir()
    if not db_path.exists():
        raise HTTPException(status_code=404, detail="Run não encontrada")

    await state.add_message(db_path, run_id, "user", req.message)
    bus = get_bus()
    
    await record_and_broadcast_event(
        run_id, "", SessionEvent(type="chat_message", task_id="", ts=_now_iso(), data={"role": "user", "content": req.message}), runs_dir, bus
    )

    async def _do_chat():
        try:
            await state.upsert_run(db_path, run_id, status="planning")
            await record_and_broadcast_event(
                run_id, "", SessionEvent(type="status_change", task_id="", ts=_now_iso(), data={"scope": "run", "status": "planning"}), runs_dir, bus
            )

            history = await state.get_messages(db_path, run_id)
            cfg = load_config()
            commands = cfg.get("commands", {})
            orch = cfg.get("models", {}).get("orchestrator", {})
            model_to_use = req.model or orch.get("model", "opus")

            response, tasks = await generate_plan(
                messages=history,
                command=commands.get(orch.get("cli", "claude"), orch.get("cli", "claude")),
                model=model_to_use,
                plan_output_path=runs_dir / run_id / "plan.json",
                timeout_seconds=cfg.get("execution", {}).get("task_timeout_seconds", 300),
            )

            await state.add_message(db_path, run_id, "orchestrator", response)
            await record_and_broadcast_event(
                run_id, "", SessionEvent(type="chat_message", task_id="", ts=_now_iso(), data={"role": "orchestrator", "content": response}), runs_dir, bus
            )

            if tasks:
                scheduler = (_active_runs.get(run_id) or {}).get("scheduler")
                if scheduler:
                    await scheduler.add_tasks(tasks)
                else:
                    await state.insert_tasks(db_path, run_id, tasks)
                
                await state.upsert_run(db_path, run_id, status="running")
                await record_and_broadcast_event(
                    run_id, "", SessionEvent(type="status_change", task_id="", ts=_now_iso(), data={"scope": "run", "status": "running"}), runs_dir, bus
                )
            else:
                await state.upsert_run(db_path, run_id, status="idle")
                await record_and_broadcast_event(
                    run_id, "", SessionEvent(type="status_change", task_id="", ts=_now_iso(), data={"scope": "run", "status": "idle"}), runs_dir, bus
                )
        except Exception as e:
            logger.error("Erro no chat: %s", e)
            await record_and_broadcast_event(
                run_id, "", SessionEvent(type="error", task_id="", ts=_now_iso(), data={"message": f"Erro do Orquestrador: {e}"}), runs_dir, bus
            )
            await state.upsert_run(db_path, run_id, status="idle")
            await record_and_broadcast_event(
                run_id, "", SessionEvent(type="status_change", task_id="", ts=_now_iso(), data={"scope": "run", "status": "idle"}), runs_dir, bus
            )
            
    asyncio.create_task(_do_chat())
    return {"status": "processing"}


@app.get("/runs", dependencies=[Depends(verify_auth_header)])
async def list_runs():
    """
    Lista todas as runs existentes com contagem agregada de status e telemetria (sidebar de missões).
    """
    runs_dir = get_runs_dir()
    if not runs_dir.exists():
        return []

    results = []
    for run_folder in runs_dir.iterdir():
        if not run_folder.is_dir():
            continue
        db_path = run_folder / "state.sqlite"
        if not db_path.exists():
            continue

        run_id = run_folder.name
        try:
            run_info = await state.get_run(db_path, run_id)
            tasks = await state.get_all_tasks(db_path, run_id)

            total_tasks = len(tasks)
            done_tasks = sum(1 for t in tasks if t.get("status") == "done")
            failed_tasks = sum(1 for t in tasks if t.get("status") == "failed")
            running_tasks = sum(1 for t in tasks if t.get("status") == "running")
            pending_tasks = sum(1 for t in tasks if t.get("status") == "pending")
            blocked_tasks = sum(1 for t in tasks if t.get("status") == "blocked")
            cancelled_tasks = sum(1 for t in tasks if t.get("status") == "cancelled")
            conflict_tasks = sum(1 for t in tasks if t.get("status") == "conflict")

            cost_usd = sum(float(t.get("cost_usd") or 0.0) for t in tasks)
            tokens_in = sum(int(t.get("tokens_in") or 0) for t in tasks)
            tokens_out = sum(int(t.get("tokens_out") or 0) for t in tasks)

            results.append({
                "run_id": run_id,
                "demand": run_info.get("demand") if run_info else None,
                "status": run_info.get("status", "pending") if run_info else "pending",
                "repo_path": run_info.get("repo_path") if run_info else None,
                "base_ref": run_info.get("base_ref") if run_info else None,
                "created_at": run_info.get("created_at") if run_info else None,
                "updated_at": run_info.get("updated_at") if run_info else None,
                "stats": {
                    "total_tasks": total_tasks,
                    "done": done_tasks,
                    "failed": failed_tasks,
                    "running": running_tasks,
                    "pending": pending_tasks,
                    "blocked": blocked_tasks,
                    "cancelled": cancelled_tasks,
                    "conflict": conflict_tasks,
                    "cost_usd": cost_usd,
                    "tokens_in": tokens_in,
                    "tokens_out": tokens_out,
                },
            })
        except (sqlite3.Error, OSError) as e:
            logger.debug("Erro ao inspecionar run %s: %s", run_id, e)

    results.sort(key=lambda r: r.get("created_at") or r["run_id"], reverse=True)
    return results


@app.get("/runs/{run_id}", dependencies=[Depends(verify_auth_header)])
async def get_run_detail(run_id: str):
    """
    Retorna o detalhe da run, tarefas associadas e totais consolidados de tokens e custo.
    """
    db_path = _run_db_path(run_id)

    if not db_path.exists():
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' não encontrada")

    run_info = await state.get_run(db_path, run_id)
    tasks = await state.get_all_tasks(db_path, run_id)
    messages = await state.get_messages(db_path, run_id)

    tokens_in = sum(int(t.get("tokens_in") or 0) for t in tasks)
    tokens_out = sum(int(t.get("tokens_out") or 0) for t in tasks)
    cache_read = sum(int(t.get("cache_read") or 0) for t in tasks)
    cache_write = sum(int(t.get("cache_write") or 0) for t in tasks)
    cost_usd = sum(float(t.get("cost_usd") or 0.0) for t in tasks)

    return {
        "run_id": run_id,
        "demand": run_info.get("demand") if run_info else None,
        "status": run_info.get("status", "pending") if run_info else "pending",
        "repo_path": run_info.get("repo_path") if run_info else None,
        "base_ref": run_info.get("base_ref") if run_info else None,
        "created_at": run_info.get("created_at") if run_info else None,
        "updated_at": run_info.get("updated_at") if run_info else None,
        "messages": messages,
        "tasks": tasks,
        "totals": {
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "cache_read": cache_read,
            "cache_write": cache_write,
            "cost_usd": cost_usd,
            "total_tasks": len(tasks),
            "done_tasks": sum(1 for t in tasks if t.get("status") == "done"),
        },
    }


@app.websocket("/runs/{run_id}/events")
async def ws_run_events(
    websocket: WebSocket,
    run_id: str,
    from_seq: int | None = Query(None),
    token: str | None = Query(None),
):
    """
    Canal WebSocket para streaming ao vivo e replay histórico de eventos da run.
    Trata race conditions com segurança:
    1. Inscreve no bus PRIMEIRO para garantir que nenhum evento ao vivo seja perdido.
    2. Lê o snapshot histórico do SQLite para replay (?from_seq=N).
    3. Drena o buffer da fila descartando duplicatas (onde seq <= last_sent_seq).
    4. Transmite em tempo real mantendo a garantia de descarte de assinante lento.
    """
    if not verify_ws_auth(websocket, token):
        await websocket.close(code=1008, reason="Unauthorized")
        return

    try:
        _run_db_path(run_id)
    except HTTPException:
        await websocket.close(code=1008, reason="run_id inválido")
        return

    await websocket.accept()

    bus = get_bus()
    # 1. Inscreve PRIMEIRO no barramento para bufferizar eventos futuros
    queue = await bus.subscribe(run_id)

    try:
        last_sent_seq = -1

        # 2. Leitura do histórico se from_seq foi informado
        if from_seq is not None:
            db_path = _run_db_path(run_id)

            if db_path.exists():
                def _fetch_historical():
                    with sqlite3.connect(str(db_path)) as conn:
                        conn.row_factory = sqlite3.Row
                        cursor = conn.execute(
                            """
                            SELECT seq, ts, task_id, type, payload
                            FROM events
                            WHERE run_id = ? AND seq >= ?
                            ORDER BY seq ASC
                            """,
                            (run_id, from_seq),
                        )
                        return [
                            {
                                "run_id": run_id,
                                "task_id": row["task_id"],
                                "seq": row["seq"],
                                "type": row["type"],
                                "ts": row["ts"],
                                "data": json.loads(row["payload"]),
                            }
                            for row in cursor.fetchall()
                        ]

                historical_events = await asyncio.to_thread(_fetch_historical)
                for ev in historical_events:
                    await websocket.send_json(ev)
                    ev_seq = ev.get("seq")
                    if ev_seq is not None and ev_seq > last_sent_seq:
                        last_sent_seq = ev_seq

        # 3. Drena o buffer acumulado na fila durante o handshake e histórico,
        # descartando duplicatas por seq
        while not queue.empty():
            try:
                buffered_ev = queue.get_nowait()
                ev_seq = buffered_ev.get("seq")
                if ev_seq is not None and ev_seq <= last_sent_seq:
                    continue  # Duplicata já emitida pelo replay histórico

                await websocket.send_json(buffered_ev)
                if ev_seq is not None and ev_seq > last_sent_seq:
                    last_sent_seq = ev_seq
            except asyncio.QueueEmpty:
                break

        # 4. Transmissão contínua em tempo real
        while True:
            ev = await queue.get()
            ev_seq = ev.get("seq")
            if ev_seq is not None and ev_seq <= last_sent_seq:
                continue

            await websocket.send_json(ev)
            if ev_seq is not None and ev_seq > last_sent_seq:
                last_sent_seq = ev_seq

    except WebSocketDisconnect:
        logger.debug("Cliente WebSocket desconectado da run %s", run_id)
    except (OSError, RuntimeError) as e:
        logger.debug("Conexão WebSocket da run %s encerrada: %s", run_id, e)
    finally:
        await bus.unsubscribe(run_id, queue)


@app.get("/tasks/{task_id}/log", dependencies=[Depends(verify_auth_header)])
async def get_task_log(task_id: str, tail: int = Query(2000)):
    """
    Retorna o scrollback bruto da tarefa lido via core.tasklog.tail.
    """
    run_id, run_dir, task = await find_task_info(task_id)
    if not run_dir or not task:
        raise HTTPException(status_code=404, detail=f"Tarefa '{task_id}' não encontrada em nenhuma run")

    try:
        entries = await tasklog.tail(run_dir, task_id, lines=tail)
    except NotImplementedError:
        entries = []
    except (OSError, RuntimeError) as e:
        logger.warning("Falha ao ler tasklog da tarefa %s: %s", task_id, e)
        entries = []

    return {
        "task_id": task_id,
        "run_id": run_id,
        "entries": entries,
    }


@app.get("/tasks/{task_id}/diff", dependencies=[Depends(verify_auth_header)])
async def get_task_diff(task_id: str):
    """
    Retorna o diff do worktree associado à trilha da tarefa.
    """
    run_id, run_dir, task = await find_task_info(task_id)
    if not run_dir or not task:
        raise HTTPException(status_code=404, detail=f"Tarefa '{task_id}' não encontrada")

    db_path = run_dir / "state.sqlite"
    run_info = await state.get_run(db_path, run_id) if db_path.exists() else {}
    repo_path = Path(run_info.get("repo_path") or ".") if run_info else Path(".")
    base_ref = run_info.get("base_ref") or "main" if run_info else "main"

    track = task.get("track")
    cwd_str = task.get("cwd")

    worktree_path: Path | None = None
    if cwd_str and Path(cwd_str).exists():
        worktree_path = Path(cwd_str)
    elif track:
        wt_root = worktree._get_worktree_root(repo_path)
        candidate = wt_root / run_id / track
        if candidate.exists():
            worktree_path = candidate

    diff_output = ""
    if worktree_path and worktree_path.exists():
        try:
            diff_output = await worktree.diff(worktree_path, base_ref)
        except (RuntimeError, OSError) as e:
            logger.warning("Erro ao obter diff do worktree %s: %s", worktree_path, e)

    return {
        "task_id": task_id,
        "run_id": run_id,
        "track": track,
        "diff": diff_output,
    }


@app.post("/tasks/{task_id}/interrupt", dependencies=[Depends(verify_auth_header)])
async def interrupt_task(task_id: str):
    """
    Cancela/interrompe uma tarefa em execução.
    """
    run_id, run_dir, task = await find_task_info(task_id)
    if not run_dir or not task:
        raise HTTPException(status_code=404, detail=f"Tarefa '{task_id}' não encontrada")

    db_path = run_dir / "state.sqlite"

    # Se a run está viva neste daemon, mata o subprocesso de verdade; o Scheduler
    # persiste o status 'cancelled' e emite o evento no caminho de cancelamento.
    scheduler = (_active_runs.get(run_id) or {}).get("scheduler")
    killed = bool(scheduler and scheduler.cancel_task(task_id))

    if not killed:
        # Tarefa não estava em voo (já terminou, ou a run é de outra sessão do daemon):
        # marca no banco e emite o evento aqui.
        await state.update_task_status(
            db_path,
            run_id,
            task_id,
            "cancelled",
            result="Interrompida pelo usuário via daemon.",
        )
        ev = SessionEvent(
            type="result",
            task_id=task_id,
            ts=_now_iso(),
            data={"status": "cancelled", "message": "Task interrupted"},
        )
        await record_and_broadcast_event(run_id, task_id, ev, get_runs_dir())

    return {"task_id": task_id, "run_id": run_id, "status": "cancelled", "killed": killed}


@app.post("/tasks/{task_id}/retry", dependencies=[Depends(verify_auth_header)])
async def retry_task(task_id: str):
    """
    Reinicia uma tarefa com status 'pending' (preservando session_id caso exista para --resume).
    """
    run_id, run_dir, task = await find_task_info(task_id)
    if not run_dir or not task:
        raise HTTPException(status_code=404, detail=f"Tarefa '{task_id}' não encontrada")

    db_path = run_dir / "state.sqlite"
    await state.update_task_status(db_path, run_id, task_id, "pending", result=None)

    ev = SessionEvent(
        type="init",
        task_id=task_id,
        ts=_now_iso(),
        data={"status": "pending", "retry": True, "session_id": task.get("session_id")},
    )
    await record_and_broadcast_event(run_id, task_id, ev, get_runs_dir())

    return {"task_id": task_id, "run_id": run_id, "status": "pending"}


@app.post("/tasks/{task_id}/terminal", dependencies=[Depends(verify_auth_header)])
async def open_task_terminal(task_id: str):
    """
    Abre uma janela de terminal físico (cmd.exe) no Windows rodando o `agy --resume` para a sessão da tarefa.
    Permite ao usuário interagir/continuar o chat com o agente no CLI.
    """
    import subprocess
    import platform
    
    run_id, run_dir, task = await find_task_info(task_id)
    if not run_dir or not task:
        raise HTTPException(status_code=404, detail=f"Tarefa '{task_id}' não encontrada")

    session_id = task.get("session_id")
    if not session_id:
        raise HTTPException(status_code=400, detail="Tarefa não possui session_id (talvez não tenha inicializado o CLI ainda).")

    if platform.system() == "Windows":
        # Launch cmd.exe in a new visible window
        cmd_str = f'start cmd /k "agy --conversation {session_id}"'
        task_cwd = task.get("cwd")
        if task_cwd == "None":
            task_cwd = None
        subprocess.Popen(cmd_str, shell=True, cwd=task_cwd if task_cwd else None)
    else:
        raise HTTPException(status_code=400, detail="Só suportado no Windows atualmente.")

    return {"status": "opened", "session_id": session_id}


@app.post("/tasks/{task_id}/input", dependencies=[Depends(verify_auth_header)])
async def send_task_input(task_id: str, req: TaskInputRequest):
    """
    Envia texto pelo stdin da tarefa em execução (se headless).
    """
    run_id, run_dir, task = await find_task_info(task_id)
    if not run_dir or not task:
        raise HTTPException(status_code=404, detail=f"Tarefa '{task_id}' não encontrada")

    scheduler = (_active_runs.get(run_id) or {}).get("scheduler")
    if scheduler:
        success = await scheduler.send_input_to_task(task_id, req.text)
        if success:
            # Emite um log event só pra feedback na UI
            bus = get_bus()
            ev = SessionEvent(type="log", task_id=task_id, ts=_now_iso(), data={"message": f"Input enviado: {req.text}"})
            await record_and_broadcast_event(run_id, task_id, ev, get_runs_dir(), bus)
            return {"status": "sent"}
    
    raise HTTPException(status_code=400, detail="A tarefa não está em execução ou não suporta input neste momento.")


@app.post("/runs/{run_id}/integrate", dependencies=[Depends(verify_auth_header)])
async def integrate_run(run_id: str):
    """
    Dispara o merge sequencial das trilhas da run no repositório base.
    """
    db_path = _run_db_path(run_id)

    if not db_path.exists():
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' não encontrada")

    run_info = await state.get_run(db_path, run_id) or {}
    repo_path = Path(run_info.get("repo_path") or ".")
    scheduler = (_active_runs.get(run_id) or {}).get("scheduler")
    if scheduler:
        scheduler.continuous_mode = False
        scheduler.new_tasks_event.set()
        return {"status": "integration_started", "message": "A run foi encerrada e o merge das trilhas começou. Aguarde o evento de conclusão."}

    # Se não há scheduler vivo, faz na mão (fallback histórico)
    tasks = await state.get_all_tasks(db_path, run_id)
    tracks = {t["track"] for t in tasks if t.get("track")}
    branches = [f"geppetto/{run_id}/{tr}" for tr in sorted(tracks)]

    try:
        report = await worktree.integrate(repo_path, branches)
        return {
            "run_id": run_id,
            "success": report.success,
            "merged_branches": report.merged_branches,
            "conflicts": report.conflicts,
            "conflict_files": report.conflict_files,
            "errors": report.errors,
        }
    except (RuntimeError, OSError) as e:
        logger.error("Erro ao integrar trilhas da run %s: %s", run_id, e)
        raise HTTPException(status_code=500, detail=f"Erro na integração: {e}") from e


def start_daemon(port: int | None = None):
    """
    Inicia o servidor Uvicorn com bind estrito e obrigatório em 127.0.0.1.
    Nunca permite bind em 0.0.0.0.
    """
    # Regra crítica de segurança: bind SOMENTE em 127.0.0.1
    host = "127.0.0.1"

    cfg = load_config()
    actual_port = port if port is not None else cfg.get("daemon", {}).get("port", 8787)

    # Garante geração antecipada do token (o valor nunca vai para o log)
    get_daemon_token()
    logger.info("Geppetto Daemon iniciando em http://%s:%d", host, actual_port)
    logger.info("Token de autenticação pronto (ver o arquivo de token do daemon)")

    uvicorn.run(app, host=host, port=actual_port, log_level="info")


if __name__ == "__main__":
    start_daemon()
