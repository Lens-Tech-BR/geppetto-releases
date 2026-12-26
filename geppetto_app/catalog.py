"""
Catálogo de capacidades dos agentes: o que cada CLI e cada modelo faz bem, quanto custa, quão
rápido é e quanto contexto aguenta. É dado estruturado: o orquestrador compara os agentes por
ele em `list_executors`, e a tela de papéis pré-preenche cada agente com ele.

- Cada valor vem da documentação oficial citada na entrada (revisão de 2026-12-21 para as fichas alteradas). O que não deu
  para confirmar fica em `estimated` (campos) ou em `strengths_est` (tipos de tarefa) e chega ao
  orquestrador marcado com `*`. Ao atualizar, confira a fonte de novo; nada de preencher de memória.
- `cost` sai do preço oficial de saída por milhão de tokens (`cost_tier`). Nas assinaturas o consumo
  de cota segue a mesma ordem (estimado). `power` é uma escala relativa 1–5 montada a partir do
  posicionamento de cada fornecedor; a comparação entre fornecedores é estimada.
- Modelo desconhecido cai numa família conhecida (tudo estimado) ou no perfil genérico.
- Só biblioteca padrão: o auxiliar MCP (geppetto-helper) importa a taxonomia daqui.
"""

import re
from dataclasses import dataclass, replace
from typing import Any

from . import catalog_i18n as _i18n

# Taxonomia fechada de tipos de tarefa: a mesma no schema do spawn_agents, nas INSTRUCTIONS, nos
# perfis de executor, no histórico e no planner legado.
TASK_TYPES: dict[str, str] = {
    "complex_impl": "implementação complexa",
    "small_change": "mudança pequena/mecânica",
    "frontend": "frontend/UI",
    "tests": "testes",
    "debugging": "depuração",
    "refactor": "refatoração ampla",
    "review": "revisão",
    "research": "pesquisa",
    "docs": "documentação",
    "large_codebase": "análise de base grande",
}
DIFFICULTIES: dict[str, str] = {"low": "baixa", "medium": "média", "high": "alta"}
SPEEDS: dict[str, str] = {"slow": "lenta", "moderate": "moderada", "fast": "rápida", "fastest": "muito rápida"}
# Níveis de raciocínio que agy/cursor embutem no id do modelo ou CLIs aceitam por flag.
LEVELS = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")
_LEVEL_SUFFIX_RE = re.compile(r"^(.+)-(" + "|".join(LEVELS) + r")$")

# ---------------------------------------------------------------------------------------- fontes
ANTHROPIC_MODELS = "https://platform.claude.com/docs/en/about-claude/models/overview"
ANTHROPIC_CHOOSING = "https://platform.claude.com/docs/en/about-claude/models/choosing-a-model"
CLAUDE_CODE_MODELS = "https://code.claude.com/docs/en/model-config"
CLAUDE_CODE_MCP = "https://code.claude.com/docs/en/mcp"
CLAUDE_CODE_HOOKS = "https://code.claude.com/docs/en/hooks"
GEMINI_MODELS = "https://ai.google.dev/gemini-api/docs/models"
GEMINI_4_ARGON = "https://ai.google.dev/gemini-api/docs/models"
GEMINI_4_HYDROGEN = "https://ai.google.dev/gemini-api/docs/models"
GEMINI_4_NEON = "https://ai.google.dev/gemini-api/docs/models"
GEMINI_38_FLASH = "https://ai.google.dev/gemini-api/docs/models/gemini-3.8-flash"
GEMINI_36_FLASH = "https://ai.google.dev/gemini-api/docs/models/gemini-3.6-flash"
GEMINI_31_PRO = "https://ai.google.dev/gemini-api/docs/models/gemini-3.1-pro-preview"
GEMINI_PRICING = "https://ai.google.dev/gemini-api/docs/pricing"
GEMINI_THINKING = "https://ai.google.dev/gemini-api/docs/thinking"
ANTIGRAVITY_MODELS = "https://antigravity.google/docs/models"
ANTIGRAVITY_MCP = "https://antigravity.google/docs/mcp"
ANTIGRAVITY_CLI = "https://antigravity.google/docs/getting-started?tab=cli"
GEMINI_CLI_DOCS = "https://geminicli.com/docs/"
GEMINI_CLI_MODEL = "https://geminicli.com/docs/cli/model/"
GEMINI_CLI_MCP = "https://geminicli.com/docs/tools/mcp-server/"
CODEX_MODELS = "https://learn.chatgpt.com/docs/models"
CODEX_CLI = "https://learn.chatgpt.com/docs/codex/cli"
CODEX_MCP = "https://learn.chatgpt.com/docs/extend/mcp?surface=cli"
OPENAI_MODELS = "https://developers.openai.com/api/docs/models"
OPENAI_GPT6_SOL = "https://developers.openai.com/api/docs/models/gpt-6-sol"
OPENAI_GPT6_LUNA = "https://developers.openai.com/api/docs/models/gpt-6-luna"
OPENAI_GPT62_SOL = "https://developers.openai.com/api/docs/models/gpt-6.2-sol"
OPENAI_GPT53_CODEX = "https://developers.openai.com/api/docs/models/gpt-5.3-codex"
ANTHROPIC_PRICING = "https://platform.claude.com/docs/en/about-claude/pricing"
OPENAI_PRICING = "https://developers.openai.com/api/docs/pricing"
AISTUDIO_PRICING = "https://aistudio.google.com/docs/pricing"
OPENAI_GPT_OSS = "https://developers.openai.com/api/docs/models/gpt-oss-120b"
SWEBENCH_SCALE_URL = "https://labs.scale.com/leaderboard/swe_bench_pro_public"
DEEPSEEK_PRICING = "https://api-docs.deepseek.com/quick_start/pricing"
CURSOR_MODELS = "https://cursor.com/docs/models"
CURSOR_CLI = "https://cursor.com/docs/cli/using"
CURSOR_CLI_MCP = "https://cursor.com/docs/cli/mcp"
# Benchmarks independentes (média ponderada sem viés de fornecedor), conferidos em 2026-11-22.
TBENCH_URL = "https://www.tbench.ai/leaderboard"  # Terminal-Bench 4.1 (66 tarefas): execução agêntica real em terminal/shell
SWEBENCH_URL = "https://www.swebench.com"  # SWE-bench Pro / DeepSWE: engenharia multi-arquivo resistente a contaminação
LIVEBENCH_URL = "https://livebench.ai"  # LiveBench 2.0 Coding & Agentic: problemas inéditos pós-corte
# Duas séries, que não se misturam sem marca (`benchmarks_series`):
# - "v2": fichas revisadas em 2026-11-29/2026-12-21; `swe_pro` é o split público V2 do SWE-bench Pro (Scale),
#   que subiu a série inteira.
# - "v1": fichas ainda com o SWE-bench Pro anterior; a média delas não é comparável com a das "v2".
# `terminal` vem do Terminal-Bench 4.1. Nota herdada de outro modelo até haver medição fica em
# `benchmarks_inherited`.
BENCHMARK_WEIGHTS: dict[str, float] = {"terminal": 0.40, "swe_pro": 0.35, "livebench": 0.25}
_BENCH = (TBENCH_URL, SWEBENCH_URL, LIVEBENCH_URL)
SWEBENCH_V2_URL = "https://labs.scale.com/leaderboard/swe_bench_pro_public_v2"
_BENCH_V2 = (TBENCH_URL, SWEBENCH_V2_URL, LIVEBENCH_URL)
# Medido no CLI instalado (agy 1.5.14: `agy --help`, `agy mcp --help`, `agy models`), não documentado na web.
AGY_MEASURED = "agy 1.6.4 --help / agy models (medido nesta máquina em 2026-12-26)"


def cost_tier(output_usd_per_mtok: float) -> int:
    """Faixa de custo 1–5 pelo preço oficial de saída por milhão de tokens."""
    for tier, ceiling in ((1, 1.0), (2, 5.0), (3, 15.0), (4, 30.0)):
        if output_usd_per_mtok <= ceiling:
            return tier
    return 5


def benchmark_composite(benchmarks: dict[str, float] | None) -> int | None:
    """Média ponderada (0–100) dos benchmarks presentes, normalizada pela soma dos pesos presentes."""
    present = {k: v for k, v in (benchmarks or {}).items() if k in BENCHMARK_WEIGHTS}
    if not present:
        return None
    total = sum(BENCHMARK_WEIGHTS[k] for k in present)
    return int(round(sum(BENCHMARK_WEIGHTS[k] * v for k, v in present.items()) / total))


def blended_usd(price: tuple[float, float] | None) -> float | None:
    """US$ por milhão de tokens no perfil agêntico típico: 80% entrada (leitura de contexto) + 20% saída."""
    return round(0.8 * price[0] + 0.2 * price[1], 2) if price else None


# ---------------------------------------------------------------------------------------- pontuação
COMPLEXITY_CRITERIA = ("files", "layers", "design", "uncertainty", "risk", "context")


def valid_complexity(complexity: Any) -> bool:
    """Objeto com exatamente os seis critérios, cada um inteiro de 0 a 2."""
    return (isinstance(complexity, dict) and set(complexity) == set(COMPLEXITY_CRITERIA)
            and all(type(v) is int and 0 <= v <= 2 for v in complexity.values()))


def difficulty_from_complexity(complexity: dict[str, int], task_type: str) -> str:
    """Soma 0–3 = low, 4–7 = medium, 8–12 = high. Pisos em medium: risk 2, `review` e `debugging` com
    uncertainty 2. Levanta ValueError se o objeto for inválido."""
    if not valid_complexity(complexity):
        raise ValueError(f"complexity: {', '.join(COMPLEXITY_CRITERIA)} (0-2)")
    total = sum(complexity.values())
    difficulty = "low" if total <= 3 else "medium" if total <= 7 else "high"
    floor = (complexity["risk"] == 2 or task_type == "review"
             or (task_type == "debugging" and complexity["uncertainty"] == 2))
    return "medium" if floor and difficulty == "low" else difficulty


# ---------------------------------------------------------------------------------------- CLIs
@dataclass(frozen=True)
class EffortSpec:
    """Como cada CLI recebe o ajuste de esforço/raciocínio."""
    mode: str  # "flag" | "model_suffix" | "none"
    label: str  # "Effort" (Claude) | "Reasoning" (demais)
    levels: tuple[str, ...] = ()
    flag: str = ""
    note: str = ""


