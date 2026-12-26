export type GuideLang = 'pt-BR' | 'en'
export interface GuidePrompt { id: string; title: string; description: string; prompt: string }
export interface GuideInstall { label: string; command: string }
export interface GuideSkill {
  id: 'rtk' | 'ponytail' | 'graphify'
  name: string
  scope: 'global' | 'project'
  repoUrl: string
  summary: string
  benefits: string[]
  install: GuideInstall[]
  note?: string
}
export interface GuideContent { prompts: GuidePrompt[]; skills: GuideSkill[] }

const PT: GuideContent = {
  prompts: [
    {
      id: 'agents-md',
      title: 'Criar o AGENTS.md (fonte única)',
      description: 'Use no primeiro dia de um projeto, ou quando cada IA segue regras diferentes, para ter um único arquivo de verdade para todas.',
      prompt: `Quero que todas as IAs deste projeto (Claude Code, Codex, Gemini/Antigravity e Cursor) sigam as mesmas regras. Crie o AGENTS.md como FONTE ÚNICA de verdade.

Passos:
1. Analise o projeto antes de escrever: stack e versões, gerenciador de pacotes, comandos reais de build, teste, lint e execução (leia package.json, pyproject.toml, Makefile, CI etc.), estrutura de pastas e convenções de código e de commit. Não invente nada: tudo o que você citar deve existir no repositório.
2. Escreva o AGENTS.md na raiz, curto e denso, com estas seções:
   - O que é o projeto (2 a 4 linhas).
   - Stack real.
   - Onde as coisas estão (tabela caminho -> responsabilidade).
   - Regras que o código não conta (decisões, armadilhas, proibições, invariantes que um recém-chegado não adivinharia).
   - Comandos obrigatórios (build, teste, lint, formatação) exatamente como se executam.
   - Quando usar o quê: tabela que mapeia situação -> rule, skill, agent ou ferramenta. Se ainda não existirem rules, skills ou agents, deixe a tabela pronta só com as ferramentas disponíveis; ela será completada depois.
3. Crie o CLAUDE.md contendo na primeira linha @AGENTS.md e, abaixo, SOMENTE particularidades do Claude Code (ex.: papel de orquestrador, hooks, comportamento de ferramentas).
4. Crie o GEMINI.md contendo na primeira linha @./AGENTS.md e, abaixo, SOMENTE particularidades do Gemini/Antigravity. O Codex e o Cursor leem o AGENTS.md nativamente, então não precisam de arquivo extra.
5. Nunca duplique conteúdo entre os arquivos: o que é comum vive só no AGENTS.md.
6. Valide: execute ou verifique cada comando citado e confirme que cada caminho citado existe. Corrija o que estiver errado.

Critérios de aceite:
- AGENTS.md na raiz com todas as seções acima, sem trechos genéricos ou inventados.
- CLAUDE.md e GEMINI.md com a importação correta na primeira linha e nenhuma regra repetida.
- Todos os comandos e caminhos citados foram verificados.
- Ao final, liste o que foi criado e qualquer comando que não pôde ser validado.`,
    },
    {
      id: 'rules-skills-agents',
      title: 'Criar rules, skills e agents',
      description: 'Use depois do AGENTS.md para transformar convenções e fluxos recorrentes em rules, skills e agents que as IAs aplicam sozinhas.',
      prompt: `Com base no AGENTS.md e no código atual, crie as RULES, SKILLS e AGENTS deste projeto. Paralelize o trabalho por tipo de artefato (um agente para rules, um para skills, um para agents) e, no fim, revise a consistência entre todos.

Entregáveis:
1. Rules em .claude/rules/<area>.md: uma por área do projeto (ex.: backend, frontend, banco de dados, testes, release). Regras curtas, imperativas e verificáveis; nada que já esteja no AGENTS.md. Se a rule só vale para certos arquivos, indique no cabeçalho.
2. Skills em .claude/skills/<nome>/SKILL.md, cada uma com frontmatter contendo name e description. A description deve dizer QUANDO usar a skill (gatilho claro), não apenas o que ela faz. Crie skills para os fluxos recorrentes do projeto, por exemplo:
   - início de demanda / mapa de impacto (o que consultar e ler antes de mexer);
   - suíte verde (matriz "mexeu em X -> rode Y" com os comandos reais);
   - release (checklist de versão, notas e publicação);
   - relatório de execução (formato padrão de fechamento com arquivo:linha e resultados reais de testes).
   Ajuste a lista ao que o projeto realmente tem.
3. Agents em .claude/agents/<nome>.md, cada um com frontmatter contendo name, description e tools. Crie papéis especialistas úteis, como backend, frontend, reviewer e release, restringindo as tools ao mínimo necessário (o reviewer, por exemplo, só lê e roda comandos de verificação).
4. Atualize a seção "Quando usar o quê" do AGENTS.md apontando para cada rule, skill e agent criado, com a situação que dispara o uso de cada um.

Critérios de aceite:
- Todo arquivo tem frontmatter válido e description que diz quando usar.
- Nenhuma regra está duplicada entre rules, skills e AGENTS.md.
- Todos os comandos citados existem e foram verificados.
- A tabela "Quando usar o quê" referencia todos os itens criados e nenhum item inexistente.
- Ao final, entregue um resumo com a lista de arquivos criados e as inconsistências encontradas e corrigidas na revisão.`,
    },
    {
      id: 'setup-skills',
      title: 'Instalar as skills recomendadas',
      description: 'Use para instalar e configurar RTK, Ponytail e Graphify e registrar no AGENTS.md como as IAs devem usá-los.',
      prompt: `Instale e configure as 3 skills recomendadas e registre as regras de uso no AGENTS.md.

Skills:
- RTK (global): proxy de CLI que filtra a saída de comandos de desenvolvimento. Repositório: https://github.com/rtk-ai/rtk
- Ponytail (global): faz o agente escrever o mínimo de código necessário. Repositório: https://github.com/dietrichgebert/ponytail
- Graphify (neste projeto): grafo de conhecimento consultável do código. Repositório: https://github.com/safishamsi/graphify

Passos:
1. Verifique o que já está instalado (rtk --version, graphify --help, plugins do Claude Code) e pule o que já existir.
2. RTK: instale pelo método adequado ao sistema (macOS: brew install rtk; Linux/macOS/WSL: script oficial do README; Windows: winget install rtk-ai.rtk). Rode rtk init -g para ativar globalmente no Claude Code e confirme com rtk gain que é o pacote certo (existe outro pacote chamado rtk no crates.io). Avise o usuário que o agente precisa ser reiniciado.
3. Ponytail: instale SOMENTE a partir de DietrichGebert/ponytail (GitHub) ou @dietrichgebert/ponytail (npm). No Claude Code, os comandos são "/plugin marketplace add DietrichGebert/ponytail" e depois "/plugin install ponytail@ponytail", executados pelo usuário em prompts separados. Se alguma etapa exigir um comando interativo de slash, escreva o passo exato para o usuário executar.
4. Graphify: instale o CLI (uv tool install graphifyy; o pacote tem dois "y" e o comando é graphify; requer Python 3.11+), depois rode graphify install --project na pasta do projeto. O grafo em si é gerado no prompt "Mapear o projeto".
5. Registre no AGENTS.md, em "Regras" e em "Quando usar o quê", exatamente estas regras de uso:
   - RTK: usar em comandos ruidosos (testes, git, listagens, logs) para economizar tokens.
   - Graphify-First: antes de usar grep ou ler arquivos inteiros, consultar graphify query "<termo>" e ler só o trecho indicado.
   - Ponytail: ao escrever código, fazer o mínimo necessário; antes de criar, verificar se já existe, se a stdlib resolve ou se uma mudança de uma linha basta.
6. Confirme que graphify-out/ NÃO está no .gitignore, para que o time e todas as IAs compartilhem o grafo.

Critérios de aceite:
- Cada ferramenta tem sua instalação verificada por um comando de checagem.
- O AGENTS.md contém as três regras de uso, sem duplicar conteúdo existente.
- Lista final com o que foi instalado, o que já existia e o que o usuário precisa fazer manualmente (reiniciar o agente, executar comandos de slash).`,
    },
    {
      id: 'map-project',
      title: 'Mapear o projeto (grafo + arquitetura)',
      description: 'Use logo após instalar o Graphify, ou ao assumir um projeto desconhecido, para ter o grafo e um resumo de arquitetura.',
      prompt: `Gere o grafo de conhecimento deste projeto com o graphify e escreva um resumo de arquitetura.

Passos:
1. Confirme que o graphify está instalado (graphify --help). Se não estiver, instale com uv tool install graphifyy e rode graphify install --project.
2. Gere o grafo da pasta do projeto (no assistente, /graphify .). Isso cria graphify-out/ com graph.json, GRAPH_REPORT.md e graph.html. Ignore pastas de dependências e artefatos de build.
3. Leia o GRAPH_REPORT.md e use graphify query "<termo>" para investigar os nós mais conectados, SEM varrer arquivos às cegas. Leia o código apenas nos trechos indicados (arquivo e linha).
4. Escreva docs/arquitetura.md (ou o equivalente que o projeto já usa) com:
   - Visão geral em poucas linhas.
   - Módulos centrais: responsabilidade de cada um e com quem se conecta.
   - Fluxos principais, ponta a ponta (ex.: requisição -> serviço -> banco), citando arquivo:linha.
   - Riscos: acoplamentos fortes, pontos únicos de falha, áreas sem testes, código morto ou duplicado.
   - Como manter o grafo atualizado (graphify update .).
5. Garanta que graphify-out/ está versionado (fora do .gitignore) e registre no AGENTS.md a regra Graphify-First: consultar o grafo antes de grep.

Critérios de aceite:
- graphify-out/ existe e responde a graphify query com resultados reais do projeto.
- docs/arquitetura.md cita módulos e fluxos reais, com arquivo:linha verificados.
- A seção de riscos tem itens concretos, não genéricos.
- Nada foi inventado: o que não pôde ser confirmado aparece marcado como hipótese.`,
    },
    {
      id: 'living-docs',
      title: 'Auditoria de documentação viva',
      description: 'Use periodicamente, ou antes de um release, para achar e corrigir divergências entre a documentação e o código.',
      prompt: `Faça uma auditoria de documentação viva: compare a documentação com o código real, liste as divergências e corrija.

Passos:
1. Inventarie a documentação: README, AGENTS.md, CLAUDE.md, GEMINI.md, docs/, rules, skills e agents. Se existir graphify-out/, use graphify query para localizar o código correspondente em vez de varrer pastas.
2. Para cada afirmação verificável (comando, caminho, nome de função, variável de ambiente, porta, versão, fluxo, contrato de API), confira no código e nos arquivos de configuração. Execute os comandos citados quando for seguro.
3. Classifique cada divergência: desatualizado (o código mudou), incorreto (nunca foi verdade), faltando (existe no código e não está documentado) ou obsoleto (documenta algo removido).
4. Corrija os documentos. Em caso de conflito, a precedência é: código real > documentação > planos. Não altere o código para casar com a documentação, a menos que a divergência seja claramente um bug; nesse caso, apenas relate.
5. Mantenha cada informação em um só lugar: se algo está duplicado, deixe a versão canônica e aponte para ela.
6. Se houver grafo, rode graphify update . ao terminar.

Critérios de aceite:
- Relatório final com tabela: documento, trecho, tipo da divergência, correção aplicada, evidência (arquivo:linha).
- Nenhum comando ou caminho citado na documentação deixa de existir.
- Itens que exigem decisão humana ficam listados separadamente, sem alteração.`,
    },
  ],
  skills: [
    {
      id: 'rtk',
      name: 'RTK (Rust Token Killer)',
      scope: 'global',
      repoUrl: 'https://github.com/rtk-ai/rtk',
      summary: 'Proxy de CLI que filtra a saída de comandos de desenvolvimento antes de ela entrar no contexto da IA. Instala uma vez e vale para todos os projetos.',
      benefits: [
        'O README afirma reduzir o consumo de tokens em 60 a 90% nos comandos comuns de desenvolvimento ("reduces LLM token consumption by 60-90% on common dev commands").',
        'Até 90% menos saída de comando chegando ao contexto, o que deixa as sessões mais longas antes de estourar a janela.',
        'Ressalva do próprio README: 90% menos saída não significa 90% menos custo total, já que a saída de comandos é só parte do que a IA consome.',
        'Funciona de forma transparente: o hook reescreve comandos como git, pytest e ls para a versão filtrada.',
      ],
      install: [
        { label: 'macOS/Linux (Homebrew)', command: 'brew install rtk' },
        { label: 'Linux/macOS/WSL (script)', command: 'curl -fsSL https://raw.githubusercontent.com/rtk-ai/rtk/refs/heads/master/install.sh | sh' },
        { label: 'Windows', command: 'winget install rtk-ai.rtk' },
        { label: 'Ativar globalmente no Claude Code (reinicie o agente depois)', command: 'rtk init -g' },
        { label: 'Conferir se é o pacote certo', command: 'rtk gain' },
      ],
      note: 'Existe outro pacote chamado "rtk" no crates.io. Se rtk gain não funcionar, você instalou o pacote errado.',
    },
    {
      id: 'ponytail',
      name: 'Ponytail',
      scope: 'global',
      repoUrl: 'https://github.com/dietrichgebert/ponytail',
      summary: 'Prompt empacotado como skill/plugin que faz o agente escrever menos código: "pensa como o dev sênior mais preguiçoso da sala". Antes de codar, ele sobe uma escada de verificações e só então escreve o mínimo.',
      benefits: [
        'A escada: precisa mesmo? Já existe no código? A stdlib ou a plataforma resolve? Uma dependência já instalada ou uma mudança de 1 linha resolve? Só então escreve o mínimo.',
        'Nunca corta validação, tratamento de erro, segurança ou acessibilidade.',
        'Lógica arriscada ganha 1 teste pequeno.',
        'Comandos extras: /ponytail-review, /ponytail-audit e /ponytail-debt.',
        'Benchmark do autor (Ponytail 5, 39 tarefas no Claude Code; NÃO verificado de forma independente): cerca de 53% menos código, 41% menos tempo, 26% menos custo e 45% menos tokens, com 98% da lógica arriscada coberta por teste (contra 68% sem ele).',
      ],
      install: [
        { label: 'Claude Code, passo 1 (prompt separado)', command: '/plugin marketplace add DietrichGebert/ponytail' },
        { label: 'Claude Code, passo 2 (prompt separado)', command: '/plugin install ponytail@ponytail' },
        { label: 'Codex, passo 1', command: 'codex plugin marketplace add DietrichGebert/ponytail' },
        { label: 'Codex, passo 2 (depois abra /hooks no Codex, confie nos 2 hooks e inicie uma thread nova)', command: 'codex plugin add ponytail@ponytail' },
        { label: 'Outros agentes', command: 'Copie o AGENTS.md do repositório para o projeto ou instale skills/ponytail/SKILL.md como skill' },
      ],
      note: 'Instale somente de DietrichGebert/ponytail (GitHub) ou @dietrichgebert/ponytail (npm). Os números acima são do próprio autor.',
    },
    {
      id: 'graphify',
      name: 'Graphify',
      scope: 'project',
      repoUrl: 'https://github.com/safishamsi/graphify',
      summary: 'Transforma código, docs, schemas SQL, configs e PDFs em um grafo de conhecimento consultável (graphify-out/: graph.json, GRAPH_REPORT.md, graph.html). O código é parseado por AST tree-sitter: determinístico, sem LLM e nada sai da sua máquina (0 créditos de LLM para montar o grafo de código).',
      benefits: [
        'Performance: a IA consulta o grafo em vez de varrer arquivos com grep e leituras inteiras, então lê menos tokens e não refaz a exploração às cegas a cada sessão nova.',
        'Assertividade: as respostas vêm com arquivo:linha exatos, e a IA entende as relações entre módulos em vez de adivinhar pelo texto.',
        'Benchmark do README: no ERPNext, 82,0% de cobertura de fatos-chave contra 70,8% da linha de base grep/read; no LOCOMO, recall@10 de 0,497.',
        'O README não cita um número de economia de tokens, então não prometemos um.',
        'Compartilhado: com graphify-out/ versionado, todas as IAs e o time usam o mesmo mapa.',
      ],
      install: [
        { label: 'CLI (recomendado; requer Python 3.11+; pacote com dois "y")', command: 'uv tool install graphifyy' },
        { label: 'CLI (alternativas)', command: 'pipx install graphifyy' },
        { label: 'Skill no projeto (na pasta do projeto)', command: 'graphify install --project' },
        { label: 'Skill no Codex', command: 'graphify install --platform codex --project' },
        { label: 'Skill no Gemini', command: 'graphify install --platform gemini --project' },
        { label: 'Gerar o grafo (no assistente; no Codex use $graphify .)', command: '/graphify .' },
        { label: 'Manter atualizado', command: 'graphify update .' },
        { label: 'Consultar', command: 'graphify query "<termo>"' },
      ],
      note: 'Versione a pasta graphify-out/ (não a coloque no .gitignore) para que todas as IAs e o time compartilhem o grafo.',
    },
  ],
}

