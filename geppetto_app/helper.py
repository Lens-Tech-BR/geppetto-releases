"""
Executável auxiliar (console), chamado pelos próprios CLIs — nunca pelo usuário:

    geppetto-helper mcp [<workspace_id>]    servidor MCP stdio "geppetto" do orquestrador
    geppetto-helper statusline <agent_id>   statusLine do Claude Code: repassa usage ao app

Ambos falam com o backend do app por HTTP em 127.0.0.1 (GEPPETTO_URL + GEPPETTO_TOKEN no ambiente).
Sem <workspace_id> é a entrada global do agy: o workspace vem de GEPPETTO_WORKSPACE_ID e as
ferramentas só aparecem para o orquestrador (GEPPETTO_ROLE) — agentes e agy fora do app não as veem.
Só usa a biblioteca padrão para abrir rápido — o statusLine roda a cada atualização da TUI. A
taxonomia de tipos de tarefa vem de `catalog.py` e os textos do papel, de `prompts.py` (ambos só
biblioteca padrão).
"""

import json
import os
import sys
import threading
import urllib.error
import urllib.request
import copy
from typing import Any

from .catalog import COMPLEXITY_CRITERIA, DIFFICULTIES, TASK_TYPES
from .prompts import INSTRUCTIONS  # noqa: F401 - alias pt-BR (testes e compatibilidade)
from .prompts import get as prompt_text

SERVER_NAME = "geppetto"
SERVER_VERSION = "0.10.0"

TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_executors",
        "description": (
            "Lista os agentes para comparar: capacidades do catálogo (strengths, avoid_for, power, "
            "cost, speed, context_k, shell) com a configuração do usuário por cima, histórico por tipo "
            "de tarefa, falhas desta sessão, o ranking e as 3 escolhas (choices) por tipo e o limite de paralelismo."
        ),
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "spawn_agents",
        "description": (
            "Abre um ou mais subagentes, cada um num painel de terminal próprio e visível ao usuário. "
            "Retorna os agent_id. Tarefas sem depends_on rodam em paralelo."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "agents": {
                    "type": "array",
                    "minItems": 1,
                    "items": {
                        "type": "object",
                        "properties": {
                            "executor": {"type": "string", "description": "id de um agente de list_executors"},
                            "prompt": {
                                "type": "string",
                                "description": (
                                    "Instrução completa e autocontida: contexto, arquivos/símbolos mapeados, "
                                    "contrato exato se houver agentes paralelos acoplados, o que NÃO mexer e "
                                    "testes novos + existentes (não-regressão)"
                                ),
                            },
                            "title": {"type": "string", "description": "Título curto do painel"},
                            "ref": {"type": "string", "description": "Apelido local para depends_on dentro deste lote"},
                            "depends_on": {"type": "array", "items": {"type": "string"},
                                           "description": "refs deste lote ou agent_ids existentes"},
                            "isolate": {"type": "boolean", "description": "Roda num git worktree próprio"},
                            "task_type": {"type": "string", "enum": list(TASK_TYPES),
                                          "description": "Tipo da tarefa (taxonomia de list_executors)"},
                            "difficulty": {"type": "string", "enum": list(DIFFICULTIES),
                                           "description": "Dificuldade estimada da tarefa"},
                            "complexity": {
                                "type": "object",
                                "description": "Pontuação da demanda (0 a 2 por critério); o app calcula a difficulty",
                                "properties": {key: {"type": "integer", "minimum": 0, "maximum": 2}
                                               for key in COMPLEXITY_CRITERIA},
                                "required": list(COMPLEXITY_CRITERIA),
                                "additionalProperties": False,
                            },
                            "reason": {"type": "string", "description": (
                                "Por que este agente: tipo, dificuldade, contexto e o que o fez vencer "
                                "os outros (força, custo, histórico). Aparece no painel do agente.")},
                            "retry_of": {"type": "string",
                                         "description": "agent_id da tentativa anterior, ao refazer uma tarefa"},
                        },
                        "required": ["executor", "prompt", "task_type", "reason"],
                    },
                }
            },
            "required": ["agents"],
        },
    },
    {
        "name": "wait_agents",
        "description": (
            "Aguarda subagentes terminarem o turno e devolve status e resultado de cada um. "
            "mode='all' (padrão) espera todos; mode='any' retorna no primeiro. Sem agent_ids, espera todos do workspace. "
            "Cada agente traz `denied` (o que o CLI negou) e, com needs_user, `question` e `attention_kind` ('trust' = confiança de pasta: a espera segue até o usuário aceitar ou o prazo vencer; avise no chat e chame de novo)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "agent_ids": {"type": "array", "items": {"type": "string"}},
                "mode": {"type": "string", "enum": ["all", "any"]},
                "timeout_seconds": {"type": "number", "description": "Padrão 600, máximo 1800"},
            },
        },
    },
    {
        "name": "list_agents",
        "description": "Status e resultado atuais de todos os subagentes deste workspace.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "send_to_agent",
        "description": (
            "Envia uma mensagem de acompanhamento a um subagente aberto (ele continua a mesma sessão mantendo o "
            "contexto carregado; preferível para ajustes pontuais em agente idle, reservando novo spawn_agents "
            "com retry_of para agente encerrado ou troca de modelo)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"agent_id": {"type": "string"}, "message": {"type": "string"}},
            "required": ["agent_id", "message"],
        },
    },
    {
        "name": "stop_agent",
        "description": "Encerra um subagente (o processo do CLI é finalizado).",
        "inputSchema": {
            "type": "object",
            "properties": {"agent_id": {"type": "string"}},
            "required": ["agent_id"],
        },
    },
]