@dataclass(frozen=True)
class CliInfo:
    key: str
    name: str
    mcp: bool | None  # o CLI usa servidores MCP (None = desconhecido)
    shell: bool | None  # o CLI executa comandos no terminal (build, testes)
    turn_end: str  # como o app sabe que o turno acabou: "hook" ou "silence"
    usage: str  # de onde o app tira custo/tokens
    effort: EffortSpec = EffortSpec(mode="none", label="Reasoning")
    note: str = ""
    sources: tuple[str, ...] = ()
    estimated: frozenset[str] = frozenset()


CLI_INFO: dict[str, CliInfo] = {
    "claude": CliInfo(
        # MCP: "Stdio servers run as local processes on your machine" (claude mcp add); hooks http
        # SessionStart/UserPromptSubmit/Stop; ferramenta Bash para comandos.
        key="claude", name="Claude Code", mcp=True, shell=True, turn_end="hook",
        usage="statusLine: custo, tokens e contexto",
        effort=EffortSpec(
            mode="flag", label="Effort",
            levels=("low", "medium", "high", "xhigh", "max"),
            flag="--effort={level}",
            note="Effort (--effort) desta sessão.",
        ),
        sources=(CLAUDE_CODE_MCP, CLAUDE_CODE_HOOKS),
    ),
    "agy": CliInfo(
        # `agy mcp add|list|...` (MCP global, stdio); "--dangerously-skip-permissions: Auto-approve all
        # tool permission requests"; "--sandbox: Run in a sandbox with terminal restrictions enabled".
        key="agy", name="Antigravity CLI", mcp=True, shell=True, turn_end="silence",
        usage="tokens e contexto lidos dos bancos locais do agy",
        effort=EffortSpec(
            mode="model_suffix", label="Reasoning",
            levels=("low", "medium", "high", "xhigh", "max"),
            note="O Antigravity CLI define o reasoning como sufixo do id do modelo.",
        ),
        note="MCP só global (agy mcp add); o app registra o geppetto para o orquestrador.",
        sources=(ANTIGRAVITY_MCP, ANTIGRAVITY_CLI, AGY_MEASURED),
    ),
    "gemini": CliInfo(
        # "The mcpServers object is where you define each individual MCP server"; "Execute shell commands".
        key="gemini", name="Gemini CLI", mcp=True, shell=True, turn_end="silence", usage="indisponível",
        effort=EffortSpec(
            mode="none", label="Reasoning",
            note="O Gemini CLI não expõe ajuste de reasoning por linha de comando.",
        ),
        note="Substituído pelo Antigravity CLI para contas gratuitas e Google One em 18/06/2026.",
        sources=(GEMINI_CLI_MCP, GEMINI_CLI_DOCS),
    ),
    "codex": CliInfo(
        # "Configure each MCP server with a [mcp_servers.<server-name>] table"; "Let Codex inspect
        # files, make edits, and run the tools already installed on your machine."
        key="codex", name="Codex CLI", mcp=True, shell=True, turn_end="silence",
        usage="tokens, contexto e cota (5 h/semanal) lidos do state_5.sqlite e dos rollouts em ~/.codex",
        effort=EffortSpec(
            mode="flag", label="Reasoning",
            levels=("minimal", "low", "medium", "high", "xhigh", "max", "ultra"),
            flag="--reasoning {level} | -c model_reasoning_effort={level}",
            note="Reasoning desta sessão: --reasoning quando o CLI o oferece, senão -c model_reasoning_effort; níveis dependem do modelo.",
        ),
        sources=(CODEX_MCP, CODEX_CLI),
    ),
    "cursor": CliInfo(
        # "will automatically detect and respect your mcp.json configuration file"; "Before running
        # terminal commands, CLI will ask you to approve (y) or reject (n) execution."
        key="cursor", name="Cursor CLI", mcp=True, shell=True, turn_end="silence",
        usage="contexto lido do store.db das conversas em ~/.cursor/chats; cota mensal da API do painel do Cursor",
        effort=EffortSpec(
            mode="model_suffix", label="Reasoning",
            levels=("minimal", "low", "medium", "high", "xhigh", "max"),
            note="O Cursor CLI define o reasoning como sufixo do id do modelo.",
        ),
        sources=(CURSOR_CLI, CURSOR_CLI_MCP),
    ),
    "generic": CliInfo(
        key="generic", name="CLI genérico", mcp=None, shell=None, turn_end="silence", usage="indisponível",
        effort=EffortSpec(
            mode="none", label="Reasoning",
            note="Este CLI não expõe ajuste de reasoning.",
        ),
        note="CLI fora do catálogo: MCP e execução de comandos não confirmados.",
        estimated=frozenset({"mcp", "shell"}),
    ),
}


def command_stem(command: str) -> str:
    """Nome do executável normalizado: sem aspas, sem diretório (/ ou \\) e sem .exe/.cmd/.bat/.ps1, em minúsculas."""
    text = command.strip().strip("\"'").strip()
    name = re.split(r"[\\/]", text)[-1].strip("\"'").strip().lower()
    return re.sub(r"\.(exe|cmd|bat|ps1)$", "", name)


_COMMAND_KEYS = {"claude": "claude", "agy": "agy", "gemini": "gemini", "codex": "codex",
                 "cursor-agent": "cursor", "agent": "cursor"}
# CLIs com integração de MCP para orquestrar implementada em launch.py (claude por adaptador/--mcp-config).
ORCHESTRATOR_KEYS = frozenset({"claude", "agy", "codex", "gemini", "cursor"})


def command_key(command: str) -> str:
    """Chave do catálogo só pelo nome do executável ('' se desconhecido)."""
    return _COMMAND_KEYS.get(command_stem(command), "")


def cli_key(command: str, adapter: str = "generic", provider_id: str = "") -> str:
    """Qual CLI do catálogo é esta IA: pelo adaptador e pelo nome do executável."""
    if adapter == "claude":
        return "claude"
    key = command_key(command)
    if key:
        return key
    return provider_id if provider_id in CLI_INFO else "generic"


# ---------------------------------------------------------------------------------------- modelos
@dataclass(frozen=True)
class ModelInfo:
    key: str
    name: str
    short: str  # id sugerido para um executor deste modelo
    patterns: tuple[str, ...] = ()  # ids documentados (regex completa, minúsculas, sem o nível)
    strengths: tuple[str, ...] = ()  # tipos de tarefa confirmados pela doc
    strengths_est: tuple[str, ...] = ()  # tipos de tarefa estimados
    weaknesses: tuple[str, ...] = ()  # tipos a evitar
    price: tuple[float, float] | None = None  # US$ por milhão de tokens (entrada, saída), oficial
    cost: int = 3  # usado só quando não há preço oficial
    speed: str = "moderate"
    context_k: int | None = None  # janela em milhares de tokens
    power: float = 3.0
    base_level: str | None = None  # nível de raciocínio padrão do modelo
    summary: str = ""
    note: str = ""
    sources: tuple[str, ...] = ()
    estimated: frozenset[str] = frozenset()  # entre: cost, speed, context_k, power, weaknesses, benchmark_avg
    benchmarks: tuple[tuple[str, float], ...] = ()  # (("terminal", 65.8), ("swe_pro", 99.4), ("livebench", 83.4))
    benchmarks_series: str = "v1"  # "v2" = SWE-bench Pro split V2
    price_note: str = ""
    benchmarks_inherited: str = ""  # key do modelo de onde vieram swe_pro/livebench (sem medição própria)
    orchestrator_fit: str = "good"  # "ideal" | "good" | "avoid" | "unknown"
    orchestrator_note: str = ""

    @property
    def cost_tier(self) -> int:
        return cost_tier(self.price[1]) if self.price else self.cost


