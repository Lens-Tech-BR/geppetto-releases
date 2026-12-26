# Protocolo de Orquestração e Execução

> **Versão de referência:** v0.9.1+  
> **Status:** Ativo / Estável

---

## 1. O Ciclo de Orquestração

No Geppetto, a orquestração segue uma separação estrita de papéis:

1. **Orquestrador:** É o arquiteto do sistema e engenheiro de prompt. Ele conversa com o usuário, esclarece requisitos ambíguos, analisa o grafo de impacto no código, divide a demanda em um Grafo Acíclico Dirigido (DAG) de tarefas, consulta agentes disponíveis, despacha os prompts especializados, acompanha o progresso e sintetiza o resultado final. **O orquestrador é proibido de editar arquivos do projeto ou rodar testes/builds diretamente.**
2. **Agentes:** São IAs focadas em execução pontual de tarefas distribuídas pelo Orquestrador, rodando em sessões isoladas de terminal (ConPTY ou PTY POSIX). Cada agente recebe apenas a sua tarefa específica, as restrições operacionais e os critérios verificáveis de aceite.

```
                              ┌─────────────────────────┐
                              │     Usuário / Demanda   │
                              └────────────┬────────────┘
                                           │
                                           ▼
                              ┌─────────────────────────┐
                              │      Orquestrador       │
                              │ (Claude / Codex / agy)  │
                              └────────────┬────────────┘
                                           │
                    ┌──────────────────────┼──────────────────────┐
                    │                      │                      │
         1. list_executors()        2. spawn_agents()      3. wait_agents()
                    │                      │                      │
                    ▼                      ▼                      ▼
           [ Catálogo / Cotas ]     [ Agentes PTY ]        [ Detecção de Fim ]
           - Força / Fraqueza       - isolamento worktree  - silêncio / hooks
           - Custo / Histórico      - prompt sem estado    - "negar e relatar"
           - Sugestão inteligente   - scratch .geppetto/   - retorno ao orq.
```

---

## 2. Servidor MCP `geppetto-helper`

A ponte entre o modelo orquestrador e o motor do Geppetto é o servidor MCP stdio **`geppetto-helper`** (compilado como `geppetto-helper.exe` no Windows ou invocado via Python no macOS).

O servidor implementa **6 ferramentas canônicas**:

| Ferramenta MCP | Finalidade | Parâmetros Principais |
|---|---|---|
| **`list_executors`** | Lista todos os agentes configurados no sistema com telemetria detalhada: capacidades (`power`, `strengths`, `avoid_for`), velocidade (`speed`), custo relativo (`cost`), tamanho de contexto (`context_k`), suporte a shell, histórico de acertos (`ok`/`fix`) e cotas em tempo real. | `task_type` (opcional para filtro e ranking). |
| **`spawn_agents`** | Abre novos agentes em painéis de terminal dedicados e registra tarefas no DAG. | Lista de agentes com `executor_id`, `prompt`, `task_type`, `difficulty`, `complexity` (opcional, §2.1), `reason`, `depends_on`, `isolate` (worktree git) e `timeout`. |
| **`wait_agents`** | Bloqueia até que agentes concluam sua execução ou demandem atenção do usuário. | `agent_ids` (opcional), `mode` (`"any"` ou `"all"`), `timeout_seconds`. |
| **`list_agents`** | Retorna o status atual de todos os agentes do workspace (`running`, `idle`, `failed`, `needs_user`, etc.). | `workspace_id`. |
| **`send_to_agent`** | Envia comandos de texto, respostas adicionais ou correções a um agente em execução. | `agent_id`, `text`. |
| **`stop_agent`** | Encerra forçadamente o subprocesso do terminal de um agente. | `agent_id`. |

### 2.1 Pontuação da demanda e 3 escolhas (`geppetto_app/catalog.py`)

