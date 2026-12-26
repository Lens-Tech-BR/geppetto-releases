"""
Ponto de entrada do orquestrador de agentes de IA em CLI (geppetto-cli).

Dois modos (docs/MIGRATION.md, seção 3.5):
  - padrão: cliente do daemon local — sobe o daemon se não estiver de pé, cria a run via
    HTTP e acompanha `WS /runs/{id}/events` com replay por `from_seq` (sobrevive a queda
    de conexão sem perder evento).
  - `--local`: modo embutido, sem daemon — planeja e executa no próprio processo.
    É o modo que os testes usam e o caminho de fallback quando o daemon não sobe.
"""

import asyncio
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
import shutil
from typing import Any, Dict, Optional

import httpx
import typer
import yaml
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from core.planner import generate_plan
from core.scheduler import Scheduler
from core.state import init_db, insert_tasks, upsert_run

app = typer.Typer(
    name="geppetto",
    help="Orquestrador CLI de agentes de IA usando Claude CLI (Opus/Sonnet) e Antigravity CLI (Gemini).",
    add_completion=False,
)
console = Console()


def load_config(config_path: Path = Path("config.yaml")) -> Dict[str, Any]:
    """
    Carrega o arquivo de configuração YAML e valida os comandos dos CLIs locais.
    """
    if not config_path.exists():
        console.print(f"[bold red]Erro:[/bold red] Arquivo de configuração '{config_path}' não encontrado.")
        raise typer.Exit(code=1)

    with open(config_path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f) or {}

    return config


def check_cli_availability(command: str) -> bool:
    """Verifica se o comando/executável do CLI está acessível no ambiente."""
    return shutil.which(command) is not None


def generate_result_markdown(
    run_id: str,
    demand: str,
    tasks: list[dict],
    output_path: Path,
    integration: Optional[Any] = None,
) -> None:
    """
    Compila os resultados individuais de cada tarefa em um arquivo markdown final consolidado,
    incluindo a telemetria de tokens/custo coletada do stream (Fase 1).
    """
    total_cost = sum(float(t.get("cost_usd") or 0.0) for t in tasks)
    total_in = sum(int(t.get("tokens_in") or 0) for t in tasks)
    total_out = sum(int(t.get("tokens_out") or 0) for t in tasks)

    lines = [
        f"# Relatório de Execução — Run `{run_id}`",
        f"\n**Data de Execução:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"\n## Demanda Original\n\n> {demand}\n",
        "## Custo e Tokens\n",
        f"- **Custo total:** ${total_cost:.4f}",
        f"- **Tokens de entrada:** {total_in:,}",
        f"- **Tokens de saída:** {total_out:,}\n",
        "## Resumo das Tarefas\n",
        "| ID | Agente | Tipo | Trilha | Status | Tokens (in/out) | Custo | Dependências |",
        "|---|---|---|---|---|---|---|---|",
    ]

    for t in tasks:
        deps = ", ".join(t.get("depends_on", [])) or "Nenhuma"
        lines.append(
            f"| `{t['task_id']}` | `{t['agent']}` | `{t.get('kind') or 'text'}` | "
            f"`{t.get('track') or '—'}` | `{t['status']}` | "
            f"{int(t.get('tokens_in') or 0):,}/{int(t.get('tokens_out') or 0):,} | "
            f"${float(t.get('cost_usd') or 0.0):.4f} | {deps} |"
        )

    if integration is not None:
        lines.append("\n## Integração das Trilhas\n")
        lines.append(f"- **Branches integradas:** {', '.join(integration.merged_branches) or 'nenhuma'}")
        if integration.conflicts:
            lines.append(f"- **Conflitos (branches mantidas vivas):** {', '.join(integration.conflicts)}")
            for branch, files in (integration.conflict_files or {}).items():
                lines.append(f"  - `{branch}`: {', '.join(files) or '—'}")
        if integration.errors:
            lines.append(f"- **Erros:** {'; '.join(integration.errors)}")

    lines.append("\n## Detalhamento dos Resultados por Tarefa\n")

    for t in tasks:
        lines.append(f"### Tarefa `{t['task_id']}` ({t['agent']})")
        lines.append(f"**Status:** `{t['status']}`\n")
        if t.get("cwd"):
            lines.append(f"**Worktree:** `{t['cwd']}`\n")
        lines.append(f"**Prompt:**\n```\n{t['prompt']}\n```\n")
        lines.append("**Resultado / Saída:**\n")
        if t.get("result"):
            lines.append(t["result"])
        else:
            lines.append("*(Nenhum resultado registrado)*")
        lines.append("\n---\n")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


