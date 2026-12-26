"""
Camada de persistência em SQLite local para controle de estado das execuções (runs).
Utiliza a biblioteca padrão sqlite3 com chamadas assíncronas via asyncio.to_thread,
garantindo execução não-bloqueante no event loop e zero dependências externas para o estado.
Conforme especificado em docs/PROJECT.md e docs/MIGRATION.md (Fase 0 - Saneamento).
"""

import asyncio
from contextlib import contextmanager
import json
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from typing import Any, Dict, Generator, List, Optional, Set


CREATE_TASKS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS tasks (
    run_id TEXT,
    task_id TEXT,
    agent TEXT,
    depends_on TEXT,
    prompt TEXT,
    status TEXT,
    result TEXT,
    created_at TIMESTAMP,
    updated_at TIMESTAMP,
    kind TEXT DEFAULT 'text',
    track TEXT,
    cwd TEXT,
    session_id TEXT,
    model TEXT,
    tokens_in INTEGER DEFAULT 0,
    tokens_out INTEGER DEFAULT 0,
    cache_read INTEGER DEFAULT 0,
    cache_write INTEGER DEFAULT 0,
    cost_usd REAL DEFAULT 0,
    started_at TIMESTAMP,
    finished_at TIMESTAMP,
    PRIMARY KEY (run_id, task_id)
);
"""

CREATE_RUNS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    demand TEXT,
    status TEXT,
    repo_path TEXT,
    base_ref TEXT,
    created_at TIMESTAMP,
    updated_at TIMESTAMP
);
"""

CREATE_EVENTS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS events (
    run_id TEXT,
    seq INTEGER,
    ts TIMESTAMP,
    task_id TEXT,
    type TEXT,
    payload TEXT,
    PRIMARY KEY (run_id, seq)
);
"""

CREATE_MESSAGES_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS messages (
    run_id TEXT,
    role TEXT,
    content TEXT,
    created_at TIMESTAMP
);
"""

# Colunas adicionadas na migração 0.4 para migração idempotente de bancos existentes
NEW_TASK_COLUMNS = [
    ("kind", "TEXT DEFAULT 'text'"),
    ("track", "TEXT"),
    ("cwd", "TEXT"),
    ("session_id", "TEXT"),
    ("model", "TEXT"),
    ("tokens_in", "INTEGER DEFAULT 0"),
    ("tokens_out", "INTEGER DEFAULT 0"),
    ("cache_read", "INTEGER DEFAULT 0"),
    ("cache_write", "INTEGER DEFAULT 0"),
    ("cost_usd", "REAL DEFAULT 0"),
    ("started_at", "TIMESTAMP"),
    ("finished_at", "TIMESTAMP"),
]

TERMINAL_STATUSES: Set[str] = {"done", "failed", "blocked", "cancelled", "conflict"}

# Alias para compatibilidade com código existente
CREATE_TABLE_SQL = CREATE_TASKS_TABLE_SQL


def _now_iso() -> str:
    """Retorna timestamp atual em formato ISO 8601 UTC."""
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def _get_connection(db_path: Path) -> Generator[sqlite3.Connection, None, None]:
    """
    Abre e fecha a conexão com o banco SQLite com segurança.
    Configura WAL, busy_timeout e synchronous=NORMAL para suportar
    concorrência entre daemon/UI leitores e scheduler escritor.
    """
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA synchronous=NORMAL")
    try:
        yield conn
    finally:
        conn.close()


def _sync_init_db(db_path: Path) -> None:
    with _get_connection(db_path) as conn:
        conn.execute(CREATE_TASKS_TABLE_SQL)
        conn.execute(CREATE_RUNS_TABLE_SQL)
        conn.execute(CREATE_EVENTS_TABLE_SQL)
        conn.execute(CREATE_MESSAGES_TABLE_SQL)

        # Migração idempotente para bancos criados com schemas antigos
        cursor = conn.execute("PRAGMA table_info(tasks)")
        existing_cols = {row["name"] for row in cursor.fetchall()}
        for col_name, col_def in NEW_TASK_COLUMNS:
            if col_name not in existing_cols:
                conn.execute(f"ALTER TABLE tasks ADD COLUMN {col_name} {col_def}")

        conn.commit()


async def init_db(db_path: Path) -> None:
    """
    Inicializa o arquivo SQLite e cria/migra as tabelas tasks, runs e events de forma idempotente.
    """
    await asyncio.to_thread(_sync_init_db, db_path)