- `spawn_agents` aceita `complexity` por item: exatamente `files`, `layers`, `design`, `uncertainty`, `risk`, `context`, inteiros de 0 a 2. O servidor valida (um item inválido recusa o lote) e calcula a `difficulty`, que vence a informada: soma 0–3 `low`, 4–7 `medium`, 8–12 `high`; `risk` 2, `review` e `debugging` com `uncertainty` 2 valem no mínimo `medium`. Sem `complexity`, vale a `difficulty` informada.
- `list_executors` devolve `choices` = `{task_type: {"normal": [ids], "high": [ids]}}`, até 3 ids em ordem (`catalog.choices`). O orquestrador usa a 1ª; se falhar ou estiver sem cota, a 2ª e a 3ª, com `retry_of`.
- Fora: tipo em `avoid_for`, IA desativada, CLI sabidamente não instalado (última varredura; sem informação = disponível) e cota `exhausted`, salvo se não sobrar ninguém.
- `normal`: cota `critical` abaixo de ok/warning; força (confirmada > estimada > neutra) com o ajuste do histórico e −1 em `warning`; empate por preço (`cost` e, dentro dela, `blended_price`), velocidade, ter histórico e maior `power`.
- `high`: os fortes no tipo por `power`, depois `benchmark_avg` e preço; completa com os demais por `power`.
- `cost` 5 fica no fim das duas listas. Se as 3 forem da mesma IA e houver candidato de outra, o 3º passa a ser o melhor dela.
- `ranking` mantém o formato, com o mesmo desempate por preço.

### Autenticação e Limites da Ponte MCP
- Cada agente tem o próprio `GEPPETTO_TOKEN` (ver `docs/2-arquitetura.md` §6). O `helper.py` envia o token do orquestrador; `/mcp/{workspace_id}/*` só aceita o **orquestrador do mesmo workspace**. O cabeçalho `X-Geppetto-Agent` é informativo e não autoriza nada.
- `spawn_agents` valida no servidor: no máximo 32 agentes por lote, `prompt` ≤ 200 000 caracteres e `0 < timeout ≤ 1800` s. O prompt do agente nunca começa com `-` (invariante usada pelos CLIs e pelo `core/worktree.py`).
- O registro MCP global dos CLIs (`register_mcp`) nunca grava token; `agy` e `cursor` herdam o token pelo env do processo do CLI.

### O Limite Rígido de 4000 Caracteres em `INSTRUCTIONS`
O Claude Code impõe um limite estrito de 4096 caracteres na leitura de `instructions` do servidor MCP. Textos maiores que isso sofrem truncamento silencioso no argv/prompt do sistema.

Por essa razão:
- A constante `INSTRUCTIONS` em `geppetto_app/prompts.py` é mantida deliberadamente com **menos de 4000 caracteres** (atualmente em ~3200 caracteres).
- Diretrizes complementares (como os critérios de seleção de modelos da lista `HOW_TO_CHOOSE`) são fornecidas dinamicamente dentro do retorno da ferramenta `list_executors`, mantendo as instruções do servidor leves e seguras.

---

## 3. Entrega de Papel por CLI

Cada CLI interativo suportado pelo Geppetto possui mecanismos distintos para receber o papel de orquestrador:

- **Claude Code (`claude`):** Recebe o prompt de orquestrador via argumento oficial `--append-system-prompt` combinando `ORCHESTRATOR_ROLE` com `CLAUDE_ADDENDUM`.
- **Codex CLI (`codex`):** Recebe o contrato compacto via `developer_instructions`, operando diretamente através do servidor MCP sem necessidade de mensagens iniciais intrusivas.
- **Antigravity (`agy`):** Recebe na abertura `AGY_ORCHESTRATOR_BRIEFING` (`geppetto_app/prompts.py`), um briefing enxuto (~320 caracteres) via `-i` que instrui o agente a ler imediatamente `mcp/geppetto/instructions.md` no diretório de dados do CLI e a delegar toda implementação via `spawn_agents` (garantindo o papel de orquestrador mesmo em repositórios sem `GEMINI.md`, sem poluir o terminal nem colidir com `_EXECUTOR_PREVIEW` de `agy.py`).
- **Gemini CLI e Cursor:** Como não possuem flag CLI para injeção de sistema, recebem o briefing completo de orquestrador como primeira mensagem digitada no terminal logo após a inicialização (`manager._orchestrator_briefing`).

