"""
Textos do catálogo por idioma. O pt-BR continua nos próprios dados de `catalog.py`; aqui ficam as
variantes en (rótulos de taxonomia, legenda, fichas de modelo e notas de CLI). As CHAVES (task types,
dificuldades, ids de modelo) são o contrato do schema e não mudam entre idiomas.
"""
from __future__ import annotations

TASK_TYPES_EN: dict[str, str] = {
    "complex_impl": "complex implementation",
    "small_change": "small/mechanical change",
    "frontend": "frontend/UI",
    "tests": "tests",
    "debugging": "debugging",
    "refactor": "broad refactoring",
    "review": "review",
    "research": "research",
    "docs": "documentation",
    "large_codebase": "large codebase analysis",
}
DIFFICULTIES_EN: dict[str, str] = {"low": "low", "medium": "medium", "high": "high"}
SPEEDS_EN: dict[str, str] = {"slow": "slow", "moderate": "moderate", "fast": "fast", "fastest": "very fast"}

LEGEND_EN: dict[str, str] = {
    "strengths": "task types it is strong at; '*' = estimated (not confirmed by the official docs)",
    "avoid_for": "task types this agent should not be used for",
    "cost": "1 = cheapest … 5 = most expensive (official per-token price; subscription quota follows the same order)",
    "price": "official price in US$ per 1M tokens [input, output] (null = no direct price)",
    "blended_price": "US$ per 1M tokens in the typical agentic profile (80% input + 20% output)",
    "benchmark_avg": "weighted 0–100 average of Terminal-Bench 4.1 (40%), SWE-bench Pro (35%) and LiveBench 2.0 "
                     "(25%), adjusted by reasoning level (null = not measured); compare only within the same "
                     "`benchmarks_series`",
    "benchmarks_series": "v2 = SWE-bench Pro V2 split; v1 = previous series, not comparable with v2",
    "benchmarks_inherited": "model the scores without their own measurement came from (null = measured); `note` says "
                            "when the inheritance goes beyond SWE-bench Pro",
    "power": "relative capability 1–5 (each vendor's official positioning; estimated across vendors)",
    "speed": "fastest > fast > moderate > slow",
    "context_k": "context window in thousands of tokens (null = unknown)",
    "shell": "runs commands (build, tests); null = not confirmed",
    "history": "per type: n = completed+failed, ok = success rate, fix = fix rate via send_to_agent, "
               "min = average duration, usd = average cost; only counts when weighs = true",
    "quota": "agent's remaining quota (null = not read): status ok/warning/critical/exhausted, remaining_pct, "
             "window (+ group), resets_in, pace (> 1 = spending faster than the window's even pace), "
             "expired (window already renewed: no restriction); the ranking demotes critical and exhausted",
    "choices": "1st, 2nd and 3rd option per type: `normal` (low/medium) and `high`",
    "from_user": "fields that come from the user's configuration (they win over the catalog)",
    "estimated": "catalog fields not confirmed by the official documentation",
}