MODELS: dict[str, ModelInfo] = {m.key: m for m in (
    # ------------------------------------------------------------------ Anthropic
    ModelInfo(
        # "For demanding reasoning and long-horizon agentic work"; latência "Moderate" (conferido em 2026-11-22); $8/$40; 1M;
        # effort padrão high. Matriz: "The highest available capability — Agent sessions that run for
        # hours, multistep deep research". Claude Code: "Fable usage can bill to usage credits".
        key="claude-fable", name="Claude Fable 5.2", short="fable",
        patterns=(r"claude-(fable|mythos)-5(-[12])?",),
        strengths=("complex_impl", "research"),
        strengths_est=("debugging", "large_codebase", "refactor", "review"),
        weaknesses=("small_change",), price=(8, 40), speed="moderate", context_k=1000, power=4.9,
        base_level="high",
        summary="O mais capaz da Anthropic: raciocínio exigente e trabalho agêntico longo. O mais caro.",
        note="Conforme o plano, o uso pode ser cobrado de créditos extras.",
        sources=(ANTHROPIC_MODELS, ANTHROPIC_CHOOSING, CLAUDE_CODE_MODELS, *_BENCH_V2),
        estimated=frozenset({"weaknesses"}),
        benchmarks=(("terminal", 65.8), ("swe_pro", 99.1), ("livebench", 84.9)), benchmarks_series="v2",
        benchmarks_inherited="claude-fable-5.1",
        orchestrator_fit="ideal",
        orchestrator_note="Ideal para arquiteturas críticas e sessões longas; custo elevado ($8/$40 por 1M tok).",
    ),
    ModelInfo(
        # "For long-running agentic coding and knowledge work"; latência "Moderate"; $4/$20; 1M;
        # effort padrão medium. Matriz: "Multihour autonomous coding agents, large-scale refactoring,
        # complex systems engineering". Claude Code: `opus` e `default` (Pro/Max/Team/Enterprise/API).
        key="claude-opus", name="Claude Opus 5.6", short="opus",
        patterns=(r"claude-opus-5-6",),
        strengths=("complex_impl", "refactor"), strengths_est=("debugging", "review", "large_codebase"),
        weaknesses=("small_change",), price=(4, 20), speed="moderate", context_k=1000, power=4.6,
        base_level="medium",
        summary="Código agêntico longo: agentes autônomos de horas, refatoração grande, sistemas complexos.",
        sources=(ANTHROPIC_PRICING, ANTHROPIC_MODELS, ANTHROPIC_CHOOSING, CLAUDE_CODE_MODELS, *_BENCH_V2),
        estimated=frozenset({"weaknesses", "power", "benchmark_avg"}),
        note="Capacidade e benchmark herdados do Claude Opus 5.5, sem medição própria. Exige Claude Code 2.1.354 ou mais novo.",
        benchmarks=(("terminal", 65.8), ("swe_pro", 99.4), ("livebench", 83.4)), benchmarks_series="v2",
        benchmarks_inherited="claude-opus-5-5",
        orchestrator_fit="ideal",
        orchestrator_note="Orquestrador principal recomendado no Claude: excelente planejamento multi-arquivo e MCP nativo.",
    ),
    ModelInfo(
        # "For long-running agentic coding and knowledge work"; latência "Moderate"; $4/$20; 1M;
        # effort padrão medium. Matriz: "Multihour autonomous coding agents, large-scale refactoring,
        # complex systems engineering". Claude Code: `opus` e `default` (Pro/Max/Team/Enterprise/API).
        key="claude-opus-5-5", name="Claude Opus 5.5", short="opus-5-5",
        patterns=(r"claude-opus-5-5",),
        strengths=("complex_impl", "refactor"), strengths_est=("debugging", "review", "large_codebase"),
        weaknesses=("small_change",), price=(4, 20), speed="moderate", context_k=1000, power=4.6,
        base_level="medium",
        summary="Código agêntico longo: agentes autônomos de horas, refatoração grande, sistemas complexos.",
        sources=(ANTHROPIC_MODELS, ANTHROPIC_CHOOSING, CLAUDE_CODE_MODELS, *_BENCH_V2),
        estimated=frozenset({"weaknesses"}),
        benchmarks=(("terminal", 65.8), ("swe_pro", 99.4), ("livebench", 83.4)), benchmarks_series="v2",
        benchmarks_inherited="claude-opus-5",
        orchestrator_fit="ideal",
        orchestrator_note="Orquestrador principal recomendado no Claude: excelente planejamento multi-arquivo e MCP nativo.",
    ),
    ModelInfo(
        # "The best combination of speed and intelligence"; latência "Fast"; $2/$10; 1M; effort padrão
        # high. Matriz: "everyday coding — Code generation, data analysis, content creation, visual
        # understanding, agentic tool use". Claude Code: "the latest Sonnet model for daily coding tasks".
        key="claude-sonnet", name="Claude Sonnet 5.6", short="sonnet",
        patterns=(r"claude-sonnet-5-6",),
        strengths=("complex_impl", "small_change", "docs", "frontend"),
        strengths_est=("tests", "debugging", "review", "research"),
        estimated=frozenset({"power", "benchmark_avg"}),
        note="Capacidade e benchmark herdados do Claude Sonnet 5.5, sem medição própria. Exige Claude Code 2.1.354 ou mais novo.",
        price=(2, 10), speed="fast", context_k=1000, power=4.1, base_level="high",
        summary="Melhor combinação de velocidade e inteligência; o modelo do código do dia a dia.",
        sources=(ANTHROPIC_PRICING, ANTHROPIC_MODELS, ANTHROPIC_CHOOSING, CLAUDE_CODE_MODELS, *_BENCH_V2),
        benchmarks=(("terminal", 63.9), ("swe_pro", 95.79), ("livebench", 76.8)), benchmarks_series="v2",
        benchmarks_inherited="claude-sonnet-5-5",
        orchestrator_fit="good",
        orchestrator_note="Ótimo custo-benefício ($2/$10) para orquestrar demandas ágeis e atuar como agente versátil.",
    ),
    ModelInfo(
        # "The best combination of speed and intelligence"; latência "Fast"; $2/$10; 1M; effort padrão
        # high. Matriz: "everyday coding — Code generation, data analysis, content creation, visual
        # understanding, agentic tool use". Claude Code: "the latest Sonnet model for daily coding tasks".
        key="claude-sonnet-5-5", name="Claude Sonnet 5.5", short="sonnet-5-5",
        patterns=(r"claude-sonnet-5-5",),
        strengths=("complex_impl", "small_change", "docs", "frontend"),
        strengths_est=("tests", "debugging", "review", "research"),
        price=(2, 10), speed="fast", context_k=1000, power=4.1, base_level="high",
        summary="Melhor combinação de velocidade e inteligência; o modelo do código do dia a dia.",
        sources=(ANTHROPIC_MODELS, ANTHROPIC_CHOOSING, CLAUDE_CODE_MODELS, *_BENCH_V2),
        benchmarks=(("terminal", 63.9), ("swe_pro", 95.79), ("livebench", 76.8)), benchmarks_series="v2",
        orchestrator_fit="good",
        orchestrator_note="Ótimo custo-benefício ($2/$10) para orquestrar demandas ágeis e atuar como agente versátil.",
    ),
    ModelInfo(
        # "For high-volume, latency-sensitive tasks such as classification, extraction, and routing";
        # latência "Fastest"; a partir de $0,10/$0,50; 1M; effort padrão medium. Matriz: "sub-agent
        # tasks". Claude Code: "fast and efficient Haiku model for simple tasks"; "costs more per token
        # when its prompt is longer than 100K tokens".
        key="claude-haiku", name="Claude Haiku 5.5", short="haiku",
        patterns=(r"claude-haiku-5-5",),
        strengths=("small_change",), strengths_est=("docs", "research"),
        weaknesses=("complex_impl", "refactor", "large_codebase"),
        price=(0.10, 0.50), price_note="Acima de 100K tokens de prompt: $0,50/$2,50", speed="fastest", context_k=1000, power=2.6, base_level="medium",
        summary="O mais rápido e barato: tarefas simples, de alto volume e subagentes.",
        note="No Claude Code o token encarece com prompt acima de 100K tokens.",
        sources=(ANTHROPIC_MODELS, ANTHROPIC_CHOOSING, CLAUDE_CODE_MODELS, *_BENCH_V2),
        estimated=frozenset({"weaknesses"}),
        benchmarks=(("terminal", 40.0), ("swe_pro", 87.23), ("livebench", 68.9)), benchmarks_series="v2",
        orchestrator_fit="avoid",
        orchestrator_note="Modelo ultraleve para subtarefas mecânicas; evite usar como orquestrador.",
    ),
    # ------------------------------------------------------------------ Google
    ModelInfo(
        key="gemini-4-carbon", name="Gemini 4 Carbon", short="gemini-carbon",
        patterns=(r"gemini-4-carbon", r"gemini-pro-orchestrator"),
        strengths=("complex_impl", "debugging", "research"),
        strengths_est=("refactor", "large_codebase", "review"),
        weaknesses=("small_change",),
        price=(4.0, 20.0),
        speed="moderate", context_k=1049, power=4.6, base_level="medium",
        summary="Flagship de raciocínio profundo da família Gemini 4.",
        note="Preço subiu de $2/$10 para $4/$20 em 01/12/2026.",
        sources=(GEMINI_MODELS, GEMINI_PRICING, AISTUDIO_PRICING, GEMINI_THINKING, ANTIGRAVITY_MODELS, AGY_MEASURED,
                 TBENCH_URL, SWEBENCH_V2_URL, LIVEBENCH_URL),
        estimated=frozenset({"speed", "power", "weaknesses"}),
        benchmarks=(("terminal", 64.5), ("swe_pro", 99.22), ("livebench", 83.3)), benchmarks_series="v2",
        benchmarks_inherited="gemini-4-argon",
        orchestrator_fit="ideal",
        orchestrator_note="Flagship de raciocínio profundo do Google: ideal para orquestrar demandas complexas.",
    ),
    ModelInfo(
        key="gemini-4-argon", name="Gemini 4 Argon", short="gemini-argon",
        patterns=(r"gemini-4-argon", r"gemini-pro-orchestrator-(argon|g1-pro)"),
        strengths=("complex_impl", "debugging", "research"),
        strengths_est=("large_codebase", "refactor", "review"),
        weaknesses=("small_change",),
        price=(2.0, 10.0),
        speed="moderate", context_k=1049, power=4.2, base_level="medium",
        summary="Modelo de fronteira do Google para raciocínio profundo, arquitetura e engenharia de software complexa.",
        note="O Antigravity CLI não lista mais este modelo.",
        sources=(GEMINI_MODELS, GEMINI_PRICING, GEMINI_THINKING, ANTIGRAVITY_MODELS, AGY_MEASURED,
                 TBENCH_URL, SWEBENCH_V2_URL, LIVEBENCH_URL),
        estimated=frozenset({"speed", "power", "weaknesses"}),
        benchmarks=(("terminal", 55.5), ("swe_pro", 99.22), ("livebench", 77.7)), benchmarks_series="v2",
        orchestrator_fit="ideal",
        orchestrator_note="Forte para orquestração, arquitetura e leitura de repositórios grandes (1M tokens).",
    ),
    ModelInfo(
        # Lançado em 2026-11-18. Posicionamento oficial: "frontier-level intelligence with fast end-to-end
        # task completion across complex software engineering, knowledge work, and science workflows";
        # intermediário entre Hydrogen e Carbon. API: $3/$15; contexto 1M (a doc do Antigravity cita até
        # 512K no agy). `agy models` lista gemini-4-neon-{low,medium,high,xhigh}.
        key="gemini-4-neon", name="Gemini 4 Neon", short="gemini-neon",
        patterns=(r"gemini-4-neon", r"gemini-pro-orchestrator-neon"),
        strengths=("complex_impl", "debugging", "frontend"),
        strengths_est=("tests", "small_change", "refactor", "review", "large_codebase"),
        price=(3.0, 15.0), speed="fast", context_k=512, power=4.2, base_level="high",
        summary="Intermediário entre Hydrogen e Carbon: conclusão rápida ponta a ponta e código na família Gemini 4.",
        note="Janela de 512K tokens no Antigravity CLI (API: 1M).",
        sources=(GEMINI_MODELS, GEMINI_4_NEON, GEMINI_PRICING, ANTIGRAVITY_MODELS, AGY_MEASURED,
                 TBENCH_URL, SWEBENCH_V2_URL, LIVEBENCH_URL),
        estimated=frozenset({"speed", "power"}),
        benchmarks=(("terminal", 61.2), ("swe_pro", 99.22), ("livebench", 87.4)), benchmarks_series="v2",
        benchmarks_inherited="gemini-4-argon",
        orchestrator_fit="good",
        orchestrator_note="Rápido e capaz ($3/$15); atende orquestração de demandas médias e brilha como agente.",
    ),
    ModelInfo(
        key="gemini-4-hydrogen", name="Gemini 4 Hydrogen", short="gemini-hydrogen",
        patterns=(r"gemini-4-hydrogen",),
        strengths=("complex_impl", "small_change", "tests", "frontend"),
        strengths_est=("debugging", "docs", "research", "large_codebase"),
        price=(1.50, 7.50), speed="fast", context_k=1049, power=3.8, base_level="high",
        summary="Modelo rápido da família Gemini 4 para execução agêntica, código, testes e frontend com baixa latência.",
        sources=(GEMINI_MODELS, GEMINI_PRICING, GEMINI_THINKING, ANTIGRAVITY_MODELS, AGY_MEASURED, *_BENCH_V2),
        estimated=frozenset({"speed", "power"}),
        benchmarks=(("terminal", 56.4), ("swe_pro", 99.22), ("livebench", 77.0)), benchmarks_series="v2",
        benchmarks_inherited="gemini-4-argon",
        orchestrator_fit="good",
        orchestrator_note="Rápido e econômico ($1,50/$7,50); atende orquestração leve, mas brilha como agente.",
    ),
    ModelInfo(
        # Sem medição de benchmark. Forças e capacidade (um pouco acima do Hydrogen, abaixo do Neon) são
        # estimativas; reavaliar com medição ou histórico. API 1M; até 512K no Antigravity.
        key="gemini-helium", name="Gemini Helium", short="gemini-helium",
        patterns=(r"gemini-helium",),
        strengths_est=("complex_impl", "small_change", "tests", "frontend", "debugging", "docs", "research",
                       "large_codebase"),
        price=(1.50, 7.50), speed="fastest", context_k=512, power=3.7, base_level="medium",
        summary="Modelo Gemini rápido e econômico, ainda sem medição de benchmark.",
        note="Janela de 512K tokens no Antigravity CLI (API: 1M). Sem medição de benchmark.",
        sources=(AISTUDIO_PRICING, ANTIGRAVITY_MODELS, AGY_MEASURED),
        estimated=frozenset({"speed", "power"}),
        orchestrator_fit="good",
        orchestrator_note="Rápido e econômico ($1,50/$7,50); sem medição, prefira-o como agente.",
    ),
    ModelInfo(
        # "Our most intelligent Flash model. Long-horizon software engineering, autonomous agents, and
        # complex enterprise workflows"; entrada 1.048.576 tokens; thinking low/medium/high (padrão
        # medium); $0,75/$3,75 até 31/12/2026 e $1,50/$7,50 a partir de 01/01/2027 (faixa 3).
        key="gemini-3.8-flash", name="Gemini 3.8 Flash", short="gemini-flash",
        patterns=(r"gemini-3\.8-flash(-preview)?",),
        strengths=("complex_impl",), strengths_est=("small_change", "large_codebase", "research", "docs"),
        price=(0.75, 3.75), price_note="Passa a $1,50/$7,50 em 01/01/2027",
        speed="fast", context_k=1049, power=3.2, base_level="medium",
        summary="O Flash mais inteligente: engenharia de software de longo prazo e agentes, barato.",
        note="Preço dobra em 01/01/2027 ($1,50/$7,50).",
        sources=(GEMINI_MODELS, GEMINI_38_FLASH, GEMINI_PRICING, GEMINI_THINKING, ANTIGRAVITY_MODELS, *_BENCH_V2),
        estimated=frozenset({"speed", "power"}),
        benchmarks=(("terminal", 18.2), ("swe_pro", 94.86), ("livebench", 57.3)), benchmarks_series="v2",
        orchestrator_fit="avoid",
        orchestrator_note="Focado em custo baixo e velocidade; prefira Carbon ou Argon para orquestrar.",
    ),
    ModelInfo(
        # "Previous-generation Flash, balancing speed and multimodal capability for general agentic
        # tasks"; "optimized for real-world tasks at a higher speed and lower cost"; 1.048.576 tokens;
        # $0,75/$3,75.
        key="gemini-3.6-flash", name="Gemini 3.6 Flash", short="gemini-flash",
        patterns=(r"gemini-3\.6-flash",),
        strengths_est=("small_change", "docs", "research"),
        price=(0.75, 3.75), speed="fast", context_k=1049, power=2.6, base_level="medium",
        summary="Flash da geração anterior: rápido e barato para tarefas agênticas gerais.",
        sources=(GEMINI_MODELS, GEMINI_36_FLASH, GEMINI_PRICING, *_BENCH),
        estimated=frozenset({"power"}),
        benchmarks=(("terminal", 38), ("swe_pro", 56), ("livebench", 65)),
        orchestrator_fit="avoid",
        orchestrator_note="Flash anterior para tarefas rápidas; pouco indicado como orquestrador.",
    ),
    ModelInfo(
        # Família: Flash sem página própria na doc da API (o Antigravity lista Gemini 3.7 Flash com
        # níveis Low/Medium/High). Valores herdados do 3.6/3.8, todos estimados.
        key="gemini-flash", name="Gemini Flash", short="gemini-flash",
        strengths_est=("small_change", "docs", "research"),
        cost=2, speed="fast", context_k=1049, power=2.6, base_level="medium",
        summary="Família Flash: rápida e barata.",
        sources=(GEMINI_MODELS, ANTIGRAVITY_MODELS),
        estimated=frozenset({"cost", "speed", "context_k", "power", "weaknesses"}),
        orchestrator_fit="avoid",
        orchestrator_note="Família Flash voltada a execução rápida; prefira modelos Pro/Carbon/Argon na orquestração.",
    ),
    ModelInfo(
        # "Advanced intelligence, complex problem-solving skills, and powerful agentic and vibe coding
        # capabilities"; "optimized for software engineering behavior and usability"; 1.048.576 tokens;
        # $2/$12 até 200k (US$4/$18 acima); thinking padrão high; o Antigravity oferece Low e High.
        key="gemini-3.1-pro", name="Gemini 3.1 Pro", short="gemini-pro",
        patterns=(r"gemini-3\.1-pro(-preview)?",),
        strengths=("complex_impl", "debugging"), strengths_est=("frontend", "large_codebase", "research"),
        price=(2, 12), speed="moderate", context_k=1049, power=3.7, base_level="high",
        summary="Inteligência avançada e problemas complexos, código agêntico; mais lento que o Flash.",
        note="Prompt acima de 200k tokens custa o dobro na entrada.",
        sources=(GEMINI_MODELS, GEMINI_31_PRO, GEMINI_PRICING, GEMINI_THINKING, ANTIGRAVITY_MODELS, *_BENCH),
        estimated=frozenset({"speed", "power"}),
        benchmarks=(("terminal", 52), ("swe_pro", 66), ("livebench", 74)),
        orchestrator_fit="good",
        orchestrator_note="Geração anterior Pro; competente, porém superado pelo Gemini 4 Carbon e Argon.",
    ),
    # ------------------------------------------------------------------ OpenAI (Codex)
    ModelInfo(
        # "Our most capable model for complex work across code, apps, and research"; 1,05M tokens;
        # $8/$40 (GPT-6.2); esforço low…max.
        key="gpt-6.2-astra", name="GPT-6.2 Astra", short="gpt-astra",
        patterns=(r"gpt-6\.2-astra",),
        strengths=("complex_impl", "frontend", "research", "refactor"),
        strengths_est=("debugging", "review", "large_codebase"),
        weaknesses=("small_change",), price=(8, 40), speed="slow", context_k=1050, power=4.8,
        summary="Flagship atualizado da OpenAI para trabalho complexo em código, apps e pesquisa.",
        sources=(CODEX_MODELS, OPENAI_MODELS, TBENCH_URL, SWEBENCH_V2_URL, LIVEBENCH_URL),
        estimated=frozenset({"speed", "weaknesses"}),
        benchmarks=(("terminal", 62.1), ("swe_pro", 96.9), ("livebench", 84.9)), benchmarks_series="v2",
        benchmarks_inherited="gpt-6-astra",
        orchestrator_fit="ideal",
        orchestrator_note="Flagship atualizado da OpenAI para arquitetura complexa ($8/$40 por 1M tok).",
    ),
    ModelInfo(
        # Terminal-Bench 4.1 próprio: 67,3% (OpenAI); sem SWE-bench Pro nem LiveBench. Enquanto isso a nota
        # inteira é a do GPT-6.2 Astra (os três componentes), sem misturar medição parcial.
        key="gpt-6.3-astra", name="GPT-6.3 Astra", short="gpt-astra",
        patterns=(r"gpt-6\.3-astra",),
        strengths=("complex_impl", "frontend", "research", "refactor"),
        strengths_est=("debugging", "review", "large_codebase"),
        weaknesses=("small_change",), price=(8, 40), price_note="Acima de 272K tokens: $16/$60",
        speed="slow", context_k=272, power=4.8,
        summary="O mais capaz da OpenAI para trabalho complexo em código, apps e pesquisa; uso pontual.",
        note="Capacidade e benchmark estimados (nota herdada do GPT-6.2 Astra). No Codex abre com 272K, "
             "configurável até 872K.",
        sources=(OPENAI_PRICING, CODEX_MODELS, TBENCH_URL),
        estimated=frozenset({"speed", "power", "weaknesses", "benchmark_avg"}),
        benchmarks=(("terminal", 62.1), ("swe_pro", 96.9), ("livebench", 84.9)), benchmarks_series="v2",
        benchmarks_inherited="gpt-6.2-astra",
        orchestrator_fit="ideal",
        orchestrator_note="Arquitetura complexa ($8/$40 por 1M tok); confira a cota do Codex antes.",
    ),
    ModelInfo(
        # "Our most capable model for complex work across code, apps, and research"; 1,05M tokens;
        # $10/$50; esforço low…max.
        key="gpt-6-astra", name="GPT-6 Astra", short="gpt-astra",
        patterns=(r"gpt-6-astra",),
        strengths=("complex_impl", "frontend", "research"), strengths_est=("debugging", "refactor", "large_codebase"),
        weaknesses=("small_change",), price=(10, 50), speed="slow", context_k=1050, power=4.7,
        summary="O mais capaz da geração 6 da OpenAI para trabalho complexo em código, apps e pesquisa; o mais caro.",
        sources=(CODEX_MODELS, OPENAI_MODELS, *_BENCH),
        estimated=frozenset({"speed", "weaknesses"}),
        benchmarks=(("terminal", 60), ("swe_pro", 79), ("livebench", 85)),
        orchestrator_fit="ideal",
        orchestrator_note="Altíssima capacidade em pesquisa e arquitetura, porém custo muito alto ($10/$50).",
    ),
    ModelInfo(
        # Codex: "For complex coding and agentic workflows, use GPT-6.1 Sol"; "near-Astra performance
        # for complex work at a lower cost than Astra"; 1,05M tokens; $2/$10.
        key="gpt-6.1-sol", name="GPT-6.1 Sol", short="gpt-sol",
        patterns=(r"gpt-6\.1-sol", r"gpt-5\.6-sol"),
        strengths=("complex_impl", "debugging"), strengths_est=("refactor", "tests", "review", "large_codebase"),
        price=(2, 10), speed="moderate", context_k=1050, power=4.2,
        summary="Desempenho próximo do Astra em trabalho complexo, mais barato; o recomendado do Codex.",
        sources=(CODEX_MODELS, OPENAI_MODELS, *_BENCH),
        estimated=frozenset({"speed"}),
        benchmarks=(("terminal", 61), ("swe_pro", 78), ("livebench", 81)),
        orchestrator_fit="ideal",
        orchestrator_note="Melhor escolha no Codex para orquestrar e executar código complexo ($2/$10).",
    ),
    ModelInfo(
        # "Our go-to model for everyday work, from coding to powering agents at scale."; 1,05M tokens
        # (no Codex o padrão é 500K); $2/$10 (acima de 272K: $4/$15). Só o terminal foi medido (tbench 4.1).
        key="gpt-6.2-sol", name="GPT-6.2 Sol", short="gpt-sol",
        patterns=(r"gpt-6\.2-sol",),
        strengths=("complex_impl", "debugging"), strengths_est=("refactor", "tests", "review", "large_codebase"),
        price=(2, 10), price_note="Acima de 272K tokens: $4/$15", speed="moderate", context_k=500, power=4.3,
        summary="O modelo de uso diário da OpenAI, do código a agentes em escala; evolução do 6.1 Sol.",
        note="No Codex o contexto padrão é 500K (API: 1,05M). SWE-bench Pro herdado do GPT-6.1 Sol até haver medição.",
        sources=(CODEX_MODELS, OPENAI_MODELS, OPENAI_GPT62_SOL, *_BENCH_V2),
        estimated=frozenset({"speed"}),
        benchmarks=(("terminal", 61.5), ("swe_pro", 96.11), ("livebench", 80.3)), benchmarks_series="v2",
        benchmarks_inherited="gpt-6.1-sol",
        orchestrator_fit="ideal",
        orchestrator_note="Sucessor do 6.1 Sol no Codex para orquestrar e executar código complexo ($2/$10).",
    ),
    ModelInfo(
        key="gpt-6.1-terra", name="GPT-6.1 Terra", short="gpt-terra",
        patterns=(r"gpt-6\.1-terra", r"gpt-6-terra", r"gpt-5\.6-terra"),
        strengths=("frontend", "small_change", "docs"), strengths_est=("tests", "research", "complex_impl"),
        price=(1, 5), price_note="Acima de 272K tokens: $2/$7,50", speed="fast", context_k=500, power=3.5,
        summary="Modelo ágil e barato da OpenAI: UI, testes e mudanças de porte médio.",
        sources=(CODEX_MODELS, OPENAI_MODELS, TBENCH_URL, SWEBENCH_V2_URL, LIVEBENCH_URL),
        note="No Codex o contexto padrão é 500K (API: 1,05M).",
        estimated=frozenset({"speed", "power"}),
        benchmarks=(("terminal", 53.3), ("swe_pro", 92.37), ("livebench", 78.6)), benchmarks_series="v2",
        benchmarks_inherited="gpt-5.6-terra",
        orchestrator_fit="good",
        orchestrator_note="Modelo ágil e barato ($1/$5), ótimo como agente de UI, testes e mudanças médias.",
    ),
    ModelInfo(
        # "Built to power complex coding and agentic workflows"; 1.050.000 tokens; $2/$10 (entrada acima
        # de 272K custa 2x); substitui o gpt-5.4 no Codex.
        key="gpt-6-sol", name="GPT-6 Sol", short="gpt-sol",
        patterns=(r"gpt-6-sol",),
        strengths=("complex_impl",), strengths_est=("tests", "debugging", "refactor"),
        price=(2, 10), speed="moderate", context_k=1050, power=3.8,
        summary="Código complexo e fluxos agênticos; geração anterior ao 6.1 Sol.",
        sources=(CODEX_MODELS, OPENAI_GPT6_SOL, *_BENCH),
        estimated=frozenset({"speed", "power"}),
        benchmarks=(("terminal", 50), ("swe_pro", 73), ("livebench", 78)),
        orchestrator_fit="good",
        orchestrator_note="Geração anterior ao 6.1 Sol; prefira o GPT-6.1 Sol pelo mesmo preço.",
    ),
    ModelInfo(
        # "Our most efficient model for focused, high-volume tasks, including summarization,
        # extraction, and focused coding"; 1,05M tokens; $0,10/$0,50.
        key="gpt-6-luna", name="GPT-6 Luna", short="gpt-luna",
        patterns=(r"gpt-6-luna", r"gpt-5\.6-luna"),
        strengths=("small_change", "docs"), strengths_est=("research", "tests"),
        weaknesses=("complex_impl", "refactor", "large_codebase"), price=(0.10, 0.50),
        price_note="Acima de 272K tokens: $0,20/$0,75", speed="fast", context_k=272, power=2.4,
        summary="O mais eficiente: tarefas focadas e de alto volume (resumo, extração, código pontual).",
        sources=(CODEX_MODELS, OPENAI_MODELS, OPENAI_GPT6_LUNA, *_BENCH),
        note="No Codex abre com 272K (API: 1,05M).",
        estimated=frozenset({"speed", "weaknesses"}),
        benchmarks=(("terminal", 15), ("swe_pro", 55), ("livebench", 64)),
        orchestrator_fit="avoid",
        orchestrator_note="Modelo econômico para tarefas curtas e alto volume; não recomendado como orquestrador.",
    ),
    ModelInfo(
        # Codex/Cursor: geração 5.3 especializada em código; OpenAI: $1,75/$14, contexto 400K, "Deprecated"
        # (conferido em 2026-11-22). No Cursor o preço pode diferir.
        key="gpt-5.3-codex", name="GPT-5.3 Codex", short="gpt-codex",
        patterns=(r"gpt-5\.3-codex",),
        strengths_est=("complex_impl", "tests", "debugging"),
        price=(1.75, 14), price_note="Preço da OpenAI (Codex); no Cursor pode diferir",
        speed="fast", context_k=400, power=3.5,
        summary="Geração 5.3 da OpenAI especializada em código.",
        sources=(CODEX_MODELS, OPENAI_GPT53_CODEX, CURSOR_MODELS),
        estimated=frozenset({"speed", "power", "weaknesses"}),
        benchmarks=(("terminal", 49), ("swe_pro", 67), ("livebench", 72)),
        orchestrator_fit="good",
    ),
    ModelInfo(
        # Codex: "Previous-generation flagship model", sai do Codex com login ChatGPT em 14/10/2026.
        # Preço de API listado pelo Cursor: $5/$30; até 1M tokens.
        key="gpt-5.5", name="GPT-5.5", short="gpt-5-5",
        patterns=(r"gpt-5\.[45]",),
        strengths_est=("complex_impl",), price=(5, 30), speed="moderate", context_k=1000, power=3.5,
        summary="Carro-chefe da geração anterior.",
        note="Sai do Codex (login ChatGPT) em 14/10/2026.",
        sources=(CODEX_MODELS, CURSOR_MODELS, *_BENCH),
        estimated=frozenset({"speed", "power"}),
        benchmarks=(("terminal", 48), ("swe_pro", 68), ("livebench", 73)),
        orchestrator_fit="good",
    ),
    ModelInfo(
        # "Most powerful open-weight model, fits into an H100 GPU"; 131.072 tokens. No Antigravity: só
        # nível Medium e "Will be removed on November 2, 2026".
        key="gpt-oss-120b", name="GPT-OSS 120B", short="gpt-oss",
        patterns=(r"gpt-oss-120b",),
        strengths_est=("small_change", "docs"), cost=1, price_note="Servido sem cobrança direta por token no agy",
        speed="fast", context_k=131, power=2.2, base_level="medium",
        summary="Modelo aberto da OpenAI servido pelo agy.",
        note="Sai do Antigravity em 18/11/2026.",
        sources=(OPENAI_GPT_OSS, ANTIGRAVITY_MODELS, SWEBENCH_SCALE_URL, *_BENCH),
        estimated=frozenset({"cost", "speed", "power"}),
        benchmarks=(("terminal", 30), ("swe_pro", 16), ("livebench", 58)),
        orchestrator_fit="avoid",
        orchestrator_note="Contexto curto (131k) e modelo leve; use apenas para tarefas simples.",
    ),
    # ------------------------------------------------------------------ Cursor e especialistas
    ModelInfo(
        # "Auto has three modes: Cost, Balance, and Intelligence"; "All Auto modes bill at the list
        # price of the model each request is routed to". Capacidade e custo variam por pedido.
        key="cursor-auto", name="Cursor Auto", short="cursor-auto",
        cost=3, price_note="Cobra o preço do modelo roteado em cada pedido",
        speed="moderate", power=3.4,
        summary="Roteia cada pedido para um modelo; capacidade e custo variam.",
        sources=(CURSOR_MODELS,),
        estimated=frozenset({"cost", "speed", "context_k", "power", "weaknesses"}),
        orchestrator_fit="good",
        orchestrator_note="Roteamento automático do Cursor; para orquestração previsível prefira fixar o modelo.",
    ),
    ModelInfo(
        # Modelo próprio do Cursor, $0,5/$2,5 (variante Fast $3/$15). Sem "melhor para" oficial.
        key="cursor-composer", name="Composer 2.5", short="composer",
        patterns=(r"composer(-2\.5)?(-fast)?",),
        strengths_est=("small_change", "complex_impl", "frontend", "tests"),
        price=(0.5, 2.5), price_note="Incluso na cota semanal do plano Cursor (ref. $0,50/$2,50)",
        speed="fast", context_k=256, power=3.4,
        summary="Modelo próprio do Cursor, a opção própria mais barata.",
        sources=(CURSOR_MODELS,),
        estimated=frozenset({"speed", "context_k", "power", "weaknesses"}),
        benchmarks=(("terminal", 56), ("swe_pro", 63), ("livebench", 70)),
        orchestrator_fit="good",
        orchestrator_note="Modelo nativo rápido do Cursor; excelente custo como agente no plano.",
    ),
    ModelInfo(
        # "Jointly trained by Cursor and SpaceXAI"; $2/$6; "Long context (>256k input) bills at 2x,
        # up to 500k".
        key="cursor-grok", name="Grok 4.7", short="grok",
        patterns=(r"(cursor-)?grok-4\.[567](-fast)?(-500k)?",),
        strengths_est=("small_change", "research", "debugging"),
        price=(2, 6), price_note="Incluso na cota semanal do plano Cursor (ref. $2/$6)",
        speed="fast", context_k=500, power=3.2,
        summary="Treinado em conjunto por Cursor e SpaceXAI.",
        sources=(CURSOR_MODELS, TBENCH_URL),
        estimated=frozenset({"speed", "power", "weaknesses"}),
        benchmarks=(("terminal", 39), ("swe_pro", 65), ("livebench", 71)),
        orchestrator_fit="avoid",
        orchestrator_note="Apesar de ir bem em testes isolados, oscila em fluxos longos de terminal (39% no "
                          "Terminal-Bench); prefira como agente.",
    ),
    ModelInfo(
        key="muse-wonder", name="Muse Wonder 1.0", short="muse",
        patterns=(r"muse-wonder(-1\.0)?",),
        strengths_est=("complex_impl", "refactor", "debugging"),
        price=(4, 20), speed="moderate", context_k=1000, power=3.9,
        summary="Especialista agêntico multi-arquivo disponível no Cursor.",
        sources=(CURSOR_MODELS, TBENCH_URL),
        estimated=frozenset({"speed", "context_k", "power", "weaknesses"}),
        benchmarks=(("terminal", 47), ("swe_pro", 74), ("livebench", 76)),
        orchestrator_fit="good",
        orchestrator_note="Especialista agêntico multi-arquivo disponível no Cursor ($4/$20).",
    ),
    ModelInfo(
        key="kimi-k3", name="Kimi K3", short="kimi",
        patterns=(r"kimi-k(3(-pro)?|2\.7-code)",),
        strengths_est=("complex_impl", "large_codebase", "research"),
        price=(3, 15), speed="moderate", context_k=1000, power=3.8,
        summary="Forte leitura de contexto longo e engenharia de software.",
        sources=(CURSOR_MODELS, TBENCH_URL),
        estimated=frozenset({"speed", "power", "weaknesses"}),
        benchmarks=(("terminal", 58), ("swe_pro", 68), ("livebench", 76)),
        orchestrator_fit="good",
        orchestrator_note="Forte leitura de contexto longo (1M) e engenharia de software ($3/$15).",
    ),
    ModelInfo(
        # Moonshot, 2026-10-23: $2/$10, 1M. Cursor (cursor.com/docs/models, 2026-11-22) NÃO lista o K3.1.
        key="kimi-k3.1-pro", name="Kimi K3.1 Pro", short="kimi-k3.1",
        patterns=(r"kimi-k3\.1(-pro)?(-highspeed)?",),
        strengths_est=("complex_impl", "large_codebase", "research"),
        price=(2, 10), speed="moderate", context_k=1000, power=3.9,
        summary="Evolução do Kimi K3: contexto longo e engenharia de software.",
        note="O Cursor não lista o K3.1 (conferido em 2026-11-22). SWE-bench Pro e LiveBench herdados do Kimi K3 até haver medição.",
        sources=(TBENCH_URL,),
        estimated=frozenset({"speed", "power", "weaknesses"}),
        benchmarks=(("terminal", 60), ("swe_pro", 68), ("livebench", 76)),
        benchmarks_inherited="kimi-k3",
        orchestrator_fit="good",
        orchestrator_note="Contexto longo (1M) e engenharia de software a $2/$10.",
    ),
    ModelInfo(
        key="deepseek-flash", name="DeepSeek V4.1 Flash", short="deepseek",
        patterns=(r"deepseek-v4\.?1-flash(-\d+)?",),
        strengths_est=("small_change", "tests", "debugging", "docs"),
        price=(0.30, 1.20), price_note="Fora de pico cai pela metade ($0,15/$0,60)",
        speed="fast", context_k=1000, power=3.2,
        summary="Altíssima eficiência financeira para execução rápida.",
        sources=(CURSOR_MODELS, DEEPSEEK_PRICING, TBENCH_URL),
        estimated=frozenset({"speed", "power", "weaknesses"}),
        benchmarks=(("terminal", 42), ("swe_pro", 67), ("livebench", 72)),
        orchestrator_fit="avoid",
        orchestrator_note="Altíssima eficiência financeira para execução rápida; não indicado para orquestrar.",
    ),
    ModelInfo(
        key="glm-5", name="GLM 5.2", short="glm",
        patterns=(r"glm-5(\.2)?",),
        strengths_est=("small_change", "docs", "tests"),
        price=(1.40, 4.40), price_note="Preço do Cursor (API Z.ai: $1,40/$4,40)", speed="fast", context_k=1000, power=3.1,
        summary="Modelo aberto econômico para tarefas simples.",
        sources=(CURSOR_MODELS, TBENCH_URL),
        estimated=frozenset({"speed", "power", "weaknesses"}),
        benchmarks=(("terminal", 40), ("swe_pro", 66), ("livebench", 70)),
        orchestrator_fit="avoid",
        orchestrator_note="Modelo aberto econômico; indicado como agente de tarefas simples.",
    ),
    ModelInfo(
        # Zhipu, 2026-08-18. Cursor lista GLM 5.2 e 5.3 a $1,4/$4,4 (cursor.com/docs/models, 2026-11-22).
        key="glm-5.3", name="GLM 5.3", short="glm-5.3",
        patterns=(r"glm-5\.3",),
        strengths_est=("small_change", "docs", "tests"),
        price=(1.40, 4.40), speed="fast", context_k=1000, power=3.2,
        summary="Modelo aberto econômico para tarefas simples.",
        note="SWE-bench Pro e LiveBench herdados do GLM 5.2 até haver medição.",
        sources=(CURSOR_MODELS, TBENCH_URL),
        estimated=frozenset({"speed", "power", "weaknesses"}),
        benchmarks=(("terminal", 41), ("swe_pro", 66), ("livebench", 70)),
        benchmarks_inherited="glm-5",
        orchestrator_fit="avoid",
        orchestrator_note="Modelo aberto econômico; indicado como agente de tarefas simples.",
    ),
    # ------------------------------------------------------------------ fora do catálogo
    ModelInfo(
        key="generic", name="Modelo não catalogado", short="",
        cost=3, speed="moderate", power=3,
        summary="Modelo fora do catálogo: sem pontos fortes conhecidos.",
        estimated=frozenset({"cost", "speed", "context_k", "power", "weaknesses"}),
        orchestrator_fit="unknown",
        orchestrator_note="Modelo fora do catálogo: verifique se sustenta contexto longo e chamadas MCP antes de "
                          "usar como orquestrador.",
    ),
)}