Os textos de orquestrador (`ORCHESTRATOR_ROLE` e `INSTRUCTIONS`) reforçam:
1. **Bloqueio nominal de subagentes nativos e edições via shell:** proibição de `Agent`, `Task`, `Workflow`, `invoke_subagent`, `swarm` e `run_workflow`, bem como de alterar arquivos via `sed`, `python -c` ou redirecionamentos `>`.
2. **Coesão Código + Teste e Validação Integrada:** manter código e testes unitários da mesma mudança juntos no mesmo agente (evitando micro-fragmentação e cold-start redundante) e prever validação integrada quando houver paralelismo ou branches `isolate: true`.
3. **Contrato `Spec-First`, Mapa Cirúrgico e Não-Regressão:** cravar nos prompts de agentes paralelos acoplados a assinatura exata do contrato compartilhado (campos, tipos, rotas e payloads), informar caminhos/símbolos mapeados e exigir rodar os testes existentes além dos novos.
4. **Revisão Real e Critério `send_to_agent` vs. `retry_of`:** inspecionar `denied`/`error` e os trechos alterados/`git diff` (não confiar apenas em `result`); preferir `send_to_agent` em agente `idle` para ajuste pontual/teste faltante e abrir novo `spawn_agents` com `retry_of` quando o agente já encerrou (`exited`/`failed`) ou faltou capacidade (`power`).

---

## 4. Hooks HTTP Locais

Nos CLIs que suportam hooks de ciclo de vida (com destaque para o Claude Code), o Geppetto injeta configurações dinâmicas que apontam para o servidor local FastAPI (`http://127.0.0.1:<port>/hook/{agent_id}/{event}`):

| Hook HTTP | Papel do Agente | Ação Executada pelo Geppetto |
|---|---|---|
| **`SessionStart`** | Ambos | Marca a sessão como pronta (`session_started = True`) e dispara a colagem do prompt inicial no terminal. |
| **`UserPromptSubmit`** | Orquestrador | Intercepta novos envios do usuário e reinjeta lembretes de delegação caso o orquestrador tente agir diretamente. |
| **`Stop`** | Ambos | Notifica o encerramento do turno ou encerramento do processo pelo CLI. |
| **`Notification`** | Ambos | Captura avisos internos emitidos pelo CLI (ex: fim de turno, rate limits ou erros). |
| **`PreToolUse`** | Orquestrador | **Guardião de Delegação:** Intercepta ferramentas de alteração direta de código (`Edit`, `Write`, `MultiEdit`, `NotebookEdit`) e **bloqueia a execução**, instruindo o orquestrador a delegar via `spawn_agents`. Intercepta também `AskUserQuestion` e `ExitPlanMode`. |
| **`PostToolUse`** | Orquestrador | Relembra o papel de arquiteto e orquestrador imediatamente após o retorno de perguntas feitas ao usuário. |
| **`PermissionRequest`** | Agente (`role: "executor"`) | **Autonomia de Execução:** Em vez de deixar o agente travado esperando uma resposta interativa que não virá, o hook nega a permissão automaticamente (`DENIED_NOTE`) e registra o ocorrido em `Agent.denied` para que o orquestrador possa tomar providências. |

Os hooks e a `statusLine` só aceitam o token do **próprio agente** do `{agent_id}` da rota (`own_agent_only`); o token de outro agente recebe recusa.

---

## 5. Política de "Negar e Relatar" vs. Confiança de Pasta

### 5.1 "Negar e Relatar" (`denied`)
Qualquer permissão crítica que o CLI do agente solicitar durante a execução autônoma (operações fora do workspace, comandos potencialmente destrutivos ou confirmações não autorizadas) é **negada imediatamente**:
- O Geppetto simula a tecla `Esc` ou responde com recusa via hook.
- O fato é adicionado ao histórico em `agent.denied`.
- Ao final do turno, o relatório entregue ao orquestrador lista explicitamente tudo o que foi negado, permitindo que ele replaneje ou instrua o usuário.

### 5.2 Diálogos de Confiança de Pasta (`TRUST_PHRASES`)
A única exceção à negação automática ocorre durante a inicialização do CLI, quando ferramentas como Claude Code ou Antigravity perguntam se o usuário confia no diretório aberto:
- Frases monitoradas (`TRUST_PHRASES` em `geppetto_app/manager.py`):
  `"trustthisfolder"`, `"doyoutrust"`, `"trustthecontents"`, `"trustthefiles"`.
