# Prompts de execução — Migração streaming / worktrees / daemon

Referência: [`docs/MIGRATION.md`](MIGRATION.md).

## Princípio da divisão

Três critérios definem quem faz o quê:

1. **Pools de cota independentes.** Claude e Gemini consomem assinaturas diferentes. Rodar 6
   sessões Claude em paralelo estoura a janela de uso; rodar 3 Claude + 3 Gemini usa dois pools
   separados. Este é o ganho principal de misturar os provedores — maior que o de velocidade.
2. **Claude fica com concorrência e I/O de subprocesso.** É onde estão os bugs sutis: deadlock
   de buffer, race de replay, semáforo. Erro aqui é caro e difícil de detectar.
3. **Gemini fica com o que é derivável da especificação.** Testes escritos a partir do contrato,
   fixtures e módulos isolados. Testes escritos por um modelo diferente do que implementou pegam
   mais — o implementador tende a testar o que escreveu, não o que foi pedido.

Paralelismo exige **arquivos disjuntos**. Cada sessão declara o que pode e o que não pode tocar.

```
ONDA 0  (2 sessões, ~30min)
   C0  Claude   scheduler.py · events.py · tasklog.py (stubs) · config.yaml · requirements.txt
   G0  Gemini   state.py  (WAL + migração idempotente)
   │
   ├── ONDA 1  (6 sessões em paralelo — 3 Claude + 3 Gemini)
   │     C1  Claude   Fase 1 Streaming      core/sessions/*
   │     C2  Claude   Fase 2 Worktrees      core/worktree.py · core/planner.py
   │     C3  Claude   Fase 3 Daemon         daemon.py · core/bus.py
   │     G1  Gemini   Testes streaming      tests/test_streaming.py · tests/fixtures/
   │     G2  Gemini   Testes worktree       tests/test_worktree.py + pesquisa cwd do agy
   │     G3  Gemini   tasklog + testes      core/tasklog.py · tests/test_tasklog.py
   │                                         tests/test_daemon.py · tests/test_bus.py
   │
   └── ONDA 2  (solo, Opus 5)   Integração
```

**Onda 1 comprime para o caminho mais longo** (Fase 2, 1–2 dias) em vez de somar as fases.
Estimativa revisada: **2 a 3 dias** de wall-clock, contra 3–4 da divisão anterior.

### Mapa de propriedade de arquivos

| Arquivo | Dono | Onda |
|---|---|---|
| `core/scheduler.py` | C0 | 0 |
| `core/events.py` | C0 (congelado após) | 0 |
| `core/tasklog.py` | C0 assina · **G3 implementa** | 0 → 1 |
| `config.yaml` · `requirements.txt` | C0 (fecha tudo de uma vez) | 0 |
| `core/state.py` | G0 | 0 |
| `core/sessions/*` | C1 | 1 |
| `core/worktree.py` · `core/planner.py` | C2 | 1 |
| `daemon.py` · `core/bus.py` | C3 | 1 |
| `tests/*` | G1, G2, G3 (arquivos distintos) | 1 |
| `cli.py` | Onda 2 | 2 |

Nenhum arquivo tem dois donos na mesma onda.

---

## Como lançar

O `claude` cria worktree nativamente com `-w`:

```bash
claude -w c1-streaming
```

O `agy` não tem `-w` — crie o worktree à mão antes:

```bash
git worktree add -b geppetto/g1-testes ../geppetto-g1 main
```

Depois, dentro do worktree criado:

```bash
agy --model gemini-3.1-pro-high
```

---

# ONDA 0

## C0 — Claude (Sonnet 5): scheduler, contratos e config

```
Leia docs/MIGRATION.md, docs/PROJECT.md e CLAUDE.md antes de começar. Siga a seção RTK do
CLAUDE.md em todos os comandos.

Implemente a parte da FASE 0 (Saneamento) do docs/MIGRATION.md que cabe a você, mais o
congelamento dos contratos que as 6 sessões paralelas da próxima onda vão consumir.

ARQUIVOS QUE VOCÊ PODE TOCAR:
  core/scheduler.py, core/events.py (novo), core/tasklog.py (novo), config.yaml,
  requirements.txt

NÃO TOQUE em core/state.py — outra sessão está nele agora. Também não toque em
core/sessions/*, core/planner.py, cli.py, tests/.

ESCOPO:
1. core/scheduler.py — trocar o despacho em ondas (asyncio.gather por lote) por despacho
   contínuo orientado a conclusão, usando asyncio.wait(..., return_when=FIRST_COMPLETED),
   conforme o snippet da seção 0.1. Propagar exceção real com d.result(), não engolir.
2. core/scheduler.py:105 — remover o objeto fabricado com type("ErrorResult", (), {...}) e
   retornar SessionResult(status="failed", error=...).
3. core/events.py (NOVO) — APENAS o contrato, sem nenhum parser: o dataclass frozen
   SessionEvent exatamente como na seção 1.1, mais append_event(db_path, run_id, ...) que grava
   na tabela events atribuindo seq monotônico por run de forma atômica.
4. core/tasklog.py (NOVO) — APENAS as assinaturas, com corpo raise NotImplementedError:
     async def append(run_dir: Path, task_id: str, event: SessionEvent) -> None
     async def tail(run_dir: Path, task_id: str, lines: int = 2000) -> list[dict]
     async def read_from(run_dir: Path, task_id: str, seq: int) -> list[dict]
   Outra sessão (Gemini) vai implementar o corpo na próxima onda.
5. ESTES DOIS ARQUIVOS SÃO CONTRATO CONGELADO. Cinco sessões vão importá-los em paralelo.
   Não adicione nada além do necessário e não mude as assinaturas depois de terminar.
6. config.yaml — adicionar de uma vez TODAS as chaves que as fases 1, 2 e 3 vão usar, mesmo
   que ninguém ainda as leia: execution.idle_timeout_seconds (180),
   execution.hard_timeout_seconds (3600), execution.permission_mode ("acceptEdits"),
   worktree.enabled (false), worktree.root ("../.geppetto-worktrees"), worktree.base_ref
   ("main"), daemon.host ("127.0.0.1"), daemon.port (8787), daemon.token_path
   ("~/.geppetto/daemon.token"). Manter task_timeout_seconds por compatibilidade.
   Trocar models.gemini.model de "default" para "gemini-3.1-pro-high".
7. requirements.txt — adicionar de uma vez TODAS as dependências futuras: fastapi,
   uvicorn[standard], websockets, httpx, pytest, pytest-asyncio.

Os itens 6 e 7 são o que torna a próxima onda livre de conflito: se cada sessão editasse
config.yaml e requirements.txt, as 6 colidiriam. Feche tudo agora.

CRITÉRIO DE ACEITE:
- rtk test pytest tests/ continua passando.
- Um DAG com 4 tarefas independentes e max_parallel_tasks=2 mantém sempre 2 slots ocupados,
  nunca caindo para 0 antes do fim. Escreva esse teste em tests/test_scheduler_dispatch.py
  com sessions fake (é o único arquivo de tests/ que você pode criar).
```

