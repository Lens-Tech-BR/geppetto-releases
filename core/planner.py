"""
Módulo de planejamento e decomposição de demandas em DAG de tarefas.
Utiliza o Claude Opus via Claude CLI (claude -p) para gerar o plano estritamente em JSON.
"""

import asyncio
import json
from pathlib import Path
import re
import shutil
from typing import Any, Dict, List, Optional

from geppetto_app.catalog import TASK_TYPES

# Mesma taxonomia de tipos de tarefa do app desktop, mas com roteamento fixo: o motor legado tem só
# dois papéis (a CLI e o modelo de cada um vêm do config.yaml) e não usa catálogo nem histórico.
LEGACY_AGENT_BY_TYPE = {
    "complex_impl": "sonnet", "small_change": "sonnet", "frontend": "sonnet", "tests": "sonnet",
    "debugging": "sonnet", "refactor": "sonnet", "review": "sonnet",
    "research": "gemini", "docs": "gemini", "large_codebase": "gemini",
}
_TASK_TYPE_ENUM = " | ".join(f'"{key}"' for key in TASK_TYPES)
_TASK_TYPE_ROUTES = "\n".join(
    f"  * \"{key}\" ({label}) → '{LEGACY_AGENT_BY_TYPE[key]}'" for key, label in TASK_TYPES.items()
)

PLANNER_SYSTEM_PROMPT = """Você é um arquiteto orquestrador de tarefas para um sistema multi-agentes e interage com o usuário como um assistente inteligente.
Sua responsabilidade é responder às perguntas do usuário e, quando necessário, gerar um Grafo Acíclico Dirigido (DAG) de tarefas para os agentes.

Você dispõe de dois papéis de agente configuráveis pelo usuário:
1. 'sonnet': identificador interno do agente principal, indicado para código, implementação e revisão técnica.
2. 'gemini': identificador interno do agente geral, indicado para pesquisa, síntese, documentação e análise.
Os nomes são identificadores legados de roteamento e não determinam a CLI nem o modelo usado.

REGRAS OBRIGATÓRIAS:
- Responda ESTRITAMENTE em formato JSON puro. Não inclua nenhuma saudação, introdução, comentário ou texto explicativo antes ou depois do JSON.
- O formato deve ser um objeto JSON com a seguinte estrutura exata:
{
  "response": "Sua resposta conversacional para o usuário (em markdown).",
  "tasks": [
    {
      "id": "task_1",
      "agent": "sonnet" | "gemini",
      "kind": "code" | "text",
      "task_type": """ + _TASK_TYPE_ENUM + """,
      "depends_on": [],
      "prompt": "Instrução clara, completa e autocontida para o agente realizar esta tarefa."
    }
  ]
}
- O campo 'tasks' pode ser uma lista vazia [] caso você esteja apenas respondendo uma dúvida sem necessidade de delegar tarefas.
- O campo 'kind' define a natureza da tarefa:
  * "code": tarefas de escrita, modificação, testes ou revisão técnica de código e arquivos de repositório (executadas em git worktrees isolados).
  * "text": tarefas puramente analíticas, levantamento, pesquisa ou documentação descritiva (executadas no repositório em modo leitura, sem worktree).
- O campo 'task_type' classifica a tarefa; escolha o 'agent' por ele:
""" + _TASK_TYPE_ROUTES + """
- O campo 'depends_on' deve conter uma lista com os 'id's das tarefas das quais esta depende. Se não houver dependências, use [].
- Tarefas independentes devem ter 'depends_on': [] para que possam rodar em paralelo.
- Nunca crie dependências circulares.
- Cada agente trabalha em uma sessão isolada; seu 'prompt' deve fornecer todas as instruções necessárias para o agente cumprir sua parte.
"""


def _extract_json_from_text(text: str) -> str:
    """
    Remove blocos de formatação markdown (```json ... ```) ou texto ao redor,
    garantindo que o JSON em formato de lista seja extraído.
    """
    cleaned = text.strip()

    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
        cleaned = cleaned.strip()

    start_idx = cleaned.find("[")
    end_idx = cleaned.rfind("]")

    if start_idx != -1 and end_idx != -1 and end_idx > start_idx:
        return cleaned[start_idx : end_idx + 1]

    return cleaned


def _validate_dag(tasks: List[Dict[str, Any]]) -> None:
    """
    Valida a estrutura do plano retornado:
    - Garante presença dos campos obrigatórios.
    - Garante agentes válidos ('sonnet' ou 'gemini').
    - Garante kind válido ('code' ou 'text'), atribuindo default 'text' se ausente.
    - Garante task_type da taxonomia comum com o app desktop, quando presente (opcional).
    - Garante que dependências apontem para tarefas existentes e sem ciclos.
    """
    if not isinstance(tasks, list) or not tasks:
        raise ValueError("O plano gerado deve ser uma lista não-vazia de tarefas.")

    task_ids = set()
    for idx, task in enumerate(tasks):
        if not isinstance(task, dict):
            raise ValueError(f"Item #{idx} no plano não é um objeto JSON válido.")

        for required_field in ("id", "agent", "depends_on", "prompt"):
            if required_field not in task:
                raise ValueError(
                    f"Tarefa #{idx} está incompleta. Campo obrigatório ausente: '{required_field}'"
                )

        task_id = str(task["id"])
        if task_id in task_ids:
            raise ValueError(f"Identificador de tarefa duplicado: '{task_id}'")
        task_ids.add(task_id)

        agent = str(task["agent"]).lower()
        if agent not in ("sonnet", "gemini"):
            raise ValueError(
                f"Agente inválido na tarefa '{task_id}': '{agent}'. Permitidos: 'sonnet', 'gemini'."
            )

        kind = str(task.get("kind", "text")).lower()
        if kind not in ("code", "text"):
            raise ValueError(
                f"Tipo (kind) inválido na tarefa '{task_id}': '{kind}'. Permitidos: 'code', 'text'."
            )
        task["kind"] = kind

        if task.get("task_type") is not None:
            task_type = str(task["task_type"]).lower()
            if task_type not in TASK_TYPES:
                raise ValueError(
                    f"task_type inválido na tarefa '{task_id}': '{task_type}'. "
                    f"Permitidos: {', '.join(TASK_TYPES)}."
                )
            task["task_type"] = task_type

        if not isinstance(task["depends_on"], list):
            raise ValueError(f"O campo 'depends_on' da tarefa '{task_id}' deve ser uma lista.")

    for task in tasks:
        task_id = str(task["id"])
        for dep in task["depends_on"]:
            if dep not in task_ids:
                raise ValueError(
                    f"Tarefa '{task_id}' depende de '{dep}', que não existe no plano."
                )
            if dep == task_id:
                raise ValueError(f"A tarefa '{task_id}' não pode depender de si mesma.")