- Quando uma dessas frases surge na tela antes de `SessionStart`, o Geppetto não nega. Em vez disso:
  1. Marca o agente com `needs_user: True` (`attention_kind: "trust"`).
  2. Aciona o temporizador de carência configurado em `general.trust_wait_seconds`.
  3. O método `wait_agents` aguarda essa carência antes de falhar, permitindo que o usuário clique no terminal e confirme a confiança na pasta.

---

## 6. Resolução de `effort` e `reasoning`

A v0.9.0+ unificou o controle de esforço de raciocínio entre todos os provedores suportados:

- **Níveis Padronizados:** `low`, `medium`, `high`, `xhigh`, `max` e `ultra`.
- **Mapeamento por CLI:**
  - Claude Code: Mapeado para o parâmetro oficial `--effort <nivel>`.
  - Codex CLI: Detecção de `--reasoning` restaurada e repassada conforme a versão do binário.
  - Gemini / Antigravity: Configurado por sufixos de modelo no catálogo (ex: `gemini-4-argon-xhigh`) ou flags específicas de raciocínio.
- **Geração de ID Automático do Perfil:**
  O backend gera os IDs de perfil automaticamente através de `settings.profile_id_for`:
  ```
  <provider>-<modelo>[-<effort>]
  ```
  Exemplo: `claude-sonnet-high`, `gemini-gemini-4-carbon-xhigh`. A interface gráfica prevê esse ID ao vivo durante a edição de perfis.

---

## 7. Composição de Prompt sem Estado e Pasta Scratch

Cada agente instanciado pelo Geppetto é concebido para ser estritamente sem estado acumulado de turnos anteriores (`manager._compose_prompt`):
- **Sem poluição de contexto:** Não herda conversas antigas de outros agentes, evitando alucinações e desperdício de tokens de contexto (recebe apenas os resultados das dependências diretas de `depends_on`).
- **Precedência do papel de executor (`role: "executor"`):** O cabeçalho de `_compose_prompt` (que sempre inicia com `"Você é um agente do Geppetto, numa sessão nova."`) explicita que o agente atua na execução de uma subtarefa específica (não orquestrador), devendo editar diretamente o código sem abrir subagentes e sem que regras globais de orquestração ou de deploy/build final presentes em `CLAUDE.md`, `GEMINI.md` ou `AGENTS.md` impeçam a edição direta ou exijam builds globais não solicitados na tarefa.
- **Prompt Autocontido e Salvaguardas de Execução:** Cada prompt recebido pelo agente combina a especificação do orquestrador com salvaguardas automáticas de runtime:
  1. O objetivo claro e conciso da tarefa, caminhos/símbolos mapeados e contratos compartilhados.
  2. Fronteiras do que **NÃO** deve ser alterado.
  3. Bloqueio nominal de ferramentas interativas/modo plano (`AskUserQuestion`, `ask_question`, `ExitPlanMode`), perguntas abertas e comandos interativos ou infinitos que travem o turno (dev servers `npm run dev`, watchers `--watch`, `tail -f`, paginadores sem `--no-pager`).
  4. Critérios de aceite verificáveis e exigência de rodar tanto as verificações novas quanto os testes já existentes do módulo tocado (**não-regressão**).
  5. Instrução de pasta temporária local:
     ```
     Use a pasta de rascunho .geppetto/tmp/<agent_id>/ para arquivos temporários (nada de /tmp nem pastas externas).
     ```
     A pasta scratch é criada automaticamente pelo backend dentro do projeto e isolada por agente.
  6. **Higiene de Worktree (`isolate: true`):** Quando em branch isolada (`agent.branch`), instrui a conferir `git status`, fazer commit apenas dos arquivos da tarefa (nunca incluindo `.geppetto/`) e informar o hash do commit.
  7. **Resumo Final Estruturado em 4 Tópicos:** Devolvido ao orquestrador e às tarefas dependentes com: `1) Alterado`, `2) Contratos/decisões`, `3) Verificações` e `4) Negados/pendências`.