## G0 — Gemini 3.1 Pro: persistência

```
Leia docs/MIGRATION.md, docs/PROJECT.md e GEMINI.md antes de começar.

ATENÇÃO: o agy NÃO tem hook de reescrita automática. Todo comando precisa do prefixo rtk
digitado explicitamente, conforme a seção RTK do GEMINI.md. Rodar cat, grep ou pytest direto
desperdiça tokens.

Implemente a parte de persistência da FASE 0 (Saneamento) do docs/MIGRATION.md.

ARQUIVOS QUE VOCÊ PODE TOCAR:
  core/state.py apenas.

NÃO TOQUE em nenhum outro arquivo. Outra sessão está em core/scheduler.py, core/events.py,
config.yaml e requirements.txt neste exato momento.

ESCOPO:
1. Ativar PRAGMA journal_mode=WAL, busy_timeout=5000 e synchronous=NORMAL em _get_connection.
   Sem WAL, o daemon lendo enquanto o scheduler escreve vai gerar "database is locked".
2. Aplicar a migração de schema completa da seção 0.4: todas as colunas novas em tasks (kind,
   track, cwd, session_id, model, tokens_in, tokens_out, cache_read, cache_write, cost_usd,
   started_at, finished_at), mais as tabelas runs e events.
3. A migração precisa ser IDEMPOTENTE: consultar PRAGMA table_info antes de cada ALTER TABLE
   e pular a coluna se já existir. Rodar duas vezes seguidas não pode dar erro, e bancos em
   runs/ já existentes não podem quebrar. Este é o requisito central da tarefa.
4. Acomodar os status terminais novos, 'cancelled' e 'conflict', em get_ready_tasks e
   mark_blocked_tasks: ambos devem ser tratados como terminais, e 'conflict' NÃO deve
   propagar bloqueio para dependentes (diferente de 'failed').
5. Adicionar as funções de escrita da telemetria: uma que grava usage/custo/session_id numa
   task, e uma que cria/atualiza a linha em runs.

NÃO crie a tabela events com lógica de seq — isso é de core/events.py, outra sessão. Você só
cria a TABELA; quem escreve nela é o append_event de lá.

CRITÉRIO DE ACEITE:
- rtk test pytest tests/ passa.
- Rodar init_db duas vezes seguidas sobre o mesmo arquivo não levanta exceção.
- Um state.sqlite criado com o schema ANTIGO é migrado sem perda de dados. Prove isso
  manualmente criando um banco no schema antigo e rodando a migração.
```

---

# ONDA 1 — 3 Claude + 3 Gemini em paralelo

## C1 — Claude (Sonnet 5): Fase 1 Streaming

```
Leia docs/MIGRATION.md, docs/PROJECT.md e CLAUDE.md antes de começar. Siga a seção RTK do
CLAUDE.md em todos os comandos.

Implemente a FASE 1 (Streaming) do docs/MIGRATION.md.

ARQUIVOS QUE VOCÊ PODE TOCAR:
  core/sessions/base.py, core/sessions/sonnet.py, core/sessions/gemini.py

NÃO TOQUE em core/events.py nem core/tasklog.py (contratos congelados — apenas importe),
core/scheduler.py, core/state.py, core/planner.py, cli.py, config.yaml, requirements.txt,
tests/. Cinco outras sessões estão trabalhando em paralelo agora.

Uma sessão Gemini está escrevendo tests/test_streaming.py a partir da MESMA especificação, em
paralelo, sem ver seu código. Os testes dela são o árbitro: implemente o contrato descrito nas
seções 1.1 a 1.5, não uma variação sua dele.

CONTEXTO JÁ VERIFICADO — não re-descubra: os tipos de evento do stream-json, a obrigatoriedade
do --verbose e o shape do payload de usage/custo estão medidos na seção "Fatos verificados no
ambiente" do MIGRATION.md.

ESCOPO:
1. BaseSession.execute_stream() como async generator emitindo SessionEvent, e execute()
   reescrito como drain de execute_stream() exatamente como na seção 1.2. Compatibilidade
   obrigatória: tests/test_smoke.py e cli.py NÃO podem quebrar.
2. Colocar em base.py o leitor NDJSON compartilhado, para sonnet.py e gemini.py consumirem o
   mesmo código de I/O. Só a NORMALIZAÇÃO difere entre os dois provedores.
3. sonnet.py — comando com --output-format stream-json --verbose, normalizando: system/init ->
   "init", assistant -> "text" (extraindo blocos de texto de message.content), tool_use e
   tool_result a partir dos blocos da mensagem, rate_limit_event -> "rate_limit", result ->
   "result" + "usage".
4. gemini.py — mesmo tratamento com agy --output-format stream-json, normalizando para o MESMO
   contrato. A UI nunca pode distinguir os dois provedores: é isso que o teste da sessão Gemini
   vai verificar.
5. As três proteções da seção 1.3, todas obrigatórias:
   a) subprocesso com limit=16*1024*1024 (o StreamReader padrão estoura em 64KiB e levanta
      LimitOverrunError num tool_result grande);
   b) consumir stdout e stderr com tasks CONCORRENTES — ler sequencialmente causa deadlock
      quando o buffer de stderr enche; stderr vira evento type="log";
   c) env com PYTHONIOENCODING=utf-8 e decode com errors="replace" (Windows).
6. Timeout por ociosidade (seção 1.4): idle_timeout_seconds mede intervalo SEM NENHUM evento;
   hard_timeout_seconds é teto absoluto. Ambos já existem em config.yaml. Uma tarefa de 40
   minutos emitindo eventos continuamente NÃO pode ser morta.
7. Telemetria no evento "result": input_tokens, output_tokens, cache_creation_input_tokens,
   cache_read_input_tokens, total_cost_usd, session_id.
8. --include-partial-messages OPCIONAL, via parâmetro stream_deltas=False no execute_stream().
   Default desligado.

CRITÉRIO DE ACEITE:
- rtk test pytest tests/ continua passando.
- Um script manual mostra texto chegando incrementalmente das duas CLIs, não de uma vez só.
- O evento "result" traz tokens e custo conferidos contra a saída crua.
```