async def generate_plan(
    messages: List[Dict[str, str]],
    command: str = "claude",
    model: str = "opus",
    plan_output_path: Optional[Path] = None,
    timeout_seconds: Optional[int] = 300,
) -> tuple[str, List[Dict[str, Any]]]:
    """
    Chama o modelo orquestrador via CLI para interagir e gerar o DAG.
    Retorna uma tupla: (resposta_conversacional, lista_de_tarefas).
    """
    history_text = ""
    for msg in messages:
        role = "USUÁRIO" if msg.get("role") == "user" else "ORQUESTRADOR"
        history_text += f"[{role}]:\n{msg.get('content')}\n\n"

    full_prompt = (
        f"{PLANNER_SYSTEM_PROMPT}\n\n"
        f"HISTÓRICO DA CONVERSA:\n{history_text}\n"
        "LEMBRE-SE: Retorne única e exclusivamente o objeto JSON contendo 'response' e 'tasks'."
    )

    cmd = [command, "-p", full_prompt, "--output-format", "json"]
    if model != "default":
        cmd.extend(["--model", model])

    executable = shutil.which(cmd[0])
    if executable:
        cmd[0] = executable

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    try:
        if timeout_seconds:
            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                proc.communicate(), timeout=float(timeout_seconds)
            )
        else:
            stdout_bytes, stderr_bytes = await proc.communicate()
    except asyncio.TimeoutError:
        try:
            proc.kill()
            await proc.wait()
        except Exception:
            pass
        raise TimeoutError(
            f"Timeout no planejamento via Claude CLI após {timeout_seconds} segundos."
        )

    stdout_text = stdout_bytes.decode("utf-8", errors="replace").strip()
    stderr_text = stderr_bytes.decode("utf-8", errors="replace").strip()

    if proc.returncode != 0:
        error_msg = stderr_text or stdout_text or f"Código de saída {proc.returncode}"
        raise RuntimeError(f"Erro ao executar CLI para planejamento: {error_msg}")

    import logging
    logger = logging.getLogger("geppetto.planner")
    logger.info("Saída bruta da CLI: %s", stdout_text)

    # Extrai o payload JSON da saída da CLI
    json_text = stdout_text
    start_brace = stdout_text.find("{")
    end_brace = stdout_text.rfind("}")
    if start_brace != -1 and end_brace != -1 and end_brace > start_brace:
        json_text = stdout_text[start_brace : end_brace + 1]

    try:
        raw_json = json.loads(json_text)
        
        # O agy (Gemini) embrulha a saída num JSON de controle {"response": "...", "usage": ...}
        if isinstance(raw_json, dict) and "response" in raw_json and "status" in raw_json:
            stdout_text = raw_json["response"]
            try:
                response_data = json.loads(stdout_text)
            except json.JSONDecodeError:
                match = re.search(r"(\{.*\})", stdout_text.strip(), re.DOTALL)
                if match:
                    response_data = json.loads(match.group(1))
                else:
                    response_data = {"tasks": []}
        else:
            response_data = raw_json
            
    except json.JSONDecodeError:
        try:
            # Fallback
            match = re.search(r"(\{.*\})", stdout_text.strip(), re.DOTALL)
            if match:
                response_data = json.loads(match.group(1))
            else:
                response_data = {"tasks": []}
        except Exception:
            response_data = {"tasks": []}

    payload = response_data

    if not isinstance(payload, dict):
        payload = {"response": str(payload), "tasks": []}

    # Em caso da CLI envelopar a resposta (ex: claude cli retornando um 'result' com a string de saída)
    if "result" in payload and isinstance(payload["result"], str):
        inner_candidate = _extract_json_from_text(payload["result"])
        try:
            inner_payload = json.loads(inner_candidate)
            # Se conseguiu parsear o objeto esperado, substitui
            if isinstance(inner_payload, dict) and "tasks" in inner_payload:
                payload = inner_payload
        except Exception:
            pass

    response_text = payload.get("response", "")
    if not isinstance(response_text, str):
        try:
            response_text = json.dumps(response_text, ensure_ascii=False)
        except Exception:
            response_text = str(response_text)
            
    tasks = payload.get("tasks", [])

    if not isinstance(tasks, list):
        raise ValueError("O campo 'tasks' do JSON retornado não é uma lista.")

    # Validação estrutural do DAG (só se houver tasks)
    if tasks:
        _validate_dag(tasks)

    # Persiste em plan.json (salva o array de tasks para compatibilidade visual ou debug)
    if plan_output_path:
        plan_output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(plan_output_path, "w", encoding="utf-8") as f:
            json.dump(tasks, f, indent=2, ensure_ascii=False)

    return response_text, tasks
