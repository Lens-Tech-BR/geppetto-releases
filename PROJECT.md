# Geppetto — Documentação do Projeto (v0.9.x)

O **Geppetto** é um orquestrador de agentes de IA com **aplicativo desktop nativo** (`Geppetto.app` no macOS e `Geppetto.exe` no Windows) e **motor CLI legado** (`cli.py`, `daemon.py`, `core/`).

Um modelo orquestrador decompõe demandas complexas em subtarefas (DAG de dependências) e as distribui entre executores (Claude Code, Gemini/Antigravity `agy`, Codex e Cursor) rodando diretamente via CLIs locais autenticados em terminais reais isolados (PTY POSIX no macOS/Linux e ConPTY no Windows), exibidos em tempo real via xterm.js com suporte a Palco 2D, Remote Control (`RC`), cota inteligente e licenciamento Ed25519.

---

## Mapa da Documentação

| Documento | Conteúdo |
|---|---|
| [docs/1-visao-geral.md](docs/1-visao-geral.md) | Visão geral do produto desktop e CLI, decisão de custo por CLIs locais, stack real e mapa da documentação |
| [docs/2-arquitetura.md](docs/2-arquitetura.md) | Arquitetura do sistema: `geppetto_app/` (FastAPI/WS, `Manager`, PTY/ConPTY, `proc.py`), `pywebview`, persistência, segurança e motor legado (`core/`, `cli.py`, `daemon.py`) |
| [docs/3-orquestracao-e-execucao.md](docs/3-orquestracao-e-execucao.md) | Protocolo de orquestração e execução: MCP `helper.py`, hooks HTTP, "negar e relatar", `effort`, cota inteligente e sugestões de executores |
| [docs/4-interface-e-escritorio.md](docs/4-interface-e-escritorio.md) | `ui/`: React + TypeScript + Vite, streaming xterm.js, zoom (`50-200%`), tokens CSS, temas e Escritório 2D Habblaud multi-workspace |
| [docs/5-licenciamento-e-updates.md](docs/5-licenciamento-e-updates.md) | Licenciamento comercial Ed25519 (`GEP1`), `LicenseGate`, `/v1/updates/latest` (`GEPR1`), assinatura digital (`ASSINATURA.md`, `FALSO-POSITIVO.md`) e empacotamento |
| [docs/6-progresso.md](docs/6-progresso.md) | Histórico cronológico de entregas e padrão de registro |
| `docs/RELEASE.md` (interno) | Checklist obrigatório de release ("subir na main" = publicar release completo) |
| [docs/SKILLS-AGENTS.md](docs/SKILLS-AGENTS.md) | Índice de skills, regras por área (`.claude/rules/`) e agentes de apoio (`.claude/agents/`) |

---

## Visão Rápida da Estrutura

```text
geppetto-cli/
├── .agents/AGENTS.md       # Fonte única compartilhada de regras para agentes (CLAUDE/GEMINI/codex)
├── geppetto_app/           # Backend desktop (FastAPI/WS, Manager, PTY/ConPTY, MCP, hooks, cota, licença)
├── ui/                     # Frontend React + TypeScript + Vite + xterm.js + Escritório 2D
├── core/                   # Motor CLI legado (planner, scheduler, state, worktree, governor, sessions/)
├── cli.py / daemon.py      # Entrypoint Typer e daemon HTTP/WS do motor legado
├── packaging/              # Build PyInstaller, bootloader, assinatura, Inno Setup e DMG
├── tests/ · ui/tests/      # Suíte Python (pytest) e testes Node puros da UI/escritório
├── docs/                   # Documentação viva (1..6), guias operacionais e notas em releases/
└── graphify-out/           # Grafo de arquitetura versionado (atualizar com `graphify update .`)
```

---

## Escolha de agente por tarefa

`geppetto_app/catalog.py` (funções puras), detalhes em `docs/3-orquestracao-e-execucao.md` §2.1.

- `dificuldade = files + layers + design + uncertainty + risk + context` (0–2 cada): 0–3 low, 4–7 medium, 8–12 high; `risk` 2, `review` e `debugging` com `uncertainty` 2 ⇒ mínimo medium.
- `choices[tipo].normal`: (custo 5 por último, cota, −(força + histórico), custo, preço combinado, velocidade, ter histórico, −power). `.high`: (custo 5 por último, cota, forte no tipo, −power, −benchmark, preço).