### 7.1 Seções do prompt do agente e dicas condicionais

`prompts.compose_executor_prompt` monta o prompt em seções: **Papel** (abertura; começa sempre com `"Você é um agente do Geppetto"` / `"You are a Geppetto agent"`), **Contexto das dependências**, **Tarefa**, **Instruções extras do usuário** (só se preenchidas), **Regras de execução** (negar e relatar, sem perguntas, sem comandos infinitos, não-regressão, pasta de rascunho, worktree com commit) e **Entrega** (resumo em 4 tópicos). Dicas condicionais, detectadas sem subprocesso: `graphify-out/graph.json` na pasta de trabalho (usar `graphify query` antes de grep) e `shutil.which("rtk")`. O papel do orquestrador recebe versões curtas das mesmas dicas.

### 7.2 Idioma dos prompts e instruções extras

- `general.language` (`""` | `"pt-BR"` | `"en"`; normalizado por prefixo `en`/`pt`) define o idioma efetivo (`prompts.effective_language`: `"en"` ou `"pt-BR"`). `prompts.py` mantém todos os textos de IA nos dois idiomas (`prompt_texts(lang)` / `get(nome, lang)`); as constantes antigas (`INSTRUCTIONS`, `ORCHESTRATOR_ROLE`, ...) são aliases pt-BR. `INSTRUCTIONS` tem no máximo 4000 caracteres em **cada** idioma.
- O helper MCP (outro processo) recebe o idioma pela variável de ambiente `GEPPETTO_LANG` (definida em `mcp_config` e em `_base_env`) e serve `INSTRUCTIONS` no idioma. Hooks (`hook_reply`), `DENIED_NOTE`, `how_to_choose`, briefings e `launch.py` usam o idioma efetivo.
- No idioma `en`, todo o payload textual de `list_executors` (`task_types`, `difficulties`, `legend`, `how_to_choose`, descrições/notas/`price_note` do catálogo, notas de cota), as sugestões da UI (`/api/executors/suggestions`, `/api/catalog/resolve`), os erros de `spawn_agents`/`wait_agents`/`send_to_agent` e as descrições das ferramentas MCP (`helper.tools_for(lang)`) saem em inglês; as **chaves** (`complex_impl`, `low`, ids de modelo, nomes de ferramenta) nunca mudam. Rótulos por idioma: `catalog.task_type_labels(lang)`, `difficulty_labels(lang)`, `legend(lang)`, `describe(..., lang)`, `executor_view(..., lang)`; os textos en ficam em `geppetto_app/catalog_i18n.py` e pt-BR permanece nas constantes originais.
- A detecção da sessão de agente em `agy.py`, `codex.py` e `cursor.py` (`_EXECUTOR_PREVIEW`) aceita o início compactado novo (`vocêéumagentedogeppetto` / `youareageppettoagent`) e o legado (`vocêéumexecutordogeppetto` / `youareageppettoexecutor`), para manter compatibilidade com sessões gravadas antes da troca de termo.
- `general.orchestrator_extra_instructions` e `general.executor_extra_instructions` (strip, máx. `EXTRA_INSTRUCTIONS_MAX = 4000`) complementam, nunca substituem, o núcleo travado. Orquestrador: anexadas ao fim do papel (Claude: prompt de sistema; Cursor/Gemini: 1ª mensagem; agy: briefing; Codex: `developer_instructions` = `INSTRUCTIONS` + extras, sem alterar a constante) sob o cabeçalho "Instruções adicionais do usuário (complementam, nunca substituem as regras acima):". Agente: depois da tarefa e antes das regras de execução. Campo vazio não gera cabeçalho.
- `GET /api/prompts/preview?language=<pt-BR|en>` (protegido; `language` opcional, padrão = idioma das configurações) devolve `{"language", "orchestrator", "executor", "extra_max"}`: o núcleo travado, sem extras nem dicas, com a tarefa como `{tarefa}` (en: `{task}`) e a pasta de rascunho como placeholder.

### 7.2.1 Export dos agentes para o Orca (`geppetto_app/agents_export.py`, v0.9.11)