## C2 — Claude (Sonnet 5): Fase 2 Worktrees

```
Leia docs/MIGRATION.md, docs/PROJECT.md e CLAUDE.md antes de começar. Siga a seção RTK do
CLAUDE.md em todos os comandos.

Implemente a FASE 2 (Worktrees) do docs/MIGRATION.md.

ARQUIVOS QUE VOCÊ PODE TOCAR:
  core/worktree.py (novo), core/planner.py

NÃO TOQUE em core/sessions/*, core/scheduler.py, core/state.py, core/events.py,
core/tasklog.py, daemon.py, cli.py, config.yaml, requirements.txt, tests/. Cinco outras
sessões estão em paralelo agora.

ESTA É A FASE DE MAIOR RISCO DO PLANO, e o risco não está no código: está no comportamento do
git no Windows. Valide empiricamente, não assuma.

Uma sessão Gemini está escrevendo tests/test_worktree.py em paralelo, contra a mesma spec.

ESCOPO:
1. core/worktree.py com as quatro funções da seção 2.2: create_track, remove_track, diff,
   integrate. Base: git worktree add -b geppetto/<run_id>/<track> <path> <base_ref>.
2. Worktrees FORA da árvore do repositório, em <repo>/../.geppetto-worktrees/<run_id>/<track>.
   Ler a raiz de config.yaml (worktree.root, já existe). Worktree aninhado dentro do próprio
   repo confunde git status e o agente.
3. Proteções de Windows, todas obrigatórias:
   a) verificar/habilitar core.longpaths — o caminho estoura 260 chars com node_modules;
   b) git worktree remove FALHA se algum processo tem handle aberto no diretório: encerrar o
      subprocesso antes, com --force como fallback e log explícito;
   c) remove_track idempotente — um worktree órfão de tentativa anterior não pode envenenar a
      próxima. Rodar git worktree prune antes de criar.
4. integrate(): merge SEQUENCIAL das branches em ordem topológica do DAG. Conflito NÃO é erro
   fatal — marcar a task como 'conflict', manter a branch viva, reportar no IntegrationReport.
   NUNCA resolver conflito automaticamente.
5. core/planner.py — estender o schema do plano com "kind": "text" | "code" e ajustar o system
   prompt do planejador para classificar cada tarefa.
6. Implementar a resolução de trilha (seção 2.1) como FUNÇÃO PURA e testável em worktree.py,
   recebendo o DAG e devolvendo {task_id: track}. Regra: 'text' não recebe worktree; 'code'
   herda a trilha da primeira dependência 'code', ou abre trilha nova se não houver.
   Mantenha essa função pura e sem I/O — é ela que a sessão Gemini vai testar isoladamente.

CRITÉRIO DE ACEITE:
- Dois worktrees criados, ambos editam o mesmo arquivo, integrate() reporta o conflito e o
  repositório original permanece intacto.
- remove_track roda duas vezes seguidas sem erro.
```

## C3 — Claude (Sonnet 5): Fase 3 Daemon

```
Leia docs/MIGRATION.md, docs/PROJECT.md e CLAUDE.md antes de começar. Siga a seção RTK do
CLAUDE.md em todos os comandos.

Implemente a FASE 3 (Daemon) do docs/MIGRATION.md.

ARQUIVOS QUE VOCÊ PODE TOCAR:
  daemon.py (novo), core/bus.py (novo)

NÃO TOQUE em core/sessions/*, core/scheduler.py, core/state.py, core/events.py,
core/tasklog.py, core/worktree.py, core/planner.py, cli.py, config.yaml, requirements.txt,
tests/. Cinco outras sessões estão em paralelo agora.

DEPENDÊNCIA: core/tasklog.py tem as assinaturas prontas mas o corpo levanta
NotImplementedError — uma sessão Gemini está implementando em paralelo. IMPORTE e use
normalmente; não implemente o corpo você mesmo e não altere as assinaturas.

As dependências (fastapi, uvicorn, websockets, httpx) e as chaves de config (daemon.host,
daemon.port, daemon.token_path) JÁ EXISTEM. Não adicione nem altere.

ESCOPO:
1. core/bus.py — pub/sub in-process com fan-out para N assinantes via asyncio.Queue(maxsize=N).
   REGRA CRÍTICA: assinante lento é DESCARTADO, nunca bloqueia o produtor. Uma UI travada não
   pode travar os agentes.
2. daemon.py — FastAPI + uvicorn com todos os endpoints da seção 3.3, incluindo
   WS /runs/{id}/events?from_seq=N.
3. Persistência em dois níveis (seção 3.2): eventos ESTRUTURAIS (init, tool_use, result, error,
   usage, mudança de status) na tabela events do SQLite; stream bruto completo via
   core/tasklog.py. NÃO persista text_delta no SQLite — são dezenas de milhares de linhas por
   task e inviabilizam o banco.
4. O replay do from_seq tem RACE CONDITION conhecida: eventos que chegam entre a leitura do
   snapshot histórico e a inscrição no bus podem se perder ou duplicar. Resolva inscrevendo no
   bus PRIMEIRO, bufferizando, depois lendo o histórico, e deduplicando por seq ao drenar o
   buffer. Esta é a parte mais difícil da tarefa — trate com cuidado.
5. Segurança (seção 3.4), obrigatório: bind SOMENTE em 127.0.0.1; token gerado em
   ~/.geppetto/daemon.token na primeira execução com permissão restritiva, exigido no header
   Authorization em todas as rotas exceto /health. Este daemon executa agentes com escrita em
   disco: expor em 0.0.0.0 é entregar execução remota de código. NÃO torne o bind configurável
   para fora de loopback.
6. O daemon ainda não precisa acionar o Scheduler de verdade — essa ligação é da Onda 2. Use um
   produtor de eventos falso para desenvolver.

CRITÉRIO DE ACEITE:
- Dois clientes WebSocket na mesma run recebem o mesmo stream.
- Reconectar com from_seq reconstrói o estado sem perda e sem duplicata.
- Requisição sem token é rejeitada com 401.
```

