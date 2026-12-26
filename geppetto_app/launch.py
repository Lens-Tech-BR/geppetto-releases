"""
Montagem da linha de comando de cada CLI, por adaptador.

Claude Code recebe um --settings próprio por agente com:
- hooks `http` (SessionStart / UserPromptSubmit / Stop) apontando para o backend do app: é assim
  que o app sabe, sem heurística, quando o agente ficou pronto, voltou a trabalhar e terminou o turno
  (o Stop traz `last_assistant_message`, que vira o resultado da tarefa);
- `statusLine` apontando para o auxiliar, que repassa custo, contexto e rate limits ao app.
O orquestrador também recebe --mcp-config com o servidor `geppetto` (abre subagentes); o agy, que
não aceita MCP por sessão, usa uma entrada global registrada por `ensure_global_mcp`. O orquestrador
Claude ainda recebe o papel no prompt de sistema, sem as ferramentas nativas de subagente, e hooks
PreToolUse (bloqueia edições no projeto) e PostToolUse (lembra o papel após respostas do usuário).
Agentes nunca esperam o usuário: o hook PermissionRequest (Claude) nega e o app relata ao orquestrador.
A pasta de rascunho fica dentro do projeto (.geppetto/tmp/<agent_id>/); agentes não recebem a pasta de sessão em --add-dir.
"""

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from . import agy, catalog, cursor
from .paths import helper_argv, helper_env, helper_shell_command
from .prompts import developer_instructions, orchestrator_role
from .secure_fs import ensure_private_dir, write_private_text
from .settings import Provider, _run, is_codex, resolve_command
from .terminal import wrap_for_windows

# Limite de tamanho de argumento em shims .cmd (cmd.exe no Windows).
MAX_CMD_ARG = 6000
# Limite seguro para argv em POSIX (abaixo dos 128 KB do MAX_ARG_STRLEN do Linux).
MAX_ARGV_BYTES = 100_000
# Instrução curta para Claude Code quando a tarefa vai via --append-system-prompt-file.
CLAUDE_SYSTEM_PROMPT_INSTRUCTION = "Execute a tarefa do Geppetto descrita nas suas instrucoes de sistema."
# Teto de cada wait_agents de um orquestrador agy (o timeout de ferramenta MCP dele não é conhecido).
AGY_WAIT_MAX_SECONDS = 120


@lru_cache(maxsize=16)
def _codex_help(command: str) -> str:
    return _run(resolve_command(command) or command, ["--help"], timeout=10)


def _codex_supports_no_daemon(command: str) -> bool:
    return "--no-daemon" in _codex_help(command)


@dataclass
class LaunchSpec:
    argv: list[str]
    env: dict[str, str | None]  # None = remover do ambiente herdado
    prompt_in_argv: bool  # False = o app cola o prompt no terminal quando o CLI estiver pronto
    prompt_echo: str | None = None  # o texto que o CLI vai ecoar como prompt (p/ extrair a resposta)


@dataclass
class LaunchContext:
    agent_id: str
    workspace_id: str
    role: str  # orchestrator | executor | session
    model: str
    cwd: str
    session_dir: Path
    base_url: str
    token: str
    permission_mode: str
    prompt: str | None = None
    resume_session_id: str | None = None
    auto_mode: bool = False  # usa os auto_args da IA: o CLI não para pedindo confirmação
    name: str | None = None  # slug-N: nome de exibição da sessão no CLI (Claude: --name)
    effort: str | None = None  # Claude: --effort; Codex: -c model_reasoning_effort
    language: str = ""  # idioma efetivo dos prompts ("pt-BR" | "en"; vazio = pt-BR)
    extra_instructions: str = ""  # instruções extras do usuário para o orquestrador
    remote_control: bool = False  # Claude (orquestrador): abre já com --remote-control (estava ligado)


def _hook(ctx: LaunchContext, event: str, matcher: str = "") -> list[dict]:
    return [{
        **({"matcher": matcher} if matcher else {}),
        "hooks": [{
            "type": "http",
            "url": f"{ctx.base_url}/hook/{ctx.agent_id}/{event}",
            "headers": {"Authorization": f"Bearer {ctx.token}"},
            "timeout": 10,
        }]
    }]