STATUS_STYLES = {
    "pending": "[yellow]PENDING[/yellow]",
    "running": "[bold blue]RUNNING[/bold blue]",
    "done": "[bold green]DONE[/bold green]",
    "failed": "[bold red]FAILED[/bold red]",
    "blocked": "[bold magenta]BLOCKED[/bold magenta]",
    "cancelled": "[dim]CANCELLED[/dim]",
    "conflict": "[bold yellow]CONFLICT[/bold yellow]",
}


def display_task_update(task: Dict[str, Any]) -> None:
    """
    Exibe atualizações de status de tarefas no terminal com destaque visual.
    """
    task_id = task.get("task_id", "")
    agent = task.get("agent", "")
    status = task.get("status", "")
    styled_status = STATUS_STYLES.get(status, status)
    console.print(
        f"[{datetime.now().strftime('%H:%M:%S')}] Tarefa [bold]{task_id}[/bold] ({agent}) -> {styled_status}"
    )


# ==============================================================================
# Modo embutido (--local)
# ==============================================================================

async def run_pipeline(demand: str, config: Dict[str, Any]) -> None:
    """
    Executa o fluxo completo do orquestrador no próprio processo (modo --local):
    1. Validação de executáveis (claude, agy)
    2. Geração da run e do diretório runs/<run_id>/
    3. Planejamento com Claude Opus (DAG salvo em plan.json)
    4. Inicialização do estado no SQLite local
    5. Execução concorrente com Scheduler (streaming + worktrees + governor)
    6. Agregação em result.md
    """
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    runs_dir = Path(config.get("paths", {}).get("runs_dir", "runs"))
    run_dir = runs_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    plan_path = run_dir / "plan.json"
    db_path = run_dir / "state.sqlite"
    result_path = run_dir / "result.md"

    console.print(Panel(f"[bold cyan]Iniciando Execução (local):[/bold cyan] {run_id}\n[dim]{demand}[/dim]", expand=False))

    commands = config.get("commands", {})
    models_cfg = config.get("models", {})
    configured_roles = (
        models_cfg.get("orchestrator", {}),
        models_cfg.get("executor") or models_cfg.get("sonnet", {}),
        models_cfg.get("general_executor") or models_cfg.get("gemini", {}),
    )
    for role in configured_roles:
        cli = role.get("cli", "claude")
        command = commands.get(cli, cli)
        if not check_cli_availability(command):
            console.print(f"[bold red]Erro:[/bold red] CLI configurada ('{command}') não encontrada.")
            raise typer.Exit(code=1)

    # 1. Planejamento
    orchestrator_cfg = models_cfg.get("orchestrator", {})
    orchestrator_cli = orchestrator_cfg.get("cli", "claude")
    orchestrator_command = commands.get(orchestrator_cli, orchestrator_cli)
    console.print(f"\n[bold]1. Planejamento via {orchestrator_command}[/bold]...")
    orchestrator_model = orchestrator_cfg.get("model", "opus")
    timeout_sec = config.get("execution", {}).get("task_timeout_seconds", 300)

    try:
        _, tasks = await generate_plan(
            messages=[{"role": "user", "content": demand}],
            command=orchestrator_command,
            model=orchestrator_model,
            plan_output_path=plan_path,
            timeout_seconds=timeout_sec,
        )
    except Exception as exc:
        console.print(f"[bold red]Falha no planejamento:[/bold red] {exc}")
        raise typer.Exit(code=1)

    console.print(f"Plano gerado com [bold green]{len(tasks)}[/bold green] tarefas salvas em '{plan_path}'.")

    # Exibe tabela do DAG planejado
    table = Table(title="Grafo de Tarefas (DAG)")
    table.add_column("ID", style="cyan")
    table.add_column("Agente", style="magenta")
    table.add_column("Tipo", style="green")
    table.add_column("Dependências", style="yellow")
    table.add_column("Prompt (Prévia)", style="dim")

    for t in tasks:
        deps = ", ".join(t.get("depends_on", [])) or "—"
        prompt_preview = t["prompt"][:60] + "..." if len(t["prompt"]) > 60 else t["prompt"]
        table.add_row(t["id"], t["agent"], t.get("kind", "text"), deps, prompt_preview)
    console.print(table)

    # 2. Persistência de Estado Inicial
    await init_db(db_path)
    base_ref = config.get("worktree", {}).get("base_ref", "main")
    await upsert_run(
        db_path, run_id, demand=demand, status="running",
        repo_path=str(Path.cwd()), base_ref=base_ref,
    )
    await insert_tasks(db_path, run_id, tasks)

    # 3. Execução pelo Scheduler
    console.print("\n[bold]2. Executando Tarefas via CLIs Locais (Scheduler)[/bold]...")
    scheduler = Scheduler(
        run_id=run_id,
        db_path=db_path,
        config=config,
        on_task_update=display_task_update,
        run_dir=run_dir,
        repo_path=Path.cwd(),
        base_ref=base_ref,
    )

    final_tasks = await scheduler.run()

    # 4. Agregação dos Resultados
    console.print("\n[bold]3. Consolidando Resultados em Markdown[/bold]...")
    generate_result_markdown(
        run_id=run_id,
        demand=demand,
        tasks=final_tasks,
        output_path=result_path,
        integration=scheduler.integration_report,
    )

    await upsert_run(db_path, run_id, status="completed")
    _print_summary(run_id, final_tasks, result_path, db_path, scheduler.integration_report,
                   scheduler.governor.snapshot())