## G1 — Gemini 3.1 Pro: testes de streaming + fixtures

```
Leia docs/MIGRATION.md, docs/PROJECT.md e GEMINI.md antes de começar.

ATENÇÃO: o agy NÃO tem hook de reescrita automática. Todo comando precisa do prefixo rtk
digitado explicitamente, conforme a seção RTK do GEMINI.md.

Você vai escrever a suíte de testes da FASE 1 (Streaming) A PARTIR DA ESPECIFICAÇÃO, em
paralelo a uma sessão Claude que está implementando o código agora, sem que vocês vejam o
trabalho um do outro. Você NÃO vai implementar a Fase 1. Seus testes são o árbitro do contrato.

ARQUIVOS QUE VOCÊ PODE TOCAR:
  tests/test_streaming.py, tests/fixtures/

NÃO TOQUE em nenhum arquivo de core/, nem em cli.py, config.yaml, requirements.txt ou outros
arquivos de tests/. Cinco outras sessões estão em paralelo agora. pytest e pytest-asyncio já
estão em requirements.txt.

FIXTURES — faça isto primeiro:
Grave NDJSON real das duas CLIs e salve em tests/fixtures/. Uma chamada trivial de cada basta:
  claude -p "responda apenas: ok" --model sonnet --output-format stream-json --verbose
  agy -p "responda apenas: ok" --output-format stream-json
Salve a saída crua. Os testes leem dessas fixtures — NÃO chame as CLIs de verdade dentro dos
testes. Os shapes esperados estão documentados na seção "Fatos verificados no ambiente" do
MIGRATION.md; use-os como fonte de verdade se a gravação divergir, e reporte a divergência.

ESCOPO — tests/test_streaming.py cobrindo:
1. Normalização: a fixture do claude e a do agy produzem a MESMA sequência de tipos de
   SessionEvent. É o requisito central — a UI não pode distinguir os provedores.
2. Retrocompatibilidade: execute() drenando execute_stream() devolve SessionResult equivalente
   ao comportamento atual.
3. Linha longa: um tool_result de mais de 64 KiB numa única linha NDJSON é processado sem
   LimitOverrunError.
4. stderr volumoso: um processo que escreve muito em stderr enquanto streama stdout não causa
   deadlock. Use um subprocesso Python real de fixture, não um mock — o deadlock só aparece
   com buffers de verdade.
5. Idle timeout: processo silencioso além de idle_timeout_seconds é morto; processo que emite
   eventos continuamente por mais que idle_timeout NÃO é morto. Este é o teste mais importante
   da suíte — é a regressão mais provável.
6. Hard timeout respeitado mesmo com eventos chegando.
7. Telemetria: tokens e custo extraídos corretamente do evento result, incluindo os campos de
   cache (cache_creation_input_tokens, cache_read_input_tokens).
8. rate_limit_event vira SessionEvent type="rate_limit" preservando rate_limit_info.
9. Exit code diferente de zero vira type="error" e SessionResult status="failed".

É ESPERADO E CORRETO que os testes falhem enquanto a implementação não existir. Marque com
@pytest.mark.xfail o que depender de detalhe ainda não definido na spec, em vez de inventar a
interface. Se a spec for ambígua num ponto, escreva o teste conforme sua leitura e ANOTE a
ambiguidade num comentário — não invente e não silencie.

Rode com: rtk test pytest tests/test_streaming.py -v
```

## G2 — Gemini 3.1 Pro: testes de worktree + pesquisa

```
Leia docs/MIGRATION.md, docs/PROJECT.md e GEMINI.md antes de começar.

ATENÇÃO: o agy NÃO tem hook de reescrita automática. Todo comando precisa do prefixo rtk
digitado explicitamente, conforme a seção RTK do GEMINI.md.

Duas tarefas: uma pesquisa e uma suíte de testes. FAÇA A PESQUISA PRIMEIRO — ela pode invalidar
parte da Fase 2 e quanto antes isso aparecer, melhor.

ARQUIVOS QUE VOCÊ PODE TOCAR:
  tests/test_worktree.py, docs/FINDINGS.md (novo)

NÃO TOQUE em nenhum arquivo de core/, nem em cli.py, config.yaml, requirements.txt ou outros
arquivos de tests/. Cinco outras sessões estão em paralelo agora.

TAREFA 1 — PESQUISA (risco aberto nº 2 do MIGRATION.md):
Determine empiricamente se o Antigravity CLI (agy) aceita executar com cwd arbitrário, ou seja,
se dá para rodá-lo dentro de um git worktree separado do repositório principal. Teste de
verdade: crie um diretório temporário, rode o agy lá dentro com um prompt trivial, e verifique
se ele opera sobre os arquivos daquele diretório. Teste também se --add-dir muda o
comportamento. Documente o resultado em docs/FINDINGS.md com os comandos exatos que você rodou
e a saída observada. Se NÃO aceitar, diga isso claramente — é um bloqueio de arquitetura da
Fase 2 e precisa ser sinalizado, não contornado por conta própria.

TAREFA 2 — TESTES:
Escreva tests/test_worktree.py a partir da seção 2 do MIGRATION.md, em paralelo a uma sessão
Claude que está implementando core/worktree.py agora, sem que vocês vejam o trabalho um do
outro. Cobrir:
1. Resolução de trilha — a função pura que recebe o DAG e devolve {task_id: track}. Teste com
   um DAG de pelo menos 6 tarefas misturando 'text' e 'code'. Casos obrigatórios: task 'text'
   não recebe trilha; task 'code' sem dependência 'code' abre trilha nova; task 'code' com
   dependência 'code' HERDA a trilha; task 'code' que depende de duas trilhas 'code'
   diferentes (caso ambíguo — teste o comportamento documentado e anote se a spec não define).
2. Idempotência: remove_track chamado duas vezes seguidas não levanta exceção.
3. Ciclo de vida: create_track, escrever arquivo, diff() retorna o arquivo, remove_track limpa.
4. integrate() com duas branches que tocam arquivos DIFERENTES: merge limpo, sem conflito.
5. integrate() com duas branches que tocam a MESMA linha do MESMO arquivo: reporta conflito,
   marca 'conflict', NÃO aborta a run, e o repositório original fica intacto. Verifique o
   estado do repo original explicitamente ao final.
6. Caminho longo: um track com nome que leve o path além de 260 caracteres. Se falhar no
   Windows, esse é um achado legítimo — documente em docs/FINDINGS.md.

Testes que dependem de git de verdade devem criar um repositório temporário na fixture, nunca
operar sobre este repositório. É esperado que falhem enquanto a implementação não existir.

Rode com: rtk test pytest tests/test_worktree.py -v
```