# Aliases que o Claude Code aceita em --model: "default" = Opus 5.6 nos planos Pro/Max/Team/Enterprise
# e na API; "best" = Fable onde disponível; "opusplan" executa com Sonnet.
CLAUDE_ALIASES = {
    "opus": "claude-opus", "default": "claude-opus", "sonnet": "claude-sonnet", "opusplan": "claude-sonnet",
    "haiku": "claude-haiku", "fable": "claude-fable", "best": "claude-fable",
}
CURSOR_ALIASES = {"auto": "cursor-auto"}
CODEX_ALIASES = {
    "default": "gpt-6.2-sol",
    "sol": "gpt-6.2-sol",
    "astra": "gpt-6.3-astra",
    "terra": "gpt-6.1-terra",
    "luna": "gpt-6-luna",
    "gpt-5.5": "gpt-5.5",
}
# Versões fora do catálogo caem na família (tudo estimado). A ordem importa: a 1ª que casar vale.
FAMILIES: tuple[tuple[str, str], ...] = (
    (r"fable|mythos", "claude-fable"),
    (r"opus", "claude-opus"),
    (r"sonnet", "claude-sonnet"),
    (r"haiku", "claude-haiku"),
    (r"gemini.*helium", "gemini-helium"),
    (r"gemini.*neon", "gemini-4-neon"),
    (r"gemini.*argon", "gemini-4-argon"),
    (r"gemini.*hydrogen", "gemini-4-hydrogen"),
    (r"gemini.*carbon", "gemini-4-carbon"),
    (r"gemini.*flash", "gemini-flash"),
    (r"gemini.*pro", "gemini-3.1-pro"),
    (r"gpt-6\.2.*astra", "gpt-6.2-astra"),
    (r"gpt-6\.[3-9].*astra", "gpt-6.3-astra"),
    (r"gpt.*astra", "gpt-6-astra"),
    (r"gpt-6\.2.*sol", "gpt-6.2-sol"),
    (r"gpt.*sol", "gpt-6.1-sol"),
    (r"gpt.*terra", "gpt-6.1-terra"),
    (r"gpt.*luna", "gpt-6-luna"),
    (r"gpt-oss", "gpt-oss-120b"),
    (r"gpt-5\.[1234]", "gpt-5.3-codex"),
    (r"composer", "cursor-composer"),
    (r"grok", "cursor-grok"),
    (r"muse", "muse-wonder"),
    (r"kimi.*k3\.1", "kimi-k3.1-pro"),
    (r"kimi", "kimi-k3"),
    (r"deepseek", "deepseek-flash"),
    (r"glm.*5\.3", "glm-5.3"),
    (r"glm", "glm-5"),
)
ALL_FIELDS = frozenset({"cost", "speed", "context_k", "power", "weaknesses", "benchmark_avg"})