# Descrições en das ferramentas, por caminho (`ferramenta` ou `ferramenta.propriedade[.sub]`).
TOOLS_EN: dict[str, str] = {
    "list_executors": (
        "Lists the agents to compare: catalog capabilities (strengths, avoid_for, power, cost, speed, "
        "context_k, shell) with the user's configuration on top, per-task-type history, this session's "
        "failures, the ranking and the 3 choices per type and the parallelism limit."
    ),
    "spawn_agents": (
        "Opens one or more subagents, each in its own terminal panel visible to the user. Returns the "
        "agent_ids. Tasks without depends_on run in parallel."
    ),
    "spawn_agents.agents.executor": "id of an agent from list_executors",
    "spawn_agents.agents.prompt": (
        "Complete, self-contained instruction: context, mapped files/symbols, the exact contract if coupled "
        "parallel agents exist, what NOT to touch, and new + existing tests (non-regression)"
    ),
    "spawn_agents.agents.title": "Short panel title",
    "spawn_agents.agents.ref": "Local alias for depends_on within this batch",
    "spawn_agents.agents.depends_on": "refs from this batch or existing agent_ids",
    "spawn_agents.agents.isolate": "Runs in its own git worktree",
    "spawn_agents.agents.task_type": "Task type (taxonomy from list_executors)",
    "spawn_agents.agents.difficulty": "Estimated task difficulty",
    "spawn_agents.agents.complexity": "Demand score (0 to 2 per criterion); the app computes the difficulty",
    "spawn_agents.agents.reason": (
        "Why this agent: type, difficulty, context and what made it beat the others (strength, cost, "
        "history). Shown in the agent's panel."
    ),
    "spawn_agents.agents.retry_of": "agent_id of the previous attempt, when redoing a task",
    "wait_agents": (
        "Waits for subagents to finish their turn and returns each one's status and result. mode='all' "
        "(default) waits for all; mode='any' returns on the first. Without agent_ids, waits for every agent in "
        "the workspace. Each agent carries `denied` (what the CLI denied) and, with needs_user, `question` and "
        "`attention_kind` ('trust' = folder trust: the wait continues until the user accepts or the deadline "
        "passes; tell them in the chat and call again)."
    ),
    "wait_agents.timeout_seconds": "Default 600, maximum 1800",
    "list_agents": "Current status and result of all subagents in this workspace.",
    "send_to_agent": (
        "Sends a follow-up message to an open subagent (it continues the same session with its context "
        "loaded; preferable for targeted adjustments on an idle agent, reserving a new spawn_agents with "
        "retry_of for a closed agent or a model switch)."
    ),
    "stop_agent": "Stops a subagent (the CLI process is terminated).",
}