## Sugestões de executores (custo-benefício)

`geppetto_app/efficiency.py` (funções puras) + `GET /api/executors/suggestions` (salvo) e `POST` (rascunho `{providers?, executors?}` de Configurações, sem gravar); só entram IAs ativadas (`enabled`), nunca presets instalados mas não configurados; a UI mostra o bloco "Sugestões" na aba de executores.

- Nível de raciocínio: custo ×{low 0.75, medium 1.0, high 1.35, xhigh 1.75, max 2.15}; capacidade +{-0.25, 0, +0.25, +0.4, +0.5}. O poder base vem do modelo SEM o sufixo de nível (o bônus entra uma só vez).
- `qualidade = (power + bônus_nível) × fator_hist`; `fator_hist` = média ponderada por `n` de `ok×(1−0.5·fix)` nos tipos com `weighs` (1.0 sem amostra).
- `custo` ancorado ao preço oficial de saída (`price[1]`, ou `TIER_USD` por faixa quando não há preço ou há override de `cost_tier`) × multiplicador de nível; com `usd` médio medido em ≥2 candidatos, o custo medido é ajustado proporcionalmente ao nível do candidato e limitado a `[0.75, 1.35]×` a tabela.
- Barra de `custo` 1–5 absoluta/logarítmica (`cost_bar`: US$ 0,50 → 1,0 e US$ 70 → 5,0) calculada nos 3 grupos do pacote; `eficiência = qualidade / custo`; `efficiency_index` (0–100) calculado sobre `qualidade / barra_de_custo` em relação ao maior candidato.
- Grupos: pesado (complex_impl, debugging, refactor, large_codebase, review), leve (small_change, docs, research), frontend/testes. Um vencedor por grupo, sem quem tem o tipo em `avoid_for`.
- Qualidade por grupo: `quality_g = qualidade × (1 + 0.15·k) × (1 + 0.1·h)`; `k` = tipos do grupo nas `strengths` (confirmado = 1, estimado `*` = 0.5); `h` = média, nos tipos do grupo, de `catalog.history_adjust` (cada ponto = ±0.1). `eficiência_g = quality_g / custo`. `_pick` usa só as métricas do grupo.
- Econômico: maior `eficiência_g` com power ≥ 2.5, preferindo cost_tier ≤ 2 e low/medium. Equilibrado: máx. `quality_g × eficiência_g^0.5` (power ≥ 3). Completo: maior `quality_g`, menor custo desempata; no grupo leve, maior `quality_g` entre quem custa ≤ 60% do vencedor pesado (sem ninguém assim, repete o vencedor pesado).
- Diversidade: depois do dedupe, pacote com 1 perfil troca UM grupo por um 2º candidato com `quality_g` ≥ 90% do vencedor e custo menor (a maior economia relativa). Com 1 modelo só, nada muda.
- Cada perfil traz `groups` e `reason` (curta, pt-BR), exibida no cartão da UI. O `id` do perfil sugerido sai da mesma função do backend (`settings.profile_id_for`: `<provider>-<modelo>[-<effort>]`); o `label` do cartão é só exibição — **Aplicar** adiciona o perfil sem id e sem "Nome do agente" (o backend gera o id ao salvar; o nome é do usuário).
- O setup atual (executores configurados) recebe as mesmas métricas e o pacote mais parecido (distância em custo/qualidade menos sobreposição de perfis). Pacotes idênticos vêm com `same_as`.

---

## Verificação rápida e Grafo de Arquitetura

- **Testes Python:** `rtk test .venv/bin/python -m pytest tests/`
- **Lint Python:** `.venv/bin/python -m ruff check geppetto_app tests`
- **Testes UI (escritório):** `node --test ui/tests/office.test.mjs`
- **Grafo de Arquitetura (`graphify-out/`):** versionado no repositório (fora do `.gitignore`). Consulte com `graphify query` antes de investigar módulos e atualize com `graphify update .` após mudanças estruturais relevantes.