- `POST /api/agents/export` (só token da UI, sem `licensed`: funciona com a licença bloqueada) chama `Manager.export_agents`, que monta com `build_export(settings, history.stats(), idioma)` os mesmos dados do `list_executors` **sem cota**: `catalog.executor_view` de cada perfil, orquestradores (`catalog.describe`), `catalog.ranking` e `catalog.choices` só com IAs ativas (`fit_score`, `fit`, histórico por tipo) e configurações gerais. De `Provider.env` vão só os nomes (`env_keys`), nunca os valores.
- Cada agente ganha `orca` = `{agent, model, effort, flags}` para `orca orchestration worker-start`: `orca_agent` mapeia o comando do CLI (`claude` → `claude`, `agy` → `antigravity`, `codex` → `codex`, `cursor-agent` → `cursor`; desconhecido = o próprio comando); modelo `default` não leva `--model` e `--effort` só vai com `--model`.
- `write_export` grava em `Manager.agents_export_dir` (padrão `~/Documents/geppetto-export-orca`, sobrescreve): `AGENTES.md` + `agentes.json` + `skill/geppetto-agentes/SKILL.md` (en: `AGENTS-EXPORT.md`, `agents.json`, `geppetto-agents`), com `format: "geppetto-agents-export/1"`. O Markdown (pt-BR/en) traz como usar, tabelas de orquestrador e agentes, a ordem e as 3 escolhas normal/alta por tipo de tarefa, as regras de escolha adaptadas ao Orca, destaques do histórico e as configurações gerais; as observações do catálogo sobre o MCP do Geppetto ficam de fora. A resposta inclui `install_command` (sugestão por plataforma; o app nunca grava em `~/.claude`).
- `POST /api/agents/export/reveal` abre só a pasta do export (`reveal` via `proc.popen_hidden`: `open` / `explorer` / `xdg-open`), nunca um caminho vindo da UI. Testes: `tests/test_agents_export.py`.

### 7.3 Modos de fechamento dos agentes (`general.executor_close_mode`)

Substitui `close_completed_clis` (migração: `true` vira `"auto"`; o campo antigo não é mais salvo).
- `auto`: fecha o agente (`_close_completed`) quando está `idle` **e** o resultado do turno já foi entregue ao orquestrador por `wait_agents` (`Agent.result_delivered`, zerada a cada novo turno). Fecha nas duas ordens (entregue depois de idle, ou idle depois de entregue).
- `review` (padrão): nunca fecha sozinho.
- `timer`: fecha quando está `idle` há `executor_close_after_seconds` (10..3600, padrão 120) contados de `finished_at`; checado em todo tick do `_idle_watch`, para todos os adapters; voltar a trabalhar cancela.
- `close_completed_executors()` (chamado ao salvar configurações) respeita o modo. `send_to_agent` e a reabertura de agentes fechados não mudam. `idle_seconds` (fim de turno por silêncio) é independente.

---

## 8. Detecção de Fim de Turno por Silêncio (`screen_input.py` / `screen_text.py`)

Para CLIs que não fornecem hooks de evento ao finalizar uma resposta (como Antigravity CLI, Gemini CLI, Cursor e Codex), o Geppetto utiliza análise visual de terminal:

1. **Estabilização de Tela:** O backend monitora o fluxo de bytes emitido pelo pseudo-terminal e aguarda um período de estabilização sem novos dados (silêncio).
2. **Diferenciação Semântica (`screen_input.py`):**
   Ao silenciar, o sistema analisa as últimas linhas renderizadas (`TAIL_LINES = 12`):
   - **Caixa de Entrada Ociosa:** Prompts normais de espera (ex: `>` vazio, `Type your message...`, `Ask Codex to do anything`) indicam que o modelo terminou sua resposta. O turno é encerrado com sucesso.
   - **Menu Interativo ou Pergunta Aberta:** Menus com opções numeradas, cursores `❯`, botões de rádio ou frases como `[y/n]`, `Select an option`, `Choose one` disparam imediatamente `needs_user: True`. O usuário é notificado para responder no terminal.