def _lang() -> str:
    return "en" if os.environ.get("GEPPETTO_LANG", "") == "en" else "pt-BR"


def _tr(pt: str, en: str) -> str:
    return en if _lang() == "en" else pt


def tools_for(lang: str = "pt-BR") -> list[dict[str, Any]]:
    """Ferramentas MCP com as descrições no idioma (pt-BR = `TOOLS` como está)."""
    if lang != "en":
        return TOOLS
    out = copy.deepcopy(TOOLS)

    def walk(node: Any, path: str) -> None:
        if not isinstance(node, dict):
            return
        if path in TOOLS_EN and isinstance(node.get("description"), str):
            node["description"] = TOOLS_EN[path]
        for key, child in (node.get("properties") or {}).items():
            walk(child, f"{path}.{key}")
        if isinstance(node.get("items"), dict):
            walk(node["items"], path)

    for tool in out:
        name = tool["name"]
        if name in TOOLS_EN:
            tool["description"] = TOOLS_EN[name]
        walk(tool.get("inputSchema") or {}, name)
    return out


class BackendError(Exception):
    pass


def _request(method: str, path: str, body: dict | None = None, timeout: float = 30) -> Any:
    base = os.environ.get("GEPPETTO_URL", "").rstrip("/")
    token = os.environ.get("GEPPETTO_TOKEN", "")
    if not base:
        raise BackendError(_tr("GEPPETTO_URL ausente: o auxiliar deve ser iniciado pelo app Geppetto.",
                               "GEPPETTO_URL is missing: the helper must be started by the Geppetto app."))
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        base + path, data=data, method=method,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                 "X-Geppetto-Agent": os.environ.get("GEPPETTO_AGENT_ID", "")},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8") or "null")
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode("utf-8")).get("detail")
        except Exception:  # noqa: BLE001
            detail = None
        raise BackendError(str(detail or f"HTTP {exc.code}")) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise BackendError(_tr(f"App Geppetto inacessível: {exc}", f"Geppetto app unreachable: {exc}")) from exc


def _wait_max() -> float:
    try:
        return min(float(os.environ.get("GEPPETTO_WAIT_MAX") or 1800), 1800)
    except ValueError:
        return 1800


def call_tool(workspace_id: str, name: str, args: dict[str, Any]) -> Any:
    ws = f"/mcp/{workspace_id}"
    if name == "list_executors":
        return _request("GET", f"{ws}/executors")
    if name == "spawn_agents":
        return _request("POST", f"{ws}/spawn", {"agents": args.get("agents") or []})
    if name == "wait_agents":
        timeout = min(float(args.get("timeout_seconds") or 600), _wait_max())
        return _request("POST", f"{ws}/wait", {**args, "timeout_seconds": timeout}, timeout=timeout + 60)
    if name == "list_agents":
        return _request("GET", f"{ws}/agents")
    if name == "send_to_agent":
        return _request("POST", f"{ws}/send", args)
    if name == "stop_agent":
        return _request("POST", f"{ws}/kill", args)
    raise BackendError(_tr(f"Ferramenta desconhecida: {name}", f"Unknown tool: {name}"))