# Modelo recomendado como executor ao detectar cada CLI:
# claude: "the latest Sonnet model for daily coding tasks"; agy/gemini: o Gemini 4 Hydrogen (o Flash saiu
# do `agy models`); codex: o GPT-6.2 Sol, o modelo de uso diário da OpenAI.
RECOMMENDED = {
    "claude": "sonnet", "agy": "gemini-4-hydrogen-medium", "gemini": "gemini-4-hydrogen", "codex": "gpt-6.2-sol",
}


def split_level(model: str) -> tuple[str, str | None]:
    """'gemini-3.8-flash-high' → ('gemini-3.8-flash', 'high'); sem sufixo de nível → (model, None)."""
    match = _LEVEL_SUFFIX_RE.fullmatch(model)
    return (match.group(1), match.group(2)) if match else (model, None)


def join_level(base: str, level: str | None) -> str:
    """Compõe modelo-base + sufixo de nível; sem nível ou 'default' devolve `base`."""
    if not level or base == "default":
        return base
    return f"{base}-{level}"


def _en(lang: Any) -> bool:
    return lang == "en"


def task_type_labels(lang: Any = "pt-BR") -> dict[str, str]:
    """Rótulos dos tipos de tarefa no idioma (as chaves são o contrato e não mudam)."""
    return dict(_i18n.TASK_TYPES_EN) if _en(lang) else dict(TASK_TYPES)