def _print_summary(
    run_id: str,
    tasks: list[dict],
    result_path: Optional[Path],
    db_path: Optional[Path],
    integration: Optional[Any] = None,
    governor: Optional[dict] = None,
) -> None:
    """Sumário final da run: contagem por status, custo/tokens e integração das trilhas."""
    counts: Dict[str, int] = {}
    for t in tasks:
        counts[t.get("status", "?")] = counts.get(t.get("status", "?"), 0) + 1

    total_cost = sum(float(t.get("cost_usd") or 0.0) for t in tasks)
    total_in = sum(int(t.get("tokens_in") or 0) for t in tasks)
    total_out = sum(int(t.get("tokens_out") or 0) for t in tasks)

    body = [
        "[bold green]Execução Concluída![/bold green]",
        "• Concluídas: [bold green]{}[/bold green]".format(counts.get("done", 0)),
        "• Falhas: [bold red]{}[/bold red]".format(counts.get("failed", 0)),
        "• Bloqueadas: [bold magenta]{}[/bold magenta]".format(counts.get("blocked", 0)),
    ]
    if counts.get("conflict"):
        body.append("• Em conflito: [bold yellow]{}[/bold yellow]".format(counts["conflict"]))
    if counts.get("cancelled"):
        body.append("• Canceladas: [dim]{}[/dim]".format(counts["cancelled"]))

    body.append("")
    body.append(f"[bold]Custo total:[/bold] ${total_cost:.4f}")
    body.append(f"[bold]Tokens:[/bold] {total_in:,} in / {total_out:,} out")

    if governor and governor.get("adjustments"):
        body.append(
            f"[bold yellow]Governor de cota:[/bold yellow] {len(governor['adjustments'])} ajuste(s); "
            f"concorrência final {governor.get('current_limit')}/{governor.get('max_limit')}"
        )

    if integration is not None:
        merged = ", ".join(integration.merged_branches) or "nenhuma"
        body.append(f"[bold]Trilhas integradas:[/bold] {merged}")
        if integration.conflicts:
            body.append(f"[bold yellow]Conflitos:[/bold yellow] {', '.join(integration.conflicts)}")

    if result_path:
        body.append(f"\nRelatório gerado em: [bold cyan]{result_path}[/bold cyan]")
    if db_path:
        body.append(f"Estado persistido em: [bold cyan]{db_path}[/bold cyan]")

    console.print(Panel("\n".join(body), title=f"Run {run_id}", expand=False))


# ==============================================================================
# Modo cliente do daemon (padrão)
# ==============================================================================

def get_daemon_settings(config: Dict[str, Any]) -> tuple[str, int, Path]:
    """Host, porta e caminho do token do daemon, conforme config.yaml."""
    daemon_cfg = config.get("daemon", {}) or {}
    host = daemon_cfg.get("host", "127.0.0.1")
    port = int(daemon_cfg.get("port", 8787))
    token_path = Path(daemon_cfg.get("token_path", "~/.geppetto/daemon.token")).expanduser()
    return host, port, token_path


async def _daemon_alive(base_url: str, timeout: float = 1.5) -> bool:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get(f"{base_url}/health")
            return resp.status_code == 200
    except (httpx.HTTPError, OSError):
        return False