const EN: GuideContent = {
  prompts: [
    {
      id: 'agents-md',
      title: 'Create AGENTS.md (single source)',
      description: 'Use it on day one of a project, or when each AI follows different rules, to get one file of truth for all of them.',
      prompt: `I want every AI working on this project (Claude Code, Codex, Gemini/Antigravity and Cursor) to follow the same rules. Create AGENTS.md as the SINGLE SOURCE of truth.

Steps:
1. Analyze the project before writing: stack and versions, package manager, the real build, test, lint and run commands (read package.json, pyproject.toml, Makefile, CI, etc.), folder structure, and code and commit conventions. Do not invent anything: everything you cite must exist in the repository.
2. Write AGENTS.md at the root, short and dense, with these sections:
   - What the project is (2 to 4 lines).
   - Real stack.
   - Where things are (table: path -> responsibility).
   - Rules the code does not tell you (decisions, pitfalls, prohibitions, invariants a newcomer would not guess).
   - Mandatory commands (build, test, lint, format) exactly as they are run.
   - When to use what: a table mapping situation -> rule, skill, agent or tool. If no rules, skills or agents exist yet, leave the table ready with only the available tools; it will be completed later.
3. Create CLAUDE.md with @AGENTS.md on the first line and, below it, ONLY Claude Code particularities (e.g. orchestrator role, hooks, tool behavior).
4. Create GEMINI.md with @./AGENTS.md on the first line and, below it, ONLY Gemini/Antigravity particularities. Codex and Cursor read AGENTS.md natively, so they need no extra file.
5. Never duplicate content across files: whatever is shared lives only in AGENTS.md.
6. Validate: run or check every command you cite and confirm every cited path exists. Fix anything wrong.

Acceptance criteria:
- AGENTS.md at the root with all the sections above, with no generic or invented passages.
- CLAUDE.md and GEMINI.md with the correct import on the first line and no repeated rules.
- Every cited command and path was verified.
- At the end, list what was created and any command that could not be validated.`,
    },
    {
      id: 'rules-skills-agents',
      title: 'Create rules, skills and agents',
      description: 'Use it after AGENTS.md to turn conventions and recurring workflows into rules, skills and agents the AIs apply on their own.',
      prompt: `Based on AGENTS.md and the current code, create this project's RULES, SKILLS and AGENTS. Parallelize the work by artifact type (one agent for rules, one for skills, one for agents) and, at the end, review consistency across all of them.

Deliverables:
1. Rules in .claude/rules/<area>.md: one per project area (e.g. backend, frontend, database, tests, release). Short, imperative, verifiable rules; nothing that is already in AGENTS.md. If a rule only applies to certain files, say so in its header.
2. Skills in .claude/skills/<name>/SKILL.md, each with frontmatter containing name and description. The description must say WHEN to use the skill (a clear trigger), not just what it does. Create skills for the project's recurring workflows, for example:
   - start of a task / impact map (what to query and read before touching anything);
   - green suite (a "touched X -> run Y" matrix with the real commands);
   - release (version, notes and publishing checklist);
   - execution report (standard closing format with file:line and real test results).
   Adjust the list to what the project actually has.
3. Agents in .claude/agents/<name>.md, each with frontmatter containing name, description and tools. Create useful specialist roles, such as backend, frontend, reviewer and release, restricting tools to the minimum needed (the reviewer, for instance, only reads and runs verification commands).
4. Update the "When to use what" section of AGENTS.md, pointing to every rule, skill and agent created, with the situation that triggers each one.

Acceptance criteria:
- Every file has valid frontmatter and a description that says when to use it.
- No rule is duplicated across rules, skills and AGENTS.md.
- Every cited command exists and was verified.
- The "When to use what" table references all created items and no nonexistent ones.
- At the end, deliver a summary with the list of created files and the inconsistencies found and fixed during the review.`,
    },
    {
      id: 'setup-skills',
      title: 'Install the recommended skills',
      description: 'Use it to install and configure RTK, Ponytail and Graphify and record in AGENTS.md how the AIs should use them.',
      prompt: `Install and configure the 3 recommended skills and record the usage rules in AGENTS.md.

Skills:
- RTK (global): CLI proxy that filters the output of development commands. Repository: https://github.com/rtk-ai/rtk
- Ponytail (global): makes the agent write the minimum code needed. Repository: https://github.com/dietrichgebert/ponytail
- Graphify (this project): queryable knowledge graph of the code. Repository: https://github.com/safishamsi/graphify

Steps:
1. Check what is already installed (rtk --version, graphify --help, Claude Code plugins) and skip whatever exists.
2. RTK: install using the method that fits the system (macOS: brew install rtk; Linux/macOS/WSL: the official script from the README; Windows: winget install rtk-ai.rtk). Run rtk init -g to enable it globally in Claude Code and confirm with rtk gain that it is the right package (there is another package called rtk on crates.io). Tell the user the agent must be restarted.
3. Ponytail: install ONLY from DietrichGebert/ponytail (GitHub) or @dietrichgebert/ponytail (npm). In Claude Code, the commands are "/plugin marketplace add DietrichGebert/ponytail" and then "/plugin install ponytail@ponytail", run by the user as separate prompts. If any step requires an interactive slash command, write the exact step for the user to run.
4. Graphify: install the CLI (uv tool install graphifyy; the package has two "y" and the command is graphify; requires Python 3.11+), then run graphify install --project in the project folder. The graph itself is generated in the "Map the project" prompt.
5. Record in AGENTS.md, under "Rules" and "When to use what", exactly these usage rules:
   - RTK: use it on noisy commands (tests, git, listings, logs) to save tokens.
   - Graphify-First: before grep or reading whole files, query graphify query "<term>" and read only the indicated snippet.
   - Ponytail: when writing code, do the minimum necessary; before creating anything, check whether it already exists, whether the stdlib solves it, or whether a one-line change is enough.
6. Confirm graphify-out/ is NOT in .gitignore, so the team and every AI share the graph.

Acceptance criteria:
- Each tool has its installation verified by a check command.
- AGENTS.md contains the three usage rules, without duplicating existing content.
- Final list of what was installed, what already existed and what the user must do manually (restart the agent, run slash commands).`,
    },
    {
      id: 'map-project',
      title: 'Map the project (graph + architecture)',
      description: 'Use it right after installing Graphify, or when taking over an unfamiliar project, to get the graph and an architecture summary.',
      prompt: `Generate this project's knowledge graph with graphify and write an architecture summary.

Steps:
1. Confirm graphify is installed (graphify --help). If not, install it with uv tool install graphifyy and run graphify install --project.
2. Generate the graph for the project folder (in the assistant, /graphify .). This creates graphify-out/ with graph.json, GRAPH_REPORT.md and graph.html. Ignore dependency folders and build artifacts.
3. Read GRAPH_REPORT.md and use graphify query "<term>" to investigate the most connected nodes, WITHOUT blindly scanning files. Read code only at the indicated spots (file and line).
4. Write docs/arquitetura.md (or the equivalent the project already uses) with:
   - A short overview.
   - Core modules: each one's responsibility and what it connects to.
   - Main flows, end to end (e.g. request -> service -> database), citing file:line.
   - Risks: tight coupling, single points of failure, untested areas, dead or duplicated code.
   - How to keep the graph up to date (graphify update .).
5. Make sure graphify-out/ is versioned (not in .gitignore) and record the Graphify-First rule in AGENTS.md: query the graph before grep.

Acceptance criteria:
- graphify-out/ exists and graphify query returns real results from the project.
- docs/arquitetura.md cites real modules and flows, with verified file:line references.
- The risks section has concrete items, not generic ones.
- Nothing was invented: whatever could not be confirmed is marked as a hypothesis.`,
    },
    {
      id: 'living-docs',
      title: 'Living documentation audit',
      description: 'Use it periodically, or before a release, to find and fix mismatches between the documentation and the code.',
      prompt: `Run a living documentation audit: compare the documentation with the real code, list the mismatches and fix them.

Steps:
1. Inventory the documentation: README, AGENTS.md, CLAUDE.md, GEMINI.md, docs/, rules, skills and agents. If graphify-out/ exists, use graphify query to locate the matching code instead of scanning folders.
2. For each verifiable claim (command, path, function name, environment variable, port, version, flow, API contract), check it against the code and configuration files. Run the cited commands when it is safe.
3. Classify each mismatch: outdated (the code changed), incorrect (it was never true), missing (exists in code but is not documented) or obsolete (documents something that was removed).
4. Fix the documents. When in conflict, precedence is: real code > documentation > plans. Do not change the code to match the documentation unless the mismatch is clearly a bug; in that case, only report it.
5. Keep each piece of information in one place: if something is duplicated, keep the canonical version and point to it.
6. If a graph exists, run graphify update . when done.

Acceptance criteria:
- Final report with a table: document, passage, mismatch type, fix applied, evidence (file:line).
- No command or path cited in the documentation fails to exist.
- Items that need a human decision are listed separately, unchanged.`,
    },
  ],
  skills: [
    {
      id: 'rtk',
      name: 'RTK (Rust Token Killer)',
      scope: 'global',
      repoUrl: 'https://github.com/rtk-ai/rtk',
      summary: 'A CLI proxy that filters the output of development commands before it enters the AI context. Install it once and it works for every project.',
      benefits: [
        'The README states it reduces token consumption by 60-90% on common dev commands ("reduces LLM token consumption by 60-90% on common dev commands").',
        'Up to 90% less command output reaching the context, so sessions last longer before filling the window.',
        'Caveat from the README itself: 90% less output is not 90% less total cost, since command output is only part of what the AI consumes.',
        'Works transparently: the hook rewrites commands such as git, pytest and ls into their filtered version.',
      ],
      install: [
        { label: 'macOS/Linux (Homebrew)', command: 'brew install rtk' },
        { label: 'Linux/macOS/WSL (script)', command: 'curl -fsSL https://raw.githubusercontent.com/rtk-ai/rtk/refs/heads/master/install.sh | sh' },
        { label: 'Windows', command: 'winget install rtk-ai.rtk' },
        { label: 'Enable globally in Claude Code (restart the agent afterwards)', command: 'rtk init -g' },
        { label: 'Check you got the right package', command: 'rtk gain' },
      ],
      note: 'There is another package called "rtk" on crates.io. If rtk gain does not work, you installed the wrong one.',
    },
    {
      id: 'ponytail',
      name: 'Ponytail',
      scope: 'global',
      repoUrl: 'https://github.com/dietrichgebert/ponytail',
      summary: 'A prompt packaged as a skill/plugin that makes the agent write less code: "think like the laziest senior dev in the room". Before coding, it climbs a ladder of checks and only then writes the minimum.',
      benefits: [
        'The ladder: is it really needed? Does it already exist in the code? Does the stdlib or the platform solve it? Does an installed dependency or a 1-line change solve it? Only then does it write the minimum.',
        'It never cuts validation, error handling, security or accessibility.',
        'Risky logic gets 1 small test.',
        'Extra commands: /ponytail-review, /ponytail-audit and /ponytail-debt.',
        'Author benchmark (Ponytail 5, 39 tasks in Claude Code; NOT independently verified): about 53% less code, 41% less time, 26% less cost and 45% fewer tokens, with 98% of risky logic covered by a test (versus 68% without it).',
      ],
      install: [
        { label: 'Claude Code, step 1 (separate prompt)', command: '/plugin marketplace add DietrichGebert/ponytail' },
        { label: 'Claude Code, step 2 (separate prompt)', command: '/plugin install ponytail@ponytail' },
        { label: 'Codex, step 1', command: 'codex plugin marketplace add DietrichGebert/ponytail' },
        { label: 'Codex, step 2 (then open /hooks in Codex, trust the 2 hooks and start a new thread)', command: 'codex plugin add ponytail@ponytail' },
        { label: 'Other agents', command: 'Copy the repository AGENTS.md into your project or install skills/ponytail/SKILL.md as a skill' },
      ],
      note: 'Install only from DietrichGebert/ponytail (GitHub) or @dietrichgebert/ponytail (npm). The numbers above come from the author.',
    },
    {
      id: 'graphify',
      name: 'Graphify',
      scope: 'project',
      repoUrl: 'https://github.com/safishamsi/graphify',
      summary: 'Turns code, docs, SQL schemas, configs and PDFs into a queryable knowledge graph (graphify-out/: graph.json, GRAPH_REPORT.md, graph.html). Code is parsed with tree-sitter AST: deterministic, no LLM, and nothing leaves your machine (0 LLM credits to build the code graph).',
      benefits: [
        'Performance: the AI queries the graph instead of sweeping files with grep and whole-file reads, so it reads fewer tokens and does not redo blind exploration in every new session.',
        'Accuracy: answers come with exact file:line references, and the AI understands how modules relate instead of guessing from text.',
        'README benchmark: on ERPNext, 82.0% key-fact coverage versus 70.8% for the grep/read baseline; on LOCOMO, recall@10 of 0.497.',
        'The README does not cite a token-savings number, so we do not promise one.',
        'Shared: with graphify-out/ versioned, every AI and the whole team use the same map.',
      ],
      install: [
        { label: 'CLI (recommended; requires Python 3.11+; package has two "y")', command: 'uv tool install graphifyy' },
        { label: 'CLI (alternative)', command: 'pipx install graphifyy' },
        { label: 'Skill in the project (run in the project folder)', command: 'graphify install --project' },
        { label: 'Skill for Codex', command: 'graphify install --platform codex --project' },
        { label: 'Skill for Gemini', command: 'graphify install --platform gemini --project' },
        { label: 'Generate the graph (in the assistant; in Codex use $graphify .)', command: '/graphify .' },
        { label: 'Keep it up to date', command: 'graphify update .' },
        { label: 'Query', command: 'graphify query "<term>"' },
      ],
      note: 'Version the graphify-out/ folder (do not put it in .gitignore) so every AI and the team share the graph.',
    },
  ],
}

export const GUIDE: Record<GuideLang, GuideContent> = { 'pt-BR': PT, en: EN }