def difficulty_labels(lang: Any = "pt-BR") -> dict[str, str]:
    return dict(_i18n.DIFFICULTIES_EN) if _en(lang) else dict(DIFFICULTIES)


def speed_labels(lang: Any = "pt-BR") -> dict[str, str]:
    return dict(_i18n.SPEEDS_EN) if _en(lang) else dict(SPEEDS)


def legend(lang: Any = "pt-BR") -> dict[str, str]:
    return dict(_i18n.LEGEND_EN) if _en(lang) else dict(LEGEND)


def _model_text(info: ModelInfo, field: str, lang: Any) -> str:
    """Texto do modelo (`summary`, `note`, `price_note`, `orchestrator_note`) no idioma; sem variante en
    devolve vazio (teste garante que todo modelo tem variante)."""
    if _en(lang):
        return _i18n.MODEL_TEXTS_EN.get(info.key, {}).get(field, "")
    return str(getattr(info, field))


def cli_efforts(lang: Any = "pt-BR") -> dict[str, dict[str, Any]]:
    """Mapa de especificação de effort/reasoning por CLI, para expor à interface."""
    return {
        key: {
            "mode": info.effort.mode,
            "label": info.effort.label,
            "levels": list(info.effort.levels),
            "flag": info.effort.flag,
            "note": _i18n.EFFORT_NOTES_EN.get(key, "") if _en(lang) else info.effort.note,
        }
        for key, info in CLI_INFO.items()
    }