## G3 — Gemini 3.1 Pro: tasklog + testes de daemon

```
Leia docs/MIGRATION.md, docs/PROJECT.md e GEMINI.md antes de começar.

ATENÇÃO: o agy NÃO tem hook de reescrita automática. Todo comando precisa do prefixo rtk
digitado explicitamente, conforme a seção RTK do GEMINI.md.

Você tem uma implementação e duas suítes de teste.

ARQUIVOS QUE VOCÊ PODE TOCAR:
  core/tasklog.py (implementar o corpo), tests/test_tasklog.py, tests/test_daemon.py,
  tests/test_bus.py

NÃO TOQUE em daemon.py nem core/bus.py — uma sessão Claude está implementando os dois agora.
Também não toque em nenhum outro arquivo de core/, cli.py, config.yaml, requirements.txt ou
outros arquivos de tests/. Cinco outras sessões estão em paralelo.

TAREFA 1 — IMPLEMENTAR core/tasklog.py:
O arquivo já existe com as assinaturas definidas e corpo raise NotImplementedError. Implemente
os corpos SEM ALTERAR AS ASSINATURAS — a sessão Claude do daemon está importando este módulo
agora e qualquer mudança de assinatura quebra o trabalho dela.

  append(run_dir, task_id, event)      -> escreve uma linha JSON em
                                          runs/<run_id>/tasks/<task_id>.jsonl, append-only
  tail(run_dir, task_id, lines=2000)   -> últimas N linhas, sem carregar o arquivo inteiro
  read_from(run_dir, task_id, seq)     -> linhas a partir do seq informado

Requisitos:
- append é chamado de várias corrotinas concorrentes: garanta que uma linha nunca saia
  entrelaçada com outra. Use um lock por arquivo.
- tail NÃO pode carregar o arquivo inteiro na memória — um .jsonl de task longa passa de
  centenas de MB. Leia do fim, por blocos.
- Linha corrompida (escrita parcial após um crash) deve ser PULADA com log, nunca derrubar a
  leitura.
- Criar diretórios sob demanda. Encoding utf-8 explícito, quebra de linha "\n" mesmo no
  Windows (não deixar o Python converter para \r\n, senão a contagem de bytes quebra o tail).

TAREFA 2 — tests/test_tasklog.py: cobrir append concorrente de 100 corrotinas sem
entrelaçamento, tail sem carregar o arquivo todo (teste com arquivo grande), read_from(seq),
linha corrompida pulada, e criação de diretório.

TAREFA 3 — tests/test_bus.py e tests/test_daemon.py, escritos a partir da seção 3 do
MIGRATION.md, contra a implementação que a sessão Claude está fazendo em paralelo:
1. bus: assinante lento é descartado e NÃO bloqueia o produtor. Este é o requisito crítico —
   prove que o produtor continua publicando com um assinante que nunca drena a fila.
2. bus: fan-out — N assinantes recebem todos os mesmos eventos.
3. daemon: dois clientes WebSocket na mesma run recebem o mesmo stream.
4. daemon: reconectar com from_seq não perde NENHUM evento e não duplica NENHUM. Teste com
   eventos sendo publicados DURANTE a reconexão — é exatamente aí que a race acontece.
5. daemon: requisição sem token é rejeitada com 401; /health responde sem token.
6. daemon: text_delta NÃO aparece na tabela events do SQLite (só no jsonl).

É esperado que as tarefas 2 e 3 falhem enquanto as implementações não existirem. Marque com
@pytest.mark.xfail o que depender de detalhe ainda não definido, em vez de inventar a interface.

Rode com: rtk test pytest tests/test_tasklog.py tests/test_bus.py tests/test_daemon.py -v
```

---

# ONDA 2 — Integração (solo, Opus 5)

```
Leia docs/MIGRATION.md, docs/FINDINGS.md e CLAUDE.md. Siga a seção RTK em todos os comandos.

Seis sessões trabalharam em paralelo em módulos isolados. Sua tarefa é fazer o merge das
branches e ligar tudo fim a fim. Esta é uma tarefa de INTEGRAÇÃO, não de implementação: prefira
ajustar pontos de junção a reescrever módulos. Onde um teste escrito por outra sessão falhar,
a suspeita inicial recai sobre a implementação, não sobre o teste — os testes foram escritos
contra a especificação por um modelo que não viu o código.

ESCOPO:
1. Merge das branches das 6 sessões, resolvendo conflitos (devem ser poucos: os conjuntos de
   arquivos foram desenhados como disjuntos).
2. Remover os @pytest.mark.xfail que não fazem mais sentido e fazer a suíte inteira passar.
3. Scheduler consumindo execute_stream() em vez de execute(), publicando cada SessionEvent no
   bus e persistindo conforme a política de dois níveis da seção 3.2.
4. Ligar o Scheduler ao worktree: resolver a trilha de cada task, passar o cwd correto ao
   subprocesso, disparar integrate() ao fim da run.
5. Ligar o daemon ao Scheduler de verdade, substituindo o produtor falso.
6. Implementar o governor de cota (risco aberto nº 1 do MIGRATION.md): ao receber
   rate_limit_event, reduzir dinamicamente o semáforo do Scheduler em vez de deixar a task
   falhar com [RATE_LIMIT_EXCEEDED]. Só DEPOIS disso subir max_parallel_tasks de 2 para 4.
7. cli.py vira cliente do daemon, preservando --local para o modo embutido atual.
8. Atualizar docs/PROJECT.md refletindo a arquitetura nova e incorporar o que estiver em
   docs/FINDINGS.md.

CRITÉRIO DE ACEITE:
- rtk test pytest tests/ passa inteiro, sem xfail pendente.
- Uma run real com 4 tarefas (2 code em worktrees, 2 text) conclui, integra e reporta custo.
- Um cliente WebSocket acompanha a run inteira em tempo real e sobrevive a reconexão.
```