# Textos en por chave de modelo: summary, note, price_note, orchestrator_note.
MODEL_TEXTS_EN: dict[str, dict[str, str]] = {
    "claude-fable": {
        "summary": "Anthropic's most capable: demanding reasoning and long agentic work. The most expensive.",
        "note": "Depending on the plan, usage may be billed to extra credits.",
        "orchestrator_note": "Ideal for critical architectures and long sessions; high cost ($8/$40 per 1M tok).",
    },
    "claude-opus": {
        "summary": "Long agentic coding: hours-long autonomous agents, large refactors, complex systems.",
        "note": "Capability and benchmark inherited from Claude Opus 5.5, not measured yet. Requires Claude Code 2.1.354 or newer.",
        "orchestrator_note": "Recommended main orchestrator on Claude: excellent multi-file planning and native MCP.",
    },
    "claude-opus-5-5": {
        "summary": "Long agentic coding: hours-long autonomous agents, large refactors, complex systems.",
        "orchestrator_note": "Recommended main orchestrator on Claude: excellent multi-file planning and native MCP.",
    },
    "claude-sonnet": {
        "summary": "Best mix of speed and intelligence; the everyday coding model.",
        "note": "Capability and benchmark inherited from Claude Sonnet 5.5, not measured yet. Requires Claude Code 2.1.354 or newer.",
        "orchestrator_note": "Great value ($2/$10) to orchestrate agile demands and act as a versatile agent.",
    },
    "claude-sonnet-5-5": {
        "summary": "Best mix of speed and intelligence; the everyday coding model.",
        "orchestrator_note": "Great value ($2/$10) to orchestrate agile demands and act as a versatile agent.",
    },
    "claude-haiku": {
        "summary": "The fastest and cheapest: simple, high-volume tasks and subagents.",
        "note": "In Claude Code the token gets pricier with prompts above 100K tokens.",
        "price_note": "Above 100K prompt tokens: $0.50/$2.50",
        "orchestrator_note": "Ultralight model for mechanical subtasks; avoid using it as an orchestrator.",
    },
    "gemini-4-carbon": {
        "summary": "Flagship deep-reasoning model of the Gemini 4 family.",
        "note": "Price went from $2/$10 to $4/$20 on 12/01/2026.",
        "orchestrator_note": "Google's flagship deep-reasoning model: ideal to orchestrate complex demands.",
    },
    "gemini-4-argon": {
        "summary": "Google's frontier model for deep reasoning, architecture and complex software engineering.",
        "note": "The Antigravity CLI no longer lists this model.",
        "orchestrator_note": "Strong for orchestration, architecture and reading large repositories (1M tokens).",
    },
    "gemini-4-neon": {
        "summary": "Between Hydrogen and Carbon: fast end-to-end completion and code in the Gemini 4 family.",
        "note": "512K-token window in the Antigravity CLI (API: 1M).",
        "orchestrator_note": "Fast and capable ($3/$15); handles mid-sized orchestration and shines as an agent.",
    },
    "gemini-4-hydrogen": {
        "summary": "Fast Gemini 4 model for agentic execution, code, tests and frontend with low latency.",
        "orchestrator_note": "Fast and economical ($1.50/$7.50); handles light orchestration but shines as an agent.",
    },
    "gemini-helium": {
        "summary": "Fast, economical Gemini model, not benchmarked yet.",
        "note": "512K-token window in the Antigravity CLI (API: 1M). No benchmark measurement.",
        "orchestrator_note": "Fast and economical ($1.50/$7.50); unmeasured, prefer it as an agent.",
    },
    "gemini-3.8-flash": {
        "summary": "The smartest Flash: long-horizon software engineering and agents, cheap.",
        "note": "Price doubles on 01/01/2027 ($1.50/$7.50).",
        "price_note": "Becomes $1.50/$7.50 on 01/01/2027",
        "orchestrator_note": "Focused on low cost and speed; prefer Carbon or Argon to orchestrate.",
    },
    "gemini-3.6-flash": {
        "summary": "Previous-generation Flash: fast and cheap for general agentic tasks.",
        "orchestrator_note": "Previous Flash for quick tasks; poorly suited as an orchestrator.",
    },
    "gemini-flash": {
        "summary": "Flash family: fast and cheap.",
        "orchestrator_note": "Flash family aimed at fast execution; prefer Pro/Carbon/Argon models for orchestration.",
    },
    "gemini-3.1-pro": {
        "summary": "Advanced intelligence and complex problems, agentic coding; slower than Flash.",
        "note": "Prompts above 200k tokens cost double on input.",
        "orchestrator_note": "Previous-generation Pro; competent, but surpassed by Gemini 4 Carbon and Argon.",
    },
    "gpt-6.2-astra": {
        "summary": "OpenAI's updated flagship for complex work in code, apps and research.",
        "orchestrator_note": "OpenAI's updated flagship for complex architecture ($8/$40 per 1M tok).",
    },
    "gpt-6.3-astra": {
        "summary": "OpenAI's most capable for complex code, apps and research work; spot use.",
        "note": "Capability and benchmark are estimated (score inherited from GPT-6.2 Astra). Codex opens it with 272K, "
                "configurable up to 872K.",
        "price_note": "Above 272K tokens: $16/$60",
        "orchestrator_note": "Complex architecture ($8/$40 per 1M tok); check the Codex quota first.",
    },
    "gpt-6-astra": {
        "summary": "OpenAI's most capable generation-6 model for complex code, apps and research work; the most expensive.",
        "orchestrator_note": "Very high capability in research and architecture, but very high cost ($10/$50).",
    },
    "gpt-6.1-sol": {
        "summary": "Close to Astra on complex work, cheaper; Codex's recommended model.",
        "orchestrator_note": "Best choice in Codex to orchestrate and run complex code ($2/$10).",
    },
    "gpt-6.2-sol": {
        "summary": "OpenAI's everyday model, from coding to agents at scale; successor to 6.1 Sol.",
        "note": "In Codex the default context is 500K (API: 1.05M). SWE-bench Pro inherited from GPT-6.1 Sol until measured.",
        "price_note": "Above 272K tokens: $4/$15",
        "orchestrator_note": "Successor to 6.1 Sol in Codex to orchestrate and run complex code ($2/$10).",
    },
    "gpt-6.1-terra": {
        "summary": "Agile, cheap OpenAI model: UI, tests and mid-sized changes.",
        "note": "In Codex the default context is 500K (API: 1.05M).",
        "price_note": "Above 272K tokens: $2/$7.50",
        "orchestrator_note": "Agile and cheap ($1/$5), great as an agent for UI, tests and medium changes.",
    },
    "gpt-6-sol": {
        "summary": "Complex code and agentic flows; generation before 6.1 Sol.",
        "orchestrator_note": "Generation before 6.1 Sol; prefer GPT-6.1 Sol at the same price.",
    },
    "gpt-6-luna": {
        "summary": "The most efficient: focused, high-volume tasks (summaries, extraction, spot code).",
        "note": "Codex opens it with 272K (API: 1.05M).",
        "price_note": "Above 272K tokens: $0.20/$0.75",
        "orchestrator_note": "Economical model for short, high-volume tasks; not recommended as an orchestrator.",
    },
    "gpt-5.3-codex": {
        "summary": "OpenAI's generation 5.3, specialized in code.",
        "price_note": "OpenAI (Codex) price; in Cursor it may differ",
    },
    "gpt-5.5": {
        "summary": "Flagship of the previous generation.",
        "note": "Leaves Codex (ChatGPT login) on 10/14/2026.",
    },
    "gpt-oss-120b": {
        "summary": "OpenAI open model served by agy.",
        "note": "Leaves Antigravity on 11/18/2026.",
        "price_note": "Served without direct per-token billing in agy",
        "orchestrator_note": "Short context (131k) and lightweight model; use only for simple tasks.",
    },
    "cursor-auto": {
        "summary": "Routes each request to a model; capability and cost vary.",
        "price_note": "Charges the price of the model routed on each request",
        "orchestrator_note": "Cursor's automatic routing; for predictable orchestration prefer pinning the model.",
    },
    "cursor-composer": {
        "summary": "Cursor's own model, the cheapest in-house option.",
        "price_note": "Included in the Cursor plan's weekly quota (ref. $0.50/$2.50)",
        "orchestrator_note": "Fast native Cursor model; excellent cost as an agent on the plan.",
    },
    "cursor-grok": {
        "summary": "Co-trained by Cursor and SpaceXAI.",
        "price_note": "Included in the Cursor plan's weekly quota (ref. $2/$6)",
        "orchestrator_note": "Despite doing well on isolated tests, it wobbles in long terminal flows (39% on "
                             "Terminal-Bench); prefer it as an agent.",
    },
    "muse-wonder": {
        "summary": "Multi-file agentic specialist available in Cursor.",
        "orchestrator_note": "Multi-file agentic specialist available in Cursor ($4/$20).",
    },
    "kimi-k3": {
        "summary": "Strong at long-context reading and software engineering.",
        "orchestrator_note": "Strong at long-context reading (1M) and software engineering ($3/$15).",
    },
    "kimi-k3.1-pro": {
        "summary": "Kimi K3 successor: long context and software engineering.",
        "note": "Cursor does not list K3.1 (checked 2026-11-22). SWE-bench Pro and LiveBench inherited from Kimi K3 until measured.",
        "orchestrator_note": "Long context (1M) and software engineering at $2/$10.",
    },
    "deepseek-flash": {
        "summary": "Very high cost efficiency for fast execution.",
        "price_note": "Off-peak drops by half ($0.15/$0.60)",
        "orchestrator_note": "Very high cost efficiency for fast execution; not recommended for orchestrating.",
    },
    "glm-5": {
        "summary": "Economical open model for simple tasks.",
        "price_note": "Cursor price (Z.ai API: $1.40/$4.40)",
        "orchestrator_note": "Economical open model; suited as an agent for simple tasks.",
    },
    "glm-5.3": {
        "summary": "Economical open model for simple tasks.",
        "note": "SWE-bench Pro and LiveBench inherited from GLM 5.2 until measured.",
        "orchestrator_note": "Economical open model; suited as an agent for simple tasks.",
    },
    "generic": {
        "summary": "Model outside the catalog: no known strengths.",
        "orchestrator_note": "Model outside the catalog: check that it sustains long context and MCP calls before "
                             "using it as an orchestrator.",
    },
}