# Capacidade por nível de raciocínio (a mesma curva de efficiency.LEVEL_POWER).
_LEVEL_POWER = {"none": -0.4, "minimal": -0.35, "low": -0.25, "medium": 0.0, "high": 0.25, "xhigh": 0.4,
                "max": 0.5, "ultra": 0.55}


def _with_level(info: ModelInfo, level: str | None) -> ModelInfo:
    """Ajusta power e velocidade ao nível de raciocínio, de forma estritamente monotônica: cada nível tem
    seu próprio offset de power (`_LEVEL_POWER`); acima do padrão desloca a velocidade um degrau (dois a
    partir de +0,5) para mais lenta, abaixo dele um degrau para mais rápida. Direção pela doc de thinking do Gemini
    (mais nível = mais raciocínio, custo e latência); a magnitude é estimada."""
    if (not level or not info.base_level or level == info.base_level
            or level not in _LEVEL_POWER or info.base_level not in _LEVEL_POWER):
        return info
    delta_p = _LEVEL_POWER[level] - _LEVEL_POWER[info.base_level]
    power = round(max(1.0, min(5.0, info.power + delta_p)), 2)
    speeds = list(SPEEDS)  # slow, moderate, fast, fastest: índice maior = mais rápido
    steps = 2 if delta_p >= 0.5 else 1  # mais lento: 2 degraus a partir de +0,5; mais rápido: 1
    shift = -steps if delta_p > 0 else steps
    speed = speeds[max(0, min(len(speeds) - 1, speeds.index(info.speed) + shift))]
    return replace(info, speed=speed, power=power, estimated=info.estimated | {"speed", "power"})


_THINKING_RE = re.compile(r"-thinking(?=-|$)")
_EXTRA_HIGH_RE = re.compile(r"^(.+)-extra-high(-fast)?$")


def _split_model(raw: str) -> tuple[str, str | None]:
    """Modelo-base e nível do id configurado, entendendo os sufixos compostos do Cursor e do agy:
    `-thinking` sai, `-extra-high` = xhigh, `<nível>-fast` = nível + variante rápida (`composer-2.5-fast`
    não tem nível: fica como está)."""
    raw = _THINKING_RE.sub("", raw)
    extra = _EXTRA_HIGH_RE.fullmatch(raw)
    if extra:
        return extra.group(1), "xhigh"
    base, level = split_level(raw)
    if level is None and base.endswith("-fast"):
        stem, inner = split_level(base.removesuffix("-fast"))
        if inner:
            return stem, inner
    return base, level


def _lookup_base(cli: str, model: str) -> tuple[ModelInfo, str, str | None]:
    """Como `lookup`, mas sem aplicar o ajuste do nível (a entrada com o power do `base_level`)."""
    raw = (model or "default").strip().lower().removesuffix("[1m]")
    if cli == "claude" and raw in CLAUDE_ALIASES:
        return MODELS[CLAUDE_ALIASES[raw]], "exact", None
    if cli == "codex" and raw in CODEX_ALIASES:
        return MODELS[CODEX_ALIASES[raw]], "exact", None
    if cli == "cursor" and raw in CURSOR_ALIASES:
        return MODELS[CURSOR_ALIASES[raw]], "exact", None
    base, level = _split_model(raw)
    for info in MODELS.values():
        if any(re.fullmatch(p, base) for p in info.patterns):
            return info, "exact", level
    for pattern, key in FAMILIES:
        if re.search(pattern, base):
            info = MODELS[key]
            family = replace(
                info, strengths=(), strengths_est=tuple(dict.fromkeys(info.strengths + info.strengths_est)),
                estimated=ALL_FIELDS,
            )
            return family, "family", level
    return MODELS["generic"], "generic", level


def lookup(cli: str, model: str) -> tuple[ModelInfo, str, str | None]:
    """(entrada, 'exact' | 'family' | 'generic', nível) do modelo configurado num CLI."""
    info, match, level = _lookup_base(cli, model)
    return _with_level(info, level), match, level


def describe(command: str, adapter: str, provider_id: str, model: str, lang: Any = "pt-BR") -> dict[str, Any]:
    """Ficha do catálogo para uma IA + modelo (o que a tela de papéis mostra como pré-preenchido)."""
    cli = CLI_INFO[cli_key(command, adapter, provider_id)]
    base_info, match, level = _lookup_base(cli.key, model)
    info = _with_level(base_info, level)
    bdict = dict(info.benchmarks)
    composite = benchmark_composite(bdict)
    adjusted = None if composite is None else max(0, min(100, composite + round((info.power - base_info.power) * 8)))
    en = _en(lang)
    cli_note = _i18n.CLI_NOTES_EN.get(cli.key, "") if en else cli.note
    family = "family" if en else "família"
    return {
        "cli": cli.key, "cli_name": _i18n.CLI_NAME_GENERIC_EN if en and cli.key == "generic" else cli.name,
        "model": model, "entry": info.key, "match": match,
        "model_name": (_i18n.GENERIC_MODEL_NAME_EN if en and info.key == "generic" else info.name)
        if match != "family" else f"{info.name} ({family})",
        "level": level,
        "base_level": info.base_level,
        "default_effort": info.base_level if cli.key == "claude" else None,
        "effort_mode": cli.effort.mode,
        "effort_label": cli.effort.label,
        "effort_levels": list(cli.effort.levels),
        "effort_note": _i18n.EFFORT_NOTES_EN.get(cli.key, "") if en else cli.effort.note,
        "strengths": list(info.strengths), "strengths_est": list(info.strengths_est),
        "avoid_for": list(info.weaknesses), "cost": info.cost_tier, "price": list(info.price) if info.price else None,
        "power": info.power, "speed": info.speed, "context_k": info.context_k,
        "mcp": cli.mcp, "shell": cli.shell, "turn_end": cli.turn_end,
        "usage": _i18n.CLI_USAGE_EN.get(cli.key, cli.usage) if en else cli.usage,
        "summary": _model_text(info, "summary", lang),
        "note": " ".join(n for n in (_model_text(info, "note", lang), cli_note) if n),
        "sources": list(dict.fromkeys(info.sources + cli.sources)),
        "estimated": sorted(info.estimated | cli.estimated),
        "short_id": info.short or provider_id or cli.key,
        "blended_price": blended_usd(info.price), "price_note": _model_text(info, "price_note", lang),
        "benchmarks": bdict if bdict else None, "benchmark_avg": adjusted,
        "benchmarks_inherited": info.benchmarks_inherited or None,
        "benchmarks_series": info.benchmarks_series if bdict else None,
        "orchestrator_fit": info.orchestrator_fit if cli.mcp is not False else "avoid",
        "orchestrator_note": _model_text(info, "orchestrator_note", lang),
    }


def recommended_model(cli: str, models: list[str]) -> str:
    """Modelo sugerido para o agente criado ao detectar um CLI."""
    wanted = RECOMMENDED.get(cli)
    if wanted and (cli == "claude" or wanted in models):  # o Claude Code aceita os aliases sempre
        return wanted
    if cli == "agy":
        return next((m for m in models if "hydrogen-medium" in m), models[0] if models else "default")
    if cli in ("codex", "cursor", "generic"):
        return "default"
    return models[0] if models else "default"


# ---------------------------------------------------------------------------------------- executores
def _valid(types: Any) -> list[str]:
    return [t for t in dict.fromkeys(types or []) if t in TASK_TYPES]


def _catalog_summaries(entry: str) -> set[str]:
    """Resumos do modelo do catálogo em todos os idiomas (para reconhecer descrição que é só uma cópia)."""
    info = MODELS.get(entry)
    out = {info.summary.strip()} if info else set()
    out.add(_i18n.MODEL_TEXTS_EN.get(entry, {}).get("summary", "").strip())
    out.discard("")
    return out