async def ensure_daemon(base_url: str, port: int) -> bool:
    """
    Garante o daemon de pé, subindo-o em background caso necessário.
    Retorna False se ele não responder dentro da janela de espera.
    """
    if await _daemon_alive(base_url):
        return True

    console.print("[dim]Daemon não encontrado — subindo em background...[/dim]")
    creation_flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    subprocess.Popen(
        [sys.executable, str(Path(__file__).parent / "daemon.py")],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
        creationflags=creation_flags,
        cwd=str(Path(__file__).parent),
    )

    for _ in range(40):  # até ~20s
        await asyncio.sleep(0.5)
        if await _daemon_alive(base_url):
            console.print(f"[dim]Daemon ativo em {base_url}[/dim]")
            return True
    return False


def read_token(token_path: Path) -> str:
    if not token_path.exists():
        console.print(
            f"[bold red]Erro:[/bold red] token do daemon não encontrado em '{token_path}'. "
            "Suba o daemon uma vez (`python daemon.py`) para que ele seja gerado."
        )
        raise typer.Exit(code=1)
    return token_path.read_text(encoding="utf-8").strip()


def _render_event(ev: Dict[str, Any], text_buffers: Dict[str, list]) -> None:
    """Renderiza um evento do stream no terminal."""
    ev_type = ev.get("type")
    task_id = ev.get("task_id") or "run"
    data = ev.get("data") or {}

    if ev_type == "text":
        # Texto incremental: escreve sem quebra de linha, é o "pane ao vivo" no terminal.
        text_buffers.setdefault(task_id, []).append(data.get("text", ""))
        console.print(data.get("text", ""), end="", markup=False, highlight=False)
    elif ev_type == "status_change":
        if data.get("scope") == "run":
            console.print(f"\n[bold cyan]RUN[/bold cyan] -> {data.get('status')}")
        else:
            styled = STATUS_STYLES.get(str(data.get("status")), str(data.get("status")))
            track = f" [dim](trilha {data['track']})[/dim]" if data.get("track") else ""
            console.print(f"\n[{datetime.now().strftime('%H:%M:%S')}] "
                          f"Tarefa [bold]{task_id}[/bold] ({data.get('agent') or '—'}) -> {styled}{track}")
    elif ev_type == "tool_use":
        console.print(f"\n[dim]  {task_id} · tool:[/dim] [magenta]{data.get('name')}[/magenta]")
    elif ev_type == "usage":
        cost = data.get("total_cost_usd")
        cost_str = f" · ${cost:.4f}" if isinstance(cost, (int, float)) else ""
        console.print(
            f"\n[dim]  {task_id} · tokens {data.get('input_tokens') or 0} in / "
            f"{data.get('output_tokens') or 0} out{cost_str}[/dim]"
        )
    elif ev_type == "rate_limit":
        console.print(f"\n[bold yellow]  cota:[/bold yellow] {json.dumps(data, ensure_ascii=False)}")
    elif ev_type == "error":
        console.print(f"\n[bold red]  erro ({task_id}):[/bold red] {data.get('message')}")


async def follow_run(base_url: str, ws_url: str, token: str, run_id: str) -> Dict[str, Any]:
    """
    Acompanha a run pelo WebSocket, com reconexão automática: a cada queda, reconecta
    pedindo `?from_seq=<último seq + 1>`, de modo que nenhum evento estrutural se perca.
    Retorna o detalhe final da run.
    """
    import websockets

    last_seq = -1
    text_buffers: Dict[str, list] = {}
    finished = False
    attempts = 0

    while not finished:
        from_seq = last_seq + 1
        url = f"{ws_url}/runs/{run_id}/events?from_seq={from_seq}&token={token}"
        try:
            async with websockets.connect(url, max_size=32 * 1024 * 1024) as ws:
                attempts = 0
                async for raw in ws:
                    ev = json.loads(raw)
                    seq = ev.get("seq")
                    if seq is not None:
                        if seq <= last_seq:
                            continue  # já vimos: duplicata do replay
                        last_seq = seq

                    _render_event(ev, text_buffers)

                    if ev.get("type") in ("result", "error") and (ev.get("data") or {}).get("scope") == "run":
                        finished = True
                        break
        except Exception as exc:  # noqa: BLE001 - queda de conexão é esperada, reconecta
            attempts += 1
            if attempts > 10:
                console.print(f"\n[bold red]Conexão perdida definitivamente:[/bold red] {exc}")
                break
            console.print(f"\n[dim]Conexão perdida ({exc.__class__.__name__}); "
                          f"reconectando a partir de seq={last_seq + 1}...[/dim]")
            await asyncio.sleep(min(2.0, 0.3 * attempts))
            # Se a run já terminou enquanto estávamos fora, encerra o acompanhamento.
            detail = await fetch_run(base_url, token, run_id)
            if detail.get("status", "").startswith(("completed", "failed", "cancelled")):
                finished = True

    return await fetch_run(base_url, token, run_id)