def _sync_insert_tasks(db_path: Path, run_id: str, tasks: List[Dict[str, Any]]) -> None:
    now = _now_iso()
    with _get_connection(db_path) as conn:
        for task in tasks:
            task_id = str(task["id"])
            agent = str(task["agent"]).lower()
            depends_on = json.dumps(task.get("depends_on", []))
            prompt = str(task["prompt"])
            status = task.get("status", "pending")
            kind = str(task.get("kind", "text"))
            track = task.get("track")
            cwd = task.get("cwd")
            model = task.get("model")

            conn.execute(
                """
                INSERT OR REPLACE INTO tasks 
                (run_id, task_id, agent, depends_on, prompt, status, result, created_at, updated_at,
                 kind, track, cwd, model)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (run_id, task_id, agent, depends_on, prompt, status, None, now, now,
                 kind, track, cwd, model),
            )
        conn.commit()


async def insert_tasks(db_path: Path, run_id: str, tasks: List[Dict[str, Any]]) -> None:
    """
    Insere o conjunto de tarefas gerado pelo planejador no banco com status inicial 'pending'.
    """
    await asyncio.to_thread(_sync_insert_tasks, db_path, run_id, tasks)


def _sync_update_task_status(
    db_path: Path,
    run_id: str,
    task_id: str,
    status: str,
    result: Optional[str] = None,
) -> None:
    now = _now_iso()
    with _get_connection(db_path) as conn:
        fields = ["status = ?", "updated_at = ?"]
        params: List[Any] = [status, now]

        if result is not None:
            fields.append("result = ?")
            params.append(result)

        if status == "running":
            fields.append("started_at = COALESCE(started_at, ?)")
            params.append(now)
        elif status in TERMINAL_STATUSES:
            fields.append("finished_at = COALESCE(finished_at, ?)")
            params.append(now)

        params.extend([run_id, task_id])
        sql = f"UPDATE tasks SET {', '.join(fields)} WHERE run_id = ? AND task_id = ?"
        conn.execute(sql, params)
        conn.commit()


async def update_task_status(
    db_path: Path,
    run_id: str,
    task_id: str,
    status: str,
    result: Optional[str] = None,
) -> None:
    """
    Atualiza o status e opcionalmente o resultado de uma tarefa específica.
    Registra started_at quando a tarefa passa para running e finished_at
    quando atinge um status terminal.
    """
    await asyncio.to_thread(_sync_update_task_status, db_path, run_id, task_id, status, result)


def _sync_get_all_tasks(db_path: Path, run_id: str) -> List[Dict[str, Any]]:
    with _get_connection(db_path) as conn:
        cursor = conn.execute(
            """
            SELECT *
            FROM tasks
            WHERE run_id = ?
            ORDER BY task_id ASC
            """,
            (run_id,),
        )
        rows = cursor.fetchall()

    tasks = []
    for row in rows:
        item = dict(row)
        if item.get("depends_on"):
            if isinstance(item["depends_on"], str):
                item["depends_on"] = json.loads(item["depends_on"])
        else:
            item["depends_on"] = []
        tasks.append(item)
    return tasks


async def get_all_tasks(db_path: Path, run_id: str) -> List[Dict[str, Any]]:
    """
    Retorna todas as tarefas associadas a uma run com todos os campos estruturados.
    """
    return await asyncio.to_thread(_sync_get_all_tasks, db_path, run_id)


async def get_ready_tasks(db_path: Path, run_id: str) -> List[Dict[str, Any]]:
    """
    Identifica e retorna as tarefas com status 'pending' cujas dependências
    já foram satisfeitas (com status 'done' ou 'conflict').
    Status 'conflict' não bloqueia dependentes e permite que prossigam.
    """
    all_tasks = await get_all_tasks(db_path, run_id)
    status_by_task = {task["task_id"]: task["status"] for task in all_tasks}

    ready_tasks = []
    for task in all_tasks:
        if task["status"] != "pending":
            continue

        dependencies = task["depends_on"]
        if not dependencies:
            ready_tasks.append(task)
            continue

        all_satisfied = all(
            status_by_task.get(dep_id) in ("done", "conflict") for dep_id in dependencies
        )
        if all_satisfied:
            ready_tasks.append(task)

    return ready_tasks


def _sync_mark_blocked_tasks(db_path: Path, run_id: str) -> List[str]:
    all_tasks = _sync_get_all_tasks(db_path, run_id)
    status_by_task = {task["task_id"]: task["status"] for task in all_tasks}

    newly_blocked = []
    changed = True

    with _get_connection(db_path) as conn:
        now = _now_iso()
        while changed:
            changed = False
            for task in all_tasks:
                task_id = task["task_id"]
                if status_by_task.get(task_id) != "pending":
                    continue

                dependencies = task["depends_on"]
                failing_dep = next(
                    (dep for dep in dependencies if status_by_task.get(dep) in ("failed", "blocked", "cancelled")),
                    None,
                )

                if failing_dep:
                    dep_status = status_by_task.get(failing_dep)
                    if dep_status == "cancelled":
                        blocked_reason = f"Dependência '{failing_dep}' foi cancelada."
                    else:
                        blocked_reason = f"Dependência '{failing_dep}' falhou ou foi bloqueada."

                    conn.execute(
                        """
                        UPDATE tasks
                        SET status = 'blocked', result = ?, updated_at = ?
                        WHERE run_id = ? AND task_id = ?
                        """,
                        (blocked_reason, now, run_id, task_id),
                    )
                    status_by_task[task_id] = "blocked"
                    newly_blocked.append(task_id)
                    changed = True

        conn.commit()

    return newly_blocked


async def mark_blocked_tasks(db_path: Path, run_id: str) -> List[str]:
    """
    Examina o grafo e marca como 'blocked' qualquer tarefa pendente que dependa de
    uma tarefa com status 'failed', 'blocked' ou 'cancelled' (propagação transitiva completa).
    O status 'conflict' NÃO propaga bloqueio para dependentes.
    Retorna a lista de task_ids bloqueados nesta passagem.
    """
    return await asyncio.to_thread(_sync_mark_blocked_tasks, db_path, run_id)


def _sync_get_task_outputs(
    db_path: Path, run_id: str, task_ids: List[str]
) -> Dict[str, str]:
    if not task_ids:
        return {}

    with _get_connection(db_path) as conn:
        placeholders = ",".join("?" for _ in task_ids)
        query = f"""
            SELECT task_id, result
            FROM tasks
            WHERE run_id = ? AND task_id IN ({placeholders})
        """
        cursor = conn.execute(query, [run_id] + task_ids)
        rows = cursor.fetchall()

    return {row["task_id"]: (row["result"] or "") for row in rows}


async def get_task_outputs(
    db_path: Path, run_id: str, task_ids: List[str]
) -> Dict[str, str]:
    """
    Recupera os outputs gravados de uma lista de tarefas concluídas,
    para injeção nas tarefas dependentes.
    """
    return await asyncio.to_thread(_sync_get_task_outputs, db_path, run_id, task_ids)


def _sync_record_task_telemetry(
    db_path: Path,
    run_id: str,
    task_id: str,
    *,
    session_id: Optional[str] = None,
    model: Optional[str] = None,
    tokens_in: Optional[int] = None,
    tokens_out: Optional[int] = None,
    cache_read: Optional[int] = None,
    cache_write: Optional[int] = None,
    cost_usd: Optional[float] = None,
    started_at: Optional[str] = None,
    finished_at: Optional[str] = None,
    track: Optional[str] = None,
    cwd: Optional[str] = None,
    usage: Optional[Dict[str, Any]] = None,
) -> None:
    if usage:
        if tokens_in is None:
            tokens_in = usage.get("input_tokens") if "input_tokens" in usage else usage.get("tokens_in")
        if tokens_out is None:
            tokens_out = usage.get("output_tokens") if "output_tokens" in usage else usage.get("tokens_out")
        if cache_read is None:
            cache_read = usage.get("cache_read_input_tokens") if "cache_read_input_tokens" in usage else usage.get("cache_read")
        if cache_write is None:
            cache_write = usage.get("cache_creation_input_tokens") if "cache_creation_input_tokens" in usage else usage.get("cache_write")
        if cost_usd is None:
            cost_usd = usage.get("total_cost_usd") if "total_cost_usd" in usage else usage.get("cost_usd")
        if session_id is None:
            session_id = usage.get("session_id")
        if model is None:
            model = usage.get("model")

    updates = []
    params: List[Any] = []
    now = _now_iso()

    if session_id is not None:
        updates.append("session_id = ?")
        params.append(session_id)
    if model is not None:
        updates.append("model = ?")
        params.append(model)
    if tokens_in is not None:
        updates.append("tokens_in = ?")
        params.append(tokens_in)
    if tokens_out is not None:
        updates.append("tokens_out = ?")
        params.append(tokens_out)
    if cache_read is not None:
        updates.append("cache_read = ?")
        params.append(cache_read)
    if cache_write is not None:
        updates.append("cache_write = ?")
        params.append(cache_write)
    if cost_usd is not None:
        updates.append("cost_usd = ?")
        params.append(cost_usd)
    if started_at is not None:
        updates.append("started_at = ?")
        params.append(started_at)
    if finished_at is not None:
        updates.append("finished_at = ?")
        params.append(finished_at)
    if track is not None:
        updates.append("track = ?")
        params.append(track)
    if cwd is not None:
        updates.append("cwd = ?")
        params.append(cwd)

    updates.append("updated_at = ?")
    params.append(now)

    params.extend([run_id, task_id])
    sql = f"UPDATE tasks SET {', '.join(updates)} WHERE run_id = ? AND task_id = ?"
    with _get_connection(db_path) as conn:
        conn.execute(sql, params)
        conn.commit()


async def record_task_telemetry(
    db_path: Path,
    run_id: str,
    task_id: str,
    *,
    session_id: Optional[str] = None,
    model: Optional[str] = None,
    tokens_in: Optional[int] = None,
    tokens_out: Optional[int] = None,
    cache_read: Optional[int] = None,
    cache_write: Optional[int] = None,
    cost_usd: Optional[float] = None,
    started_at: Optional[str] = None,
    finished_at: Optional[str] = None,
    track: Optional[str] = None,
    cwd: Optional[str] = None,
    usage: Optional[Dict[str, Any]] = None,
) -> None:
    """
    Grava métricas de telemetria (tokens, custo, session_id, modelo, timestamps)
    em uma tarefa existente.
    """
    await asyncio.to_thread(
        _sync_record_task_telemetry,
        db_path,
        run_id,
        task_id,
        session_id=session_id,
        model=model,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        cache_read=cache_read,
        cache_write=cache_write,
        cost_usd=cost_usd,
        started_at=started_at,
        finished_at=finished_at,
        track=track,
        cwd=cwd,
        usage=usage,
    )


# Alias para compatibilidade
update_task_telemetry = record_task_telemetry


def _sync_upsert_run(
    db_path: Path,
    run_id: str,
    *,
    demand: Optional[str] = None,
    status: Optional[str] = None,
    repo_path: Optional[str] = None,
    base_ref: Optional[str] = None,
) -> Dict[str, Any]:
    now = _now_iso()
    with _get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO runs (run_id, demand, status, repo_path, base_ref, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(run_id) DO UPDATE SET
                demand = COALESCE(excluded.demand, runs.demand),
                status = COALESCE(excluded.status, runs.status),
                repo_path = COALESCE(excluded.repo_path, runs.repo_path),
                base_ref = COALESCE(excluded.base_ref, runs.base_ref),
                updated_at = excluded.updated_at
            """,
            (run_id, demand, status or "pending", repo_path, base_ref, now, now),
        )
        conn.commit()

        cursor = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,))
        row = cursor.fetchone()
        return dict(row) if row else {}