def executor_view(profile: Any, provider: Any, history: dict[str, dict] | None = None,
                  lang: Any = "pt-BR") -> dict[str, Any]:
    """
    Junta a ficha do catálogo com o que o usuário escreveu no perfil (o usuário vence) e com o
    histórico do provider+modelo. Pontos fortes estimados chegam com `*`.
    """
    card = describe(provider.command, provider.adapter, provider.id, profile.model, lang)
    from_user = []
    if profile.strengths is not None:
        strengths = _valid(profile.strengths)
        from_user.append("strengths")
    else:
        strengths = card["strengths"] + [f"{t}*" for t in card["strengths_est"]]
    if profile.avoid_for is not None:
        avoid = _valid(profile.avoid_for)
        from_user.append("avoid_for")
    else:
        avoid = list(card["avoid_for"])
    strengths = [s for s in strengths if s.rstrip("*") not in avoid]  # conflito: evitar vence
    estimated = [e for e in card["estimated"] if not (e == "weaknesses" and profile.avoid_for is not None)]
    cost = card["cost"]
    if profile.cost_tier is not None:
        cost = profile.cost_tier
        from_user.append("cost")
        estimated = [e for e in estimated if e != "cost"]
    description = profile.description.strip()
    if description and description in _catalog_summaries(card["entry"]):
        description = ""  # cópia antiga do resumo do catálogo (qualquer idioma): não é texto do usuário
    if description:
        from_user.append("description")
    return {
        "id": profile.id, "label": profile.label or profile.id, "cli": card["cli"], "model": profile.model,
        "model_name": card["model_name"], "level": card["level"],
        "effort": getattr(profile, "effort", "") or card["default_effort"] or "",
        "strengths": strengths, "avoid_for": avoid,
        "cost": cost, "power": card["power"], "speed": card["speed"], "context_k": card["context_k"],
        "price": card["price"], "blended_price": card["blended_price"], "price_note": card["price_note"],
        "benchmark_avg": card["benchmark_avg"], "benchmarks_series": card["benchmarks_series"],
        "mcp": card["mcp"], "shell": card["shell"],
        "description": description or card["summary"], "note": card["note"],
        "from_user": from_user, "estimated": [e.replace("weaknesses", "avoid_for") for e in estimated],
        "history": history or {},
    }


SPEED_ORDER = {"fastest": 0, "fast": 1, "moderate": 2, "slow": 3}


def history_adjust(stats: dict[str, Any] | None) -> int:
    """Ajuste do histórico no score: só conta com amostra mínima (`weighs`)."""
    if not stats or not stats.get("weighs"):
        return 0
    ok, fix = stats.get("ok") or 0.0, stats.get("fix") or 0.0
    if ok < 0.5:
        return -2
    if ok < 0.7 or fix > 0.5:
        return -1
    if ok >= 0.8 and fix <= 0.25:
        return 1
    return 0


def fit_score(executor: dict[str, Any], task_type: str) -> int:
    """+3 forte confirmado (ou escolhido pelo usuário), +2 forte estimado (`*`), 0 neutro, −3 evitar,
    mais o ajuste do histórico."""
    strengths = executor["strengths"]
    if task_type in executor["avoid_for"]:
        base = -3
    elif task_type in strengths:
        base = 3
    elif f"{task_type}*" in strengths:
        base = 2
    else:
        base = 0
    return base + history_adjust(executor["history"].get(task_type))


# Cota (quota.py): quem está acabando desce no ranking. `warning` perde 1 ponto de score (um saudável igualmente
# bom passa na frente, mas um modelo forte em warning ainda aparece bem); `critical` fica abaixo de todos os
# ok/warning; `exhausted` vai para o fim absoluto, só como último recurso.
QUOTA_TIER = {"critical": 1, "exhausted": 2}
QUOTA_SCORE_ADJUST = {"warning": -1}


def quota_status(executor: dict[str, Any]) -> str:
    """Status de cota do agente (`ok`, `warning`, `critical`, `exhausted`); sem leitura = `ok`."""
    quota = executor.get("quota")
    return str(quota.get("status") or "ok") if isinstance(quota, dict) else "ok"


def _price_key(executor: dict[str, Any]) -> tuple[int, float]:
    """Desempate por preço: a faixa `cost` e, dentro dela, o preço combinado (as faixas seguem o preço
    oficial). Sem preço, ou com o custo definido pelo usuário, vale só a faixa."""
    price = None if "cost" in (executor.get("from_user") or ()) else executor.get("blended_price")
    return executor["cost"], float("inf") if price is None else price


def _has_history(executor: dict[str, Any]) -> bool:
    return any((h or {}).get("n") for h in (executor.get("history") or {}).values())


def _rank_key(scored: tuple[int, dict[str, Any]]) -> tuple[Any, ...]:
    score, e = scored
    status = quota_status(e)
    return (QUOTA_TIER.get(status, 0), -(score + QUOTA_SCORE_ADJUST.get(status, 0)), _price_key(e),
            SPEED_ORDER.get(e["speed"], 2), not _has_history(e), -e["power"])


def ranking(executors: list[dict[str, Any]]) -> dict[str, list[str]]:
    """
    Ordem por tipo de tarefa para dificuldade normal: primeiro a faixa de cota (ok/warning, depois critical,
    por fim exhausted); dentro dela, maior score (com −1 para `warning`); empate → mais barato, mais rápido
    e, por fim, mais forte. Quem tem score negativo (evitar) fica fora.
    """
    out: dict[str, list[str]] = {}
    for task_type in TASK_TYPES:
        scored = [(fit_score(e, task_type), e) for e in executors]
        ordered = sorted(((s, e) for s, e in scored if s >= 0), key=_rank_key)
        out[task_type] = [e["id"] for _, e in ordered]
    return out


# Custo 5 é de uso pontual: fica no fim das duas listas de `choices`.
SPOT_USE_COST = 5


def _high_key(executor: dict[str, Any], task_type: str) -> tuple[Any, ...]:
    strong = task_type in executor["strengths"] or f"{task_type}*" in executor["strengths"]
    benchmark = executor.get("benchmark_avg")
    return (executor["cost"] >= SPOT_USE_COST, QUOTA_TIER.get(quota_status(executor), 0), not strong,
            -executor["power"], -(benchmark if benchmark is not None else -1), _price_key(executor))


def _provider_of(executor: dict[str, Any]) -> Any:
    return executor.get("provider") or executor.get("cli")


def _top_three(ordered: list[dict[str, Any]]) -> list[str]:
    """Três primeiros; se forem todos da mesma IA e houver candidato de outra, o 3º passa a ser o melhor dela."""
    top = ordered[:3]
    if len(top) == 3 and len({_provider_of(e) for e in top}) == 1:
        other = next((e for e in ordered[3:] if _provider_of(e) != _provider_of(top[0])), None)
        if other:
            top[2] = other
    return [e["id"] for e in top]


def choices(executors: list[dict[str, Any]]) -> dict[str, dict[str, list[str]]]:
    """
    1ª, 2ª e 3ª opção por tipo de tarefa: `normal` (dificuldade low/medium) e `high`. Ficam fora quem tem
    o tipo em `avoid_for`, IA desativada (`enabled` falso), CLI sabidamente não instalado (`installed`
    falso; sem informação = disponível) e cota esgotada, a não ser que não sobre ninguém.
    """
    pool = [e for e in executors if e.get("enabled") is not False and e.get("installed") is not False]
    out: dict[str, dict[str, list[str]]] = {}
    for task_type in TASK_TYPES:
        fit = [e for e in pool if task_type not in e["avoid_for"]]
        alive = [e for e in fit if quota_status(e) != "exhausted"] or fit
        normal = sorted(alive, key=lambda e: (e["cost"] >= SPOT_USE_COST,
                                              *_rank_key((fit_score(e, task_type), e))))
        high = sorted(alive, key=lambda e: _high_key(e, task_type))
        out[task_type] = {"normal": _top_three(normal), "high": _top_three(high)}
    return out


LEGEND = {
    "strengths": "tipos de tarefa em que é forte; '*' = estimado (sem confirmação na doc oficial)",
    "avoid_for": "tipos de tarefa para não usar este agente",
    "cost": "1 = mais barato … 5 = mais caro (preço oficial por token; cota da assinatura segue a mesma ordem)",
    "price": "preço oficial em US$ por 1M de tokens [entrada, saída] (null = sem preço direto)",
    "blended_price": "US$ por 1M de tokens no perfil agêntico típico (80% entrada + 20% saída)",
    "benchmark_avg": "média ponderada 0–100 de Terminal-Bench 4.1 (40%), SWE-bench Pro (35%) e LiveBench 2.0 (25%), "
                     "ajustada pelo nível de raciocínio (null = sem medição); compare só dentro da mesma "
                     "`benchmarks_series`",
    "benchmarks_series": "v2 = SWE-bench Pro split V2; v1 = série anterior, não comparável com a v2",
    "benchmarks_inherited": "modelo de onde vieram notas ainda sem medição própria (null = medidas); `note` diz "
                            "quando a herança vai além do SWE-bench Pro",
    "power": "capacidade relativa 1–5 (posicionamento oficial de cada fornecedor; entre fornecedores é estimado)",
    "speed": "fastest > fast > moderate > slow",
    "context_k": "janela de contexto em milhares de tokens (null = desconhecida)",
    "shell": "executa comandos (build, testes); null = não confirmado",
    "history": "por tipo: n = concluídas+falhas, ok = taxa de sucesso, fix = taxa de correção via "
               "send_to_agent, min = duração média, usd = custo médio; só pesa com weighs = true",
    "quota": "cota restante do agente (null = sem leitura): status ok/warning/critical/exhausted, remaining_pct, "
             "window (+ group), resets_in, pace (> 1 = gastando mais rápido que o ritmo uniforme da janela), "
             "expired (janela já renovou: sem restrição); o ranking rebaixa critical e exhausted",
    "choices": "1ª, 2ª e 3ª opção por tipo: `normal` (low/medium) e `high`",
    "from_user": "campos que vêm da configuração do usuário (valem sobre o catálogo)",
    "estimated": "campos do catálogo sem confirmação na documentação oficial",
}