---


---

# ONDA 3 — Interface (solo, Gemini 3.1 Pro)

A Fase 4 do `MIGRATION.md` deixou a escolha de UI em aberto (TUI Textual vs. desktop Tauri).
Decisão tomada: **web app local (Vite + React + TS) falando com o daemon**, porque:

- O cockpit de referência tem um **painel de detalhe embutido** ao lado do grid — uma TUI
  Textual não renderiza isso bem, e o painel é metade do valor.
- Tauri exige toolchain Rust e sobe muito o custo do primeiro build. O mesmo código React é
  embrulhado em Tauri depois, sem retrabalho — a decisão fica adiada, não perdida.

**O daemon não tem CORS** (verificado). Em vez de afrouxar o daemon, o dev server do Vite faz
proxy e injeta o `Authorization` no servidor — o token nunca chega ao browser. Isso é requisito,
não detalhe: é o que mantém a postura de segurança da seção 3.4.

**Ferramenta local, e só local.** Nesta fase não existe deploy, acesso remoto nem
multiusuário. O backend já está travado nisso (`start_daemon` fixa `127.0.0.1` no código e
ignora o `daemon.host` do config, de propósito). O ponto frágil passa a ser o **dev server da
UI**: ele faz proxy autenticado para o daemon, então expor o Vite na rede equivale a entregar
execução remota de código autenticada. O prompt trata isso como requisito de segurança, não
como preferência.

**O daemon não tem conceito de "projeto".** A referência abre um path e orquestra a partir dele;
aqui, cada run carrega um `repo_path`. O agrupamento por projeto é feito **na UI**, agregando
`GET /runs` por `repo_path` — não há (nem deve ser inventado) endpoint de projetos.

## G4 — Gemini 3.1 Pro: cockpit web