def claude_settings(ctx: LaunchContext) -> dict:
    hooks = {
        "SessionStart": _hook(ctx, "SessionStart"),
        "UserPromptSubmit": _hook(ctx, "UserPromptSubmit"),
        "Stop": _hook(ctx, "Stop"),
        "Notification": _hook(ctx, "Notification"),
    }
    if ctx.role in ("orchestrator", "session"):
        # AskUserQuestion/ExitPlanMode: o app avisa que precisa do usuário (orquestrador e sessão avulsa).
        # Respostas em `manager.hook_reply`: só o orquestrador nega edições no projeto e recebe o lembrete do papel.
        ask = _hook(ctx, "PreToolUse", "AskUserQuestion|ExitPlanMode")
        hooks["PreToolUse"] = (
            _hook(ctx, "PreToolUse", "Edit|Write|MultiEdit|NotebookEdit") + ask
            if ctx.role == "orchestrator" else ask
        )
        hooks["PostToolUse"] = _hook(ctx, "PostToolUse", "AskUserQuestion|ExitPlanMode")
    elif ctx.role == "executor":
        # Dispara quando o Claude Code mostraria o diálogo de permissão: `manager.hook_reply` nega (o app
        # relata a negação ao orquestrador) em vez de deixar o executor parado esperando o usuário.
        hooks["PermissionRequest"] = _hook(ctx, "PermissionRequest")
    return {
        "statusLine": {
            "type": "command",
            "command": helper_shell_command("statusline", ctx.agent_id),
            "padding": 0,
            # Sem refreshInterval: o Claude Code só roda o comando em eventos (mensagem nova, /compact…).
            # Um timer criaria um geppetto-helper.exe a cada N s por agente, mesmo parado — padrão que
            # EDRs (SentinelOne) tratam como suspeito. Ver docs/EDR.md §2.5.
        },
        "hooks": hooks,
    }


def mcp_config(ctx: LaunchContext) -> dict:
    argv = helper_argv()
    return {
        "mcpServers": {
            "geppetto": {
                "type": "stdio",
                "command": argv[0],
                "args": [*argv[1:], "mcp", ctx.workspace_id],
                "env": {
                    "GEPPETTO_URL": ctx.base_url,
                    "GEPPETTO_TOKEN": ctx.token,
                    "GEPPETTO_AGENT_ID": ctx.agent_id,
                    "GEPPETTO_LANG": ctx.language,
                    **helper_env(),
                },
            }
        }
    }


def gemini_mcp_settings(ctx: LaunchContext) -> dict:
    """settings.json de sessão do Gemini CLI com só o MCP `geppetto` (ESTIMADO: formato `mcpServers` da doc do Gemini)."""
    server = mcp_config(ctx)["mcpServers"]["geppetto"]
    server.pop("type", None)
    server["trust"] = True  # sem confirmar cada chamada das ferramentas do próprio app
    server["timeout"] = 3_600_000  # ms: wait_agents pode bloquear por muito tempo
    return {"mcpServers": {"geppetto": server}}


def ensure_global_mcp(provider: Provider) -> None:
    """Registra o servidor `geppetto` na configuração global do CLI (agy, Cursor) antes de ele orquestrar."""
    if not provider.mcp_args and provider.adapter == "generic" and catalog.command_key(provider.command) == "cursor":
        cursor.register_mcp(helper_argv(), helper_env())
        return
    if not provider.mcp_global:
        return
    path = resolve_command(provider.command)
    if not path:
        raise FileNotFoundError(f"'{provider.command}' não foi encontrado.")
    agy.register_mcp(path, helper_argv(), helper_env())


def _write_text(path: Path, text: str) -> str:
    ensure_private_dir(path.parent)
    write_private_text(path, text)
    return str(path)


def _write_json(path: Path, data: dict) -> str:
    return _write_text(path, json.dumps(data, indent=2, ensure_ascii=False))


def _base_env(ctx: LaunchContext, provider: Provider) -> dict[str, str | None]:
    env = {
        "GEPPETTO_URL": ctx.base_url,
        "GEPPETTO_TOKEN": ctx.token,
        "GEPPETTO_AGENT_ID": ctx.agent_id,
        "GEPPETTO_WORKSPACE_ID": ctx.workspace_id,
        # O MCP global do agy é visto por todo agy: o auxiliar só expõe ferramentas ao orquestrador.
        "GEPPETTO_ROLE": ctx.role,
        "GEPPETTO_LANG": ctx.language,
        # Sessão aninhada: se o app for aberto de dentro de um Claude Code, o filho não deve herdar.
        "CLAUDECODE": None,
    }
    env.update(provider.env)
    return env


def _fits_argv(prompt: str, via_cmd_shim: bool) -> bool:
    if via_cmd_shim:
        if len(prompt) > MAX_CMD_ARG or "\n" in prompt or "\r" in prompt:
            return False
        return not any(c in prompt for c in '"%^&|<>')
    return len(prompt.encode("utf-8")) <= MAX_ARGV_BYTES