3. **Extração de Resposta (`screen_text.py`):**
   Remove sequências ANSI, descarta o eco do prompt inicial e blocos de pensamento/ferramentas (`● Read(...)`, `▸ Thought...`), isolando apenas o texto final gerado pelo agente para devolver ao orquestrador no `wait_agents`.

---

## 9. Cota Inteligente (`quota.py`) e Sugestões de Agentes (`efficiency.py`)

### 9.1 Monitoramento de Cotas e Pressão de Consumo
O módulo `geppetto_app/quota.py` realiza o rastreamento contínuo das assinaturas:
- **Janelas Claude:** Monitora a utilização das janelas de 5 horas e 7 dias. A janela mais apertada dita o estado de pressão: `ok`, `warning`, `critical` ou `exhausted`.
- **Ritmo de Consumo (`pace`):** Calcula se o gasto atual por hora ultrapassa a média sustentável até o reset (`pace > 1.0`). Se a janela já expirou, a restrição é limpa automaticamente.
- **Grupos Antigravity:** Na v0.9.0+, o consumo do Antigravity é segregado corretamente por grupos de modelos (o consumo intensivo de Gemini 4 Argon não contamina os limites dos modelos menores).

### 9.2 Motor de Sugestões de Agentes (`efficiency.py`)
Introduzido nas versões v0.9.0 e v0.9.1, o motor sugere os melhores pacotes de agentes com base nas IAs ativas do usuário:
- **Restrição a IAs Ativadas (`enabled`):** O backend só inclui modelos de provedores habilitados em Configurações (excluindo provedores não logados ou desativados).
- **Três Pacotes Especializados:**
  - **Econômico:** Maximiza a eficiência de custo sem comprometer a capacidade mínima (`power >= 2.5`), priorizando níveis de esforço baixos e médios.
  - **Equilibrado:** Ponto ótimo entre capacidade (`power >= 3.0`) e eficiência global.
  - **Completo:** Seleciona os modelos mais potentes do catálogo para tarefas pesadas, mantendo modelos ágeis para tarefas leves e testes.
- **Ancoragem a Preços Reais:** Ajusta os custos teóricos com base nas medições registradas no `usage-ledger.json` e nos preços de tabela dos modelos oficiais.
- **Catálogo de modelos (nov/2026, `catalog.py`):**
  - **Anthropic:** família 5.5 (Opus 5.5, Sonnet 5.5, Haiku 5.5) e Fable 5.2.
  - **Google (Antigravity):** Gemini 4 Carbon / Argon / Hydrogen e Flash 3.8.
  - **OpenAI (Codex):** GPT-6.2 Astra, 6.1 Sol, 6.1 Terra e 6 Luna.
  - **Cursor:** Composer 2.5, Grok 4.7, Muse Wonder 1.0, Kimi K3, DeepSeek V4.1 Flash e GLM 5.2, com sufixos compostos `-fast`, `-thinking` e `-extra-high` (ex.: `claude-opus-5-5-high-fast`).
  - `make_candidate` usa `catalog._lookup_base`, que devolve a entrada base sem deslocamento de nível e o nível real (inclusive em `-high-fast` e `-extra-high`), de modo que o bônus de nível entra uma única vez em `base_power`.
- **Média ponderada multi-benchmark sem viés (`benchmark_avg`, 0–100):** composição de Terminal-Bench 4.1 (40%), SWE-bench Pro (35%) e LiveBench 2.0 (25%), ajustada levemente pelo nível do candidato. Fichas revisadas usam o SWE-bench Pro V2 (`benchmarks_series: "v2"`); as demais seguem na série `v1`, não comparável. Exibida como nota de "Demandas" nos cartões.
- **Preços por 1M de tokens:** cada modelo traz `price` (entrada/saída em USD por 1M tokens) e `blended_price` agêntico (80% leitura / 20% saída, `BLEND_OF_OUTPUT`). Perfis com `cost_tier` manual continuam ancorados à faixa escolhida pelo usuário.
- **Aderência por demanda (`fit_score`):** força confirmada (catálogo ou ajuste do usuário, ex.: `"tests"`) vale `+3`; força estimada (marcada com `*`, ex.: `"tests*"`) vale `+2`.
- **Sugestões de orquestrador (`suggest_orchestrators`):** recomenda, entre as IAs ativas com `can_orchestrate`, uma opção de **Custo-benefício** e uma de **Máxima capacidade** para orquestrar, devolvidas no campo `orchestrators` do endpoint de sugestões. Cada modelo recebe `orchestrator_fit` (`ideal`, `ok` ou `avoid`).