```
Leia docs/PROJECT.md, docs/MIGRATION.md e GEMINI.md antes de começar.

ATENÇÃO: o agy NÃO tem hook de reescrita automática. Todo comando precisa do prefixo rtk
digitado explicitamente, conforme a seção RTK do GEMINI.md.

Você vai construir a INTERFACE do geppetto-cli: um cockpit web que mostra uma run acontecendo
em tempo real. O backend está pronto e NÃO deve ser alterado por você.

ARQUIVOS QUE VOCÊ PODE TOCAR:
  ui/  (crie o diretório; é todo seu)

NÃO TOQUE em core/, daemon.py, cli.py, config.yaml, tests/ ou requirements.txt. Se você
concluir que precisa de uma mudança no backend, PARE e escreva o que falta em ui/BACKEND.md
com o motivo — não edite o backend por conta própria.

========================================================================
STACK
========================================================================
Vite + React + TypeScript. Sem Tauri nesta onda (o mesmo código será embrulhado depois).
Sem biblioteca de componentes pesada (nada de MUI/Ant) — o visual é bem específico e um
design system genérico atrapalha mais do que ajuda. CSS puro ou Tailwind, à sua escolha.

========================================================================
ESCOPO: LOCAL, E SÓ LOCAL — isto não é preferência, é requisito
========================================================================
Esta ferramenta roda na máquina do usuário e em nenhum outro lugar. Nesta fase NÃO existe
deploy, acesso remoto, multiusuário, login ou nuvem.

O PERIGO ESPECÍFICO DESTA ONDA, leia com atenção:
O dev server do Vite vai fazer proxy para o daemon INJETANDO o token de autenticação. Ou seja,
qualquer coisa que alcance o Vite alcança o daemon autenticada. O daemon executa agentes de IA
com permissão de escrita em disco. Portanto, expor o Vite na rede = entregar execução remota de
código a quem estiver na mesma rede.

O Vite imprime "use --host to expose" no console e é tentador seguir a sugestão. NÃO SIGA.

Regras, todas obrigatórias:
- `server.host` e `preview.host` fixos em '127.0.0.1' no vite.config. Nunca true, nunca
  '0.0.0.0', nunca `--host` nos scripts do package.json.
- Nenhuma requisição para fora do loopback em runtime. Sem Google Fonts, sem CDN, sem
  unpkg/jsdelivr: fontes, ícones e libs entram no bundle. A tela tem que abrir com a máquina
  offline (as CLIs dos agentes é que falam com a internet, a UI não).
- Sem analytics, telemetria, Sentry ou qualquer beacon. Se o scaffold trouxer algo assim,
  remova.
- Sem Dockerfile, sem docker-compose, sem config de Vercel/Netlify/Fly, sem CI de deploy.
  Não é para publicar em lugar nenhum.
- Sem tela de login, sem sessão de usuário, sem multi-tenant. Um usuário, uma máquina.
- O token do daemon nunca vai para o browser: nem no bundle, nem em localStorage, nem em
  variável VITE_* (tudo que começa com VITE_ é embutido no JS e fica visível). Ele só existe
  no processo do dev server.

Se em algum momento parecer que a tarefa exige abrir para a rede, PARE e escreva em
ui/BACKEND.md. Não decida isso sozinho.

========================================================================
COMO FALAR COM O BACKEND — leia esta seção inteira antes de escrever código
========================================================================
O daemon roda em http://127.0.0.1:8787, exige `Authorization: Bearer <token>` em tudo menos
/health, e NÃO tem CORS. O token está em ~/.geppetto/daemon.token.

Configure o dev server do Vite para fazer proxy de /api -> 127.0.0.1:8787, lendo o token do
arquivo e injetando o header NO PROXY (lado servidor). O browser nunca vê o token e não há
requisição cross-origin. Faça o mesmo para o WebSocket (ws: true no proxy).
Rode o daemon com: rtk proxy python daemon.py

ENDPOINTS QUE EXISTEM (não invente outros):
  GET  /health                        público; { status, rate_limit_info, active_runs, governors }
  POST /runs                          { demand, repo_path, base_ref } -> { run_id, status }
  GET  /runs                          lista de runs: demand, status, repo_path, base_ref, stats{}
  GET  /runs/{id}                     { demand, status, repo_path, tasks[], totals{} }
  WS   /runs/{id}/events?from_seq=N   replay a partir de N, depois ao vivo
  GET  /tasks/{id}/log?tail=2000      scrollback bruto da tarefa
  GET  /tasks/{id}/diff               diff do worktree da trilha
  POST /tasks/{id}/interrupt          mata o subprocesso
  POST /tasks/{id}/retry              re-executa
  POST /runs/{id}/integrate           merge das trilhas

Não existe endpoint separado para listar tarefas de uma run: elas vêm em GET /runs/{id}.

CAMPOS DE CADA TAREFA em GET /runs/{id}.tasks[] — é com isto que você monta um pane:
  task_id, agent ('sonnet'|'gemini'), kind ('code'|'text'), status, prompt, result,
  depends_on[], track, cwd, session_id, model, tokens_in, tokens_out, cache_read,
  cache_write, cost_usd, started_at, finished_at, created_at, updated_at

========================================================================
O CONTRATO DE EVENTOS — é o coração da tela
========================================================================
Cada mensagem do WebSocket é um JSON:
  { run_id, task_id, seq, type, ts, data }

`type` é um de:
  init          data: { session_id, cwd, model, tools, permission_mode }
  text          data: { text }        <- texto incremental do agente; é o corpo do pane
  thinking      data: { text }
  tool_use      data: { id, name, input }
  tool_result   data: { tool_use_id, content, is_error }
  usage         data: { input_tokens, output_tokens, cache_read_input_tokens,
                        cache_creation_input_tokens, total_cost_usd, session_id }
  rate_limit    data: rate_limit_info bruto
  result        data: { status, output, session_id, total_cost_usd }
  error         data: { message }
  log           data: { message }     <- stderr da CLI
  status_change data: { status, agent, kind, track, cwd }  <- mudança de status da tarefa

Claude e Gemini já chegam normalizados nesse mesmo contrato. A UI NUNCA deve tentar
distinguir o provedor a partir do shape do evento.

TRÊS REGRAS QUE VOCÊ NÃO PODE ERRAR:

1. `seq` e reconexão. `seq` é monotônico e contíguo POR RUN, e só eventos estruturais têm
   `seq` (eventos `text`/`thinking`/`log` vêm com seq null). Guarde o maior seq recebido.
   Ao reconectar, use ?from_seq=<maior+1>. Descarte qualquer evento cujo seq <= maior já
   visto: durante o replay o servidor pode reentregar. Se você ignorar isso, a tela duplica
   linhas na reconexão.

2. O barramento DESCARTA assinante lento. Se a UI não drenar o WebSocket rápido o bastante,
   o servidor corta a conexão sem avisar. Isso é por design — uma UI travada não pode travar
   os agentes. Portanto: reconexão automática com backoff é obrigatória, não opcional, e o
   estado da tela tem que ser reconstruível a partir de GET /runs/{id} + ?from_seq=N.

3. Eventos `text` NÃO são persistidos no SQLite, só no scrollback em disco. Consequência
   prática: ao abrir um pane de uma tarefa que já rodou, o texto NÃO virá pelo WebSocket —
   busque em GET /tasks/{id}/log?tail=2000. O WebSocket serve o que está acontecendo agora;
   o /log serve o histórico. Trate os dois.

Um evento com data.scope === "run" é da RUN, não de uma tarefa (task_id vem vazio): é assim
que chegam "planning", "running", "integrated" e o resultado final com totais e o estado do
governor de cota.

========================================================================
A TELA — referência visual
========================================================================
Referência de estilo: https://overclock.sh — visite se tiver acesso à web. Se não tiver, o
diagrama e as descrições abaixo bastam: tema escuro quase preto, um acento quente (laranja),
tipografia monoespaçada, densidade alta, cada pane com moldura e cor própria no cabeçalho,
tudo com cara de cockpit de terminal e não de dashboard corporativo.
INSPIRE-SE no layout, na densidade e no clima. NÃO copie logo, nome, cores de
marca nem textos — é um produto real de terceiros. O nosso se chama geppetto.

Estrutura, de fora pra dentro:

  +--------------------------------------------------------------------------+
  | [proj-a] [proj-b*] [proj-c]                          daemon ok | cota 4/4 |  <- topo
  +----------+--------------------------------+----------------------------+--+
  | MISSOES  |  GRID DE PANES                 |  DETALHE                   |
  |          |                                |                            |
  | o run 1 4|  +------------+ +------------+ |  diff da trilha            |
  | o run 2 3|  | task_1     | | task_2     | |  (tarefas kind=code)       |
  | o run 3 2|  | sonnet code| | gemini text| |                            |
  |          |  | [stream]   | | [stream]   | |  ou prompt/result          |
  | ARQUIV. 9|  | tok  custo | | tok  custo | |  (tarefas kind=text)       |
  +----------+--------------------------------+----------------------------+
  | tokens 13.5k in / 2.9k out  -  $0.33  -  cota 35%  -  concorrencia 4/4  |
  +--------------------------------------------------------------------------+

TOPO — abas de PROJETO. Um projeto é um `repo_path`: agregue `GET /runs` por repo_path e
mostre o basename como rótulo da aba. Abrir um projeto filtra a lista de missões da esquerda.
Tenha um seletor para abrir um path novo (input de caminho); ele vira o `repo_path` do
POST /runs. Não existe endpoint de projetos — esse agrupamento é só da UI.

ESQUERDA — missões (runs) do projeto ativo, cada uma com a demanda truncada, um ponto de
status colorido e a contagem de tarefas. Clicar troca a run acompanhada. Runs terminadas vão
para uma seção recolhida no fim.

CENTRO — um pane por tarefa, em grid que acomoda de 1 a ~8 panes sem virar scroll infinito.
Cada pane:
  - cabeçalho: task_id, chip do agente (sonnet/gemini), chip do kind (code/text), chip da
    trilha quando houver, e à direita o par de tokens in/out abreviado ("6 / 516")
  - sub-cabeçalho: model e cwd (vêm do evento `init` e dos campos da tarefa)
  - corpo: o texto do agente aparecendo incrementalmente (evento `text`). Renderize
    `tool_use` como uma linha destacada no formato  ● Nome(argumento-principal)  e
    `tool_result` com is_error=true em vermelho. `log` é stderr: colapsado por padrão.
  - rodapé: custo da tarefa e, enquanto running, tempo decorrido desde started_at
  - estado visual por status: pending / running / done / failed / blocked / cancelled /
    conflict. São exatamente esses sete. `conflict` = trilha que não mesclou na integração.
  - botões: interromper (enquanto running) e retry (depois)
  - auto-scroll no corpo, com trava quando o usuário rola pra cima

DIREITA — painel do pane selecionado. Para kind=code, o diff da trilha (GET /tasks/{id}/diff)
com realce de sintaxe. Para kind=text, o prompt e o result completos. Deixe o espaço
preparado para um preview em iframe no futuro, mas NÃO invente endpoint de preview.

RODAPÉ — barra sempre visível: totais da run (tokens, custo acumulado), utilização de cota e
concorrência corrente contra o teto. O /health devolve `governors` com { current_limit,
max_limit, adjustments }. Quando o governor reduzir a concorrência, isso precisa ficar
VISÍVEL — é o sinal de que a run está sendo estrangulada por cota, e é a informação mais
acionável da tela inteira.

CRIAR RUN — campo de demanda que faz POST /runs com o repo_path do projeto ativo, e já passa
a acompanhar a run criada.

========================================================================
O QUE A REFERÊNCIA TEM E NÓS NÃO TEMOS — não invente
========================================================================
A screenshot mostra vários elementos que o NOSSO backend não alimenta. Se você replicar a
tela literalmente, vai inventar dados que não existem. Mapeamento honesto:

  Na referência              | Aqui
  ---------------------------|--------------------------------------------------
  "F0 4/4 DNA entregue"      | NÃO TEMOS fases nem gates. Use status + progresso
  (fases e gates por pane)   | de dependências (quantas depends_on já estão done).
  ---------------------------|--------------------------------------------------
  preview do site ao vivo    | NÃO TEMOS, e NÃO é para você construir nesta onda. O
                             | painel direito é diff/result. Seria preciso um endpoint novo
                             | servindo o worktree da trilha, e o backend está congelado
                             | para você. Se achar que vale, escreva a proposta em
                             | ui/BACKEND.md — deixe o layout com espaço para um iframe,
                             | mas sem placeholder mentiroso na tela.
  ---------------------------|--------------------------------------------------
  CHAT / JARVIS / VOL (voz)  | NÃO TEMOS. Omita.
  ---------------------------|--------------------------------------------------
  "+ PANE" (abrir pane       | NÃO TEMOS. Os panes vêm do plano do Opus; não há
  manualmente)               | como criar um agente avulso.
  ---------------------------|--------------------------------------------------
  LV 6 / 144.5M (XP, nível)  | NÃO TEMOS. Omita.
  ---------------------------|--------------------------------------------------
  "receita carregada",       | NÃO TEMOS. Nosso equivalente é a demanda da run.
  squads, packager           |
  ---------------------------|--------------------------------------------------
  ARQUIVOS (file tree)       | NÃO TEMOS endpoint de árvore. Omita nesta onda.
  ---------------------------|--------------------------------------------------
  token badge por pane       | TEMOS: tokens_in/tokens_out e o evento `usage`.
  custo por pane             | TEMOS: cost_usd e usage.total_cost_usd.
  cwd e modelo por pane      | TEMOS: campos cwd/model + evento `init`.
  tool calls no stream       | TEMOS: eventos tool_use / tool_result.
  spinner de tarefa ativa    | TEMOS: status running + started_at para o cronômetro.

Regra geral: se um elemento visual não tem campo correspondente na lista de CAMPOS DE CADA
TAREFA nem no contrato de eventos, ele não entra. Prefira uma tela menor e verdadeira a uma
tela cheia de placeholder.

========================================================================
COMO TESTAR SEM QUEIMAR COTA
========================================================================
Rodar runs reais custa dinheiro de assinatura. Para desenvolver a tela, use as runs já
gravadas em runs/ neste repositório — elas têm state.sqlite e tasks/*.jsonl reais.

1. Escreva um script em ui/mock/ que releia esses .jsonl e os sirva por um WebSocket local no
   mesmo formato do daemon, com temporização, mais um stub dos endpoints REST lendo o
   state.sqlite. Desenvolva a tela inteira contra esse mock.
2. Se precisar de material novo, gere uma run barata só de texto:
   rtk proxy python cli.py run --local "Explique em uma frase o que e um DAG e o que e um
   git worktree, duas tarefas kind text independentes"
3. Só no fim valide contra o daemon de verdade.

Para ver panes kind=code com trilha e diff, use a run 20260915_194717 em runs/ — ela tem
2 tarefas code (com track e cwd preenchidos) e 2 text.

========================================================================
CRITÉRIO DE ACEITE
========================================================================
- `npm run dev` em ui/ sobe a tela, que conversa com o daemon pelo proxy, sem nenhum erro de
  CORS e sem o token aparecer em qualquer lugar do bundle ou do DevTools.
- Abrir um projeto (repo_path) filtra as missões daquele path; criar uma run a partir dali
  usa o repo_path correto.
- Uma run de 4 tarefas aparece como 4 panes, com o texto surgindo incrementalmente em cada um
  e o custo subindo no rodapé.
- Fechar a aba e reabrir reconstrói a tela inteira: status de cada tarefa, scrollback e totais.
- Matar o processo do daemon e subir de novo: a UI reconecta sozinha e não duplica linha
  nenhuma.
- Uma tarefa kind=code mostra o diff da trilha no painel da direita; uma kind=text mostra
  prompt e result.
- Nenhum elemento da tela exibe dado que o backend não fornece.
- `grep -rE "0\.0\.0\.0|--host|host: *true" ui/` não retorna nada, e o vite.config fixa
  127.0.0.1 em server e preview.
- Com a máquina offline (só o daemon de pé), a tela abre e renderiza uma run já gravada sem
  nenhuma requisição externa falhando — confira a aba Network do DevTools.
- Nenhuma ocorrência do token em ui/dist/ depois de `npm run build`.
- ui/README.md explica como rodar, e ui/BACKEND.md lista o que faltou no backend (ou diz que
  não faltou nada).
```