def build_launch(provider: Provider, ctx: LaunchContext) -> LaunchSpec:
    path = resolve_command(provider.command)
    if not path:
        raise FileNotFoundError(
            f"'{provider.command}' não foi encontrado. Ajuste o comando da IA '{provider.name}' "
            "em Configurações → IAs instaladas."
        )
    via_cmd_shim = path.lower().endswith((".cmd", ".bat"))
    prompt_arg: str | None = None
    system_prompt_file: str | None = None
    in_argv = False

    if ctx.prompt:
        if _fits_argv(ctx.prompt, via_cmd_shim):
            prompt_arg = ctx.prompt
            in_argv = True
        elif provider.adapter == "claude":
            # Claude que não cabe no argv: grava a tarefa em task.md e passa via --append-system-prompt-file
            task_file = ctx.session_dir / "task.md"
            task_file.parent.mkdir(parents=True, exist_ok=True)
            task_file.write_text(ctx.prompt, encoding="utf-8")
            system_prompt_file = str(task_file)
            prompt_arg = CLAUDE_SYSTEM_PROMPT_INSTRUCTION
            in_argv = True
        else:
            # Outros CLIs que não cabem no argv: o app cola o prompt no terminal quando o CLI fica pronto
            prompt_arg = None
            in_argv = False

    if provider.adapter == "claude":
        args, env = _claude_args(provider, ctx, prompt_arg, via_cmd_shim, system_prompt_file)
    else:
        args, env, in_argv = _generic_args(provider, ctx, prompt_arg)

    prompt_echo = prompt_arg if in_argv else ctx.prompt
    return LaunchSpec(argv=wrap_for_windows(path, args), env=env, prompt_in_argv=in_argv,
                      prompt_echo=prompt_echo)


def _claude_args(
    provider: Provider,
    ctx: LaunchContext,
    prompt_arg: str | None,
    via_cmd_shim: bool,
    system_prompt_file: str | None = None,
) -> tuple[list[str], dict[str, str | None]]:
    args = list(provider.args)
    if ctx.model and ctx.model != "default":
        args += ["--model", ctx.model]
    args += ["--settings", _write_json(ctx.session_dir / "settings.json", claude_settings(ctx))]
    env = _base_env(ctx, provider)
    env.update(helper_env())

    if ctx.name:
        args += ["--name", ctx.name]
    if ctx.effort:
        args.append("--effort=" + ctx.effort)  # com "=": o argumento solto viraria prompt
    auto = ctx.auto_mode and bool(provider.auto_args)
    if auto:
        args += provider.auto_args
    if ctx.role == "orchestrator":
        # Formas com "=": --mcp-config e --allowedTools são variádicos e engoliriam o prompt.
        args.append("--mcp-config=" + _write_json(ctx.session_dir / "mcp.json", mcp_config(ctx)))
        # Ferramentas do próprio geppetto não pedem permissão: abrir painéis é o trabalho dele.
        args.append("--allowedTools=mcp__geppetto")
        # O papel vai no prompt de sistema: as `instructions` do MCP são truncadas e têm pouca autoridade.
        # Sempre com "=" (o argumento solto viraria prompt); o cmd.exe dos shims quebra em quebras de linha.
        role = orchestrator_role(ctx.language, ctx.cwd, ctx.extra_instructions, addendum=True)
        if via_cmd_shim:
            args.append("--append-system-prompt-file=" + _write_text(ctx.session_dir / "role.md", role))
        else:
            args.append("--append-system-prompt=" + role)
        # Os subagentes desta sessão são os executores do Geppetto (spawn_agents).
        args.append("--disallowedTools=Agent,Task,Workflow")
        if ctx.remote_control:
            # Valor opcional: sempre com "=" (solto, engoliria o argumento seguinte).
            args.append("--remote-control=" + (ctx.name or "geppetto"))
        # wait_agents bloqueia enquanto os subagentes trabalham.
        env["MCP_TOOL_TIMEOUT"] = "3600000"
    else:
        if system_prompt_file:
            args.append("--append-system-prompt-file=" + system_prompt_file)
        if not auto and ctx.permission_mode and ctx.permission_mode != "default":
            args += ["--permission-mode", ctx.permission_mode]

    if ctx.resume_session_id:
        args += ["--resume", ctx.resume_session_id]
    if prompt_arg:
        args.append(prompt_arg)
    return args, env


def _fill(template: list[str], values: dict[str, str]) -> list[str]:
    out = []
    for item in template:
        for key, value in values.items():
            item = item.replace("{" + key + "}", value)
        out.append(item)
    return out