async def upsert_run(
    db_path: Path,
    run_id: str,
    *,
    demand: Optional[str] = None,
    status: Optional[str] = None,
    repo_path: Optional[str] = None,
    base_ref: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Cria ou atualiza os metadados de uma run na tabela `runs`.
    """
    return await asyncio.to_thread(
        _sync_upsert_run,
        db_path,
        run_id,
        demand=demand,
        status=status,
        repo_path=repo_path,
        base_ref=base_ref,
    )


def _sync_get_run(db_path: Path, run_id: str) -> Optional[Dict[str, Any]]:
    with _get_connection(db_path) as conn:
        cursor = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,))
        row = cursor.fetchone()
        return dict(row) if row else None


async def get_run(db_path: Path, run_id: str) -> Optional[Dict[str, Any]]:
    """
    Retorna os dados de uma run pelo seu id, ou None se não existir.
    """
    return await asyncio.to_thread(_sync_get_run, db_path, run_id)


# Aliases para compatibilidade
create_or_update_run = upsert_run
save_run = upsert_run


def _sync_add_message(db_path: Path, run_id: str, role: str, content: str) -> None:
    now = _now_iso()
    with _get_connection(db_path) as conn:
        conn.execute(
            "INSERT INTO messages (run_id, role, content, created_at) VALUES (?, ?, ?, ?)",
            (run_id, role, content, now),
        )
        conn.commit()


async def add_message(db_path: Path, run_id: str, role: str, content: str) -> None:
    """Adiciona uma mensagem ao histórico da sessão."""
    await asyncio.to_thread(_sync_add_message, db_path, run_id, role, content)


def _sync_get_messages(db_path: Path, run_id: str) -> List[Dict[str, Any]]:
    with _get_connection(db_path) as conn:
        cursor = conn.execute(
            "SELECT * FROM messages WHERE run_id = ? ORDER BY created_at ASC",
            (run_id,),
        )
        return [dict(row) for row in cursor.fetchall()]


async def get_messages(db_path: Path, run_id: str) -> List[Dict[str, Any]]:
    """Retorna o histórico de mensagens de uma sessão."""
    return await asyncio.to_thread(_sync_get_messages, db_path, run_id)