## 10. Latência de Entrega da Tarefa (spawn → agente executando)

Cada agente loga fases em `geppetto.app` (INFO): `agent ag_x: phase=<fase> +<delta>s (total <t>s)` — sem prompt, token ou env. Fases: `spawn_received` → `worktree_ready` (só `isolate`) → `launch_built` → `pty_opened` → `first_output` → `session_start` (hook Claude) → `cli_ready` → `pasted` → `enter_sent`.

- **Lote concorrente:** `POST /mcp/{ws}/spawn` cria todos os agentes do lote (`Manager.spawn(..., pump=False)`) e chama `_pump()` uma vez; `_pump` lança os agentes `queued` (até `max_parallel`) com `asyncio.gather`. Antes, cada item aguardava o lançamento (worktree + PTY) do anterior: N agentes `isolate` = N × (`git worktree prune` + `add`). `_launching` impede lançar o mesmo agente duas vezes em `_pump` reentrante.
- **Prontidão para colar (`_paste_when_ready`, só CLIs cujo prompt não vai no argv — Claude com tarefa curta/longa recebe a tarefa no argv/`task.md` e nunca cola):** polling de 0,1 s (era 0,25 s). Claude: `SessionStart` + sem `attention` + (silêncio de 1,5 s **ou** caixa de input ociosa vista de forma contínua por 0,3 s). O redesenho contínuo (statusLine/spinner) não mantém mais a tarefa esperando; nunca cola sem `SessionStart`, nem com `attention` (trust continua `needs_user`). cursor/codex/agy: inalterados (texto de tela + 1,5 s de silêncio).
- **Tempos (estimados por análise e testes com relógio real, sem CLI/IA real):** colagem Claude após SessionStart com redesenho contínuo: antes nunca/até 120 s, agora ≈0,3–0,4 s; com tela quieta: de ≈1,5–1,75 s para ≈0,3–0,4 s se o composer aparece; poll −0,15 s médios; lote de 4 worktrees de 0,3 s: de ≈1,2 s para ≈0,3 s. `claude --version` ≈0,01 s: a partida do binário não é o gargalo.
- **Não alterado (registrado):** worktree em pasta nova pode disparar o diálogo de confiança (espera `general.trust_wait_seconds`), mitigado ao mover os worktrees para dentro do repo confiável (`core/worktree.py`, outro agente). Agentes Claude herdam MCPs globais do usuário; `--strict-mcp-config` os removeria também de quem depende deles, então não foi aplicado por padrão (candidato a opção por perfil).
- **`MCP_TIMEOUT` nos agentes Claude:** o Claude Code espera os MCPs globais do usuário conectarem (até `MCP_TIMEOUT`, padrão 30 s) antes do primeiro prompt; um MCP global quebrado atrasava toda tarefa em 30 s. `Manager._inject_mcp_timeout` injeta `MCP_TIMEOUT=<ms>` no env da sessão **só** para `role == "executor"` + adapter `claude`, valor `general.executor_mcp_timeout_ms` (padrão 8000; `0` não injeta; editável na aba Geral). O env do usuário vence: não injeta se `MCP_TIMEOUT` já existe em `provider.env`, no env do `LaunchSpec` ou em `os.environ`. Não usa `--strict-mcp-config` nem edita config global. O log registra `agent ag_x: mcp_timeout_injected=True|False` logo após a fase `pty_opened`.
- **Resumo no lugar do slug:** a UI mostra `activity` (título OSC do terminal) do agente / `Workspace.summary` no lugar do slug (lateral, cabeçalho da sessão, cabeçalho do painel e abas); o slug fica só em tooltip/aria-label. `Workspace.summary` é a única parte persistida (`_save_state` só roda quando o resumo muda; o `activity` de cada agente só é gravado junto na próxima persistência, sem escrita extra por troca de título de agente).