def handle_message(workspace_id: str, msg: dict[str, Any], exposed: bool = True) -> dict[str, Any] | None:
    """
    Processa uma mensagem JSON-RPC do cliente MCP. Notificações não têm resposta.
    `exposed=False`: servidor sem ferramentas (entrada global do agy fora de um orquestrador).
    """
    method = msg.get("method")
    msg_id = msg.get("id")
    if msg_id is None:
        return None

    def ok(result: Any) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    if method == "initialize":
        requested = (msg.get("params") or {}).get("protocolVersion") or "2025-06-18"
        info = {
            "protocolVersion": requested,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
        }
        return ok({**info, "instructions": prompt_text("INSTRUCTIONS", os.environ.get("GEPPETTO_LANG", ""))} if exposed else info)
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": tools_for(_lang()) if exposed else []})
    if method == "tools/call":
        params = msg.get("params") or {}
        try:
            if not exposed:
                raise BackendError(_tr("As ferramentas do geppetto são só do orquestrador de uma sessão do app.",
                                       "The geppetto tools belong only to a session orchestrator inside the app."))
            result = call_tool(workspace_id, str(params.get("name")), params.get("arguments") or {})
            text, is_error = json.dumps(result, ensure_ascii=False, indent=2), False
        except BackendError as exc:
            text, is_error = str(exc), True
        return ok({"content": [{"type": "text", "text": text}], "isError": is_error})
    if method in ("resources/list", "prompts/list"):
        return ok({method.split("/")[0]: []})
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": _tr(f"Método não suportado: {method}", f"Unsupported method: {method}")}}


def run_mcp(workspace_id: str | None = None) -> int:
    if workspace_id:
        exposed = True
    else:
        workspace_id = os.environ.get("GEPPETTO_WORKSPACE_ID", "")
        exposed = bool(workspace_id and os.environ.get("GEPPETTO_URL")) and \
            os.environ.get("GEPPETTO_ROLE") == "orchestrator"
    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer
    write_lock = threading.Lock()

    def reply(item: dict[str, Any]) -> None:
        response = handle_message(workspace_id, item, exposed)
        if response is not None:
            data = (json.dumps(response, ensure_ascii=False) + "\n").encode("utf-8")
            with write_lock:
                stdout.write(data)
                stdout.flush()

    # tools/call pode bloquear por muito tempo (wait_agents): cada uma roda na sua thread para
    # que as outras mensagens (stop_agent, list_agents...) continuem sendo atendidas.
    calls: list[threading.Thread] = []
    for raw in stdin:
        line = raw.decode("utf-8", errors="replace").strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        for item in msg if isinstance(msg, list) else [msg]:
            if not isinstance(item, dict):
                continue
            if item.get("method") == "tools/call":
                thread = threading.Thread(target=reply, args=(item,), daemon=True)
                thread.start()
                calls = [t for t in calls if t.is_alive()] + [thread]
            else:
                reply(item)
    for thread in calls:  # stdin fechou: dá um tempo para respostas em andamento
        thread.join(timeout=2)
    return 0


def run_statusline(agent_id: str) -> int:
    raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        payload = {}
    try:
        line = _request("POST", f"/statusline/{agent_id}", payload, timeout=2).get("line", "")
    except (BackendError, AttributeError):
        line = "geppetto · desconectado do app"
    sys.stdout.buffer.write(line.encode("utf-8"))
    sys.stdout.flush()
    return 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if sys.platform == "win32":
        from .winconsole import hide_own_console

        hide_own_console()  # lançado por um processo GUI/desacoplado: a janela de console some na hora
    if args and args[0] == "mcp" and len(args) <= 2:
        return run_mcp(args[1] if len(args) == 2 else None)
    if len(args) == 2 and args[0] == "statusline":
        return run_statusline(args[1])
    if args and args[0] == "apply-update":
        from .self_update import run_apply_update_cli  # tardio: só o aplicador de update precisa disto

        return run_apply_update_cli(args[1:])
    sys.stderr.write("uso: geppetto-helper (mcp [<workspace_id>] | statusline <agent_id> | apply-update ...)\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