def _generic_args(
    provider: Provider,
    ctx: LaunchContext,
    prompt_arg: str | None,
    extra_dirs: list[str] | None = None,
) -> tuple[list[str], dict[str, str | None], bool]:
    args = list(provider.args)
    gemini_settings = ""
    codex_cli = is_codex(provider.command) or catalog.cli_key(provider.command, provider.adapter, provider.id) == "codex"
    if codex_cli and "--no-daemon" not in args and _codex_supports_no_daemon(provider.command):
        args.append("--no-daemon")
    if codex_cli:
        if ctx.effort:
            if "--reasoning" in _codex_help(provider.command):
                args += ["--reasoning", ctx.effort]
            else:
                args += ["-c", "model_reasoning_effort=" + json.dumps(ctx.effort)]
        if ctx.role == "orchestrator":
            # O contrato compacto do MCP preserva o papel sem ecoá-lo como primeira mensagem.
            args += ["-c", "developer_instructions=" + json.dumps(
                developer_instructions(ctx.language, ctx.cwd, ctx.extra_instructions), ensure_ascii=False)]
    if ctx.auto_mode:
        args += provider.auto_args
    cli = catalog.command_key(provider.command)
    if cli == "cursor" and ctx.role in ("executor", "orchestrator"):
        # `--trust` (confirmado em `cursor-agent --help`) evita o "Workspace Trust Required" em worktrees novos;
        # vale só para esta execução, nada é gravado. `--approve-mcps` aprova o MCP geppetto do orquestrador.
        args.append("--trust")
        if ctx.role == "orchestrator":
            args.append("--approve-mcps")
    if ctx.role == "executor" and agy.is_agy(provider.command):
        # Sem isso, uma pasta nova (worktree) abre a pergunta "Do you trust the contents of this project?" e o
        # executor para nela. `--settings` vale só para esta sessão (nada é gravado nos arquivos do agy) e é
        # mesclado às permissões do usuário. Só a pasta do próprio executor (projeto ou worktree dele).
        args += ["--settings", _write_json(ctx.session_dir / "agy-settings.json", {"trustedWorkspaces": [ctx.cwd]})]
    if ctx.resume_session_id and provider.resume_args:
        args += _fill(provider.resume_args, {"session_id": ctx.resume_session_id})
    if extra_dirs:
        for directory in extra_dirs:
            dir_args = provider.dir_args or (["--add-dir", "{dir}"]
                                            if codex_cli else [])
            args += _fill(dir_args, {"dir": directory})
    if ctx.model and ctx.model != "default" and provider.model_args:
        args += _fill(provider.model_args, {"model": ctx.model})
    if ctx.role == "orchestrator" and provider.mcp_args:
        cfg = _write_json(ctx.session_dir / "mcp.json", mcp_config(ctx))
        args += _fill(provider.mcp_args, {"mcp_config": cfg})
    elif ctx.role == "orchestrator" and cli == "gemini":
        gemini_settings = _write_json(ctx.session_dir / "gemini-settings.json", gemini_mcp_settings(ctx))
    elif ctx.role == "orchestrator" and codex_cli:
        helper = helper_argv()
        args += ["-c", "mcp_servers.geppetto.command=" + json.dumps(helper[0]),
                 "-c", "mcp_servers.geppetto.args=" + json.dumps([*helper[1:], "mcp", ctx.workspace_id]),
                 "-c", "mcp_servers.geppetto.tool_timeout_sec=3600"]
        # O Codex filtra o ambiente herdado dos servidores MCP.
        for key, value in mcp_config(ctx)["mcpServers"]["geppetto"]["env"].items():
            args += ["-c", f"mcp_servers.geppetto.env.{key}=" + json.dumps(value)]
    used_arg = False
    if prompt_arg and provider.prompt_args:
        args += _fill(provider.prompt_args, {"prompt": prompt_arg})
        used_arg = True
    env = _base_env(ctx, provider)
    if gemini_settings:
        # ESTIMADO (gemini não instalado aqui): o settings de sistema tem precedência sobre o do usuário e é
        # mesclado a ele; assim ~/.gemini/settings.json e o projeto ficam intactos.
        env["GEMINI_CLI_SYSTEM_SETTINGS_PATH"] = gemini_settings
    if ctx.role == "orchestrator":
        env.update(helper_env())
        if provider.mcp_global:
            # Timeout de ferramenta MCP do agy desconhecido: esperas curtas, o orquestrador repete.
            env["GEPPETTO_WAIT_MAX"] = str(AGY_WAIT_MAX_SECONDS)
    return args, env, used_arg