async def fetch_run(base_url: str, token: str, run_id: str) -> Dict[str, Any]:
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(
            f"{base_url}/runs/{run_id}", headers={"Authorization": f"Bearer {token}"}
        )
        resp.raise_for_status()
        return resp.json()


async def run_via_daemon(demand: str, config: Dict[str, Any], follow: bool = True) -> None:
    """
    Cria a run no daemon e acompanha os eventos em tempo real.
    """
    host, port, token_path = get_daemon_settings(config)
    base_url = f"http://{host}:{port}"
    ws_url = f"ws://{host}:{port}"

    if not await ensure_daemon(base_url, port):
        console.print(
            "[bold red]Erro:[/bold red] não foi possível subir o daemon. "
            "Use [bold]--local[/bold] para o modo embutido."
        )
        raise typer.Exit(code=1)

    token = read_token(token_path)

    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            f"{base_url}/runs",
            json={"demand": demand, "repo_path": str(Path.cwd()),
                  "base_ref": config.get("worktree", {}).get("base_ref", "main")},
            headers={"Authorization": f"Bearer {token}"},
        )
        if resp.status_code >= 400:
            console.print(f"[bold red]Falha ao criar run:[/bold red] {resp.status_code} {resp.text}")
            raise typer.Exit(code=1)
        created = resp.json()

    run_id = created["run_id"]
    console.print(Panel(
        f"[bold cyan]Run criada no daemon:[/bold cyan] {run_id}\n[dim]{demand}[/dim]\n"
        f"[dim]{base_url}[/dim]",
        expand=False,
    ))

    if not follow:
        console.print(f"Acompanhe com: [bold]ws://{host}:{port}/runs/{run_id}/events?from_seq=0[/bold]")
        return

    detail = await follow_run(base_url, ws_url, token, run_id)
    tasks = detail.get("tasks", [])
    runs_dir = Path(config.get("paths", {}).get("runs_dir", "runs"))
    result_path = runs_dir / run_id / "result.md"

    if tasks:
        generate_result_markdown(run_id, demand, tasks, result_path)

    _print_summary(run_id, tasks, result_path if tasks else None, runs_dir / run_id / "state.sqlite")


# ==============================================================================
# Comandos
# ==============================================================================

@app.command()
def run(
    demand: str = typer.Argument(..., help="Demanda em linguagem natural para o orquestrador decompor e executar."),
    config_file: Path = typer.Option(
        Path("config.yaml"), "--config", "-c", help="Caminho para o arquivo config.yaml."
    ),
    local: bool = typer.Option(
        False, "--local", help="Executa no próprio processo, sem daemon (modo embutido)."
    ),
    follow: bool = typer.Option(
        True, "--follow/--no-follow", help="Acompanha os eventos da run em tempo real (modo daemon)."
    ),
):
    """
    Inicia o fluxo completo de orquestração a partir de uma demanda.
    """
    config = load_config(config_file)
    if local:
        asyncio.run(run_pipeline(demand, config))
    else:
        asyncio.run(run_via_daemon(demand, config, follow=follow))


@app.command("watch")
def watch(
    run_id: str = typer.Argument(..., help="ID da run a acompanhar."),
    config_file: Path = typer.Option(Path("config.yaml"), "--config", "-c"),
    from_seq: int = typer.Option(0, "--from-seq", help="Replay a partir deste seq."),
):
    """
    Reconecta a uma run existente e reconstrói a tela a partir de `from_seq`.
    """
    config = load_config(config_file)
    host, port, token_path = get_daemon_settings(config)
    token = read_token(token_path)

    async def _watch():
        base_url, ws_url = f"http://{host}:{port}", f"ws://{host}:{port}"
        if not await _daemon_alive(base_url):
            console.print("[bold red]Erro:[/bold red] daemon não está de pé.")
            raise typer.Exit(code=1)
        detail = await follow_run(base_url, ws_url, token, run_id)
        _print_summary(run_id, detail.get("tasks", []), None, None)

    asyncio.run(_watch())


@app.command("daemon")
def daemon_cmd(
    config_file: Path = typer.Option(Path("config.yaml"), "--config", "-c"),
):
    """
    Sobe o daemon em foreground (bind obrigatório em 127.0.0.1).
    """
    from daemon import start_daemon

    config = load_config(config_file)
    _, port, _ = get_daemon_settings(config)
    start_daemon(port=port)


if __name__ == "__main__":
    app()