# Notas de CLI/effort por chave de CLI.
CLI_NOTES_EN: dict[str, str] = {
    "agy": "MCP is global only (agy mcp add); the app registers geppetto for the orchestrator.",
    "gemini": "Replaced by the Antigravity CLI for free and Google One accounts on 06/18/2026.",
    "generic": "CLI outside the catalog: MCP and command execution not confirmed.",
}
EFFORT_NOTES_EN: dict[str, str] = {
    "claude": "This session's effort (--effort).",
    "agy": "The Antigravity CLI sets reasoning as a suffix of the model id.",
    "gemini": "The Gemini CLI does not expose a reasoning setting on the command line.",
    "codex": "This session's reasoning: --reasoning when the CLI offers it, otherwise -c model_reasoning_effort; "
             "levels depend on the model.",
    "cursor": "The Cursor CLI sets reasoning as a suffix of the model id.",
    "generic": "This CLI does not expose a reasoning setting.",
}
CLI_USAGE_EN: dict[str, str] = {
    "claude": "statusLine: cost, tokens and context",
    "agy": "tokens and context read from agy's local databases",
    "gemini": "unavailable",
    "codex": "tokens, context and quota (5 h/weekly) read from state_5.sqlite and the rollouts in ~/.codex",
    "cursor": "context read from the conversations' store.db in ~/.cursor/chats; monthly quota from Cursor's API dashboard",
    "generic": "unavailable",
}
CLI_NAME_GENERIC_EN = "Generic CLI"
GENERIC_MODEL_NAME_EN = "Uncataloged model"
