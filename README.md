# Geppetto CLI 🪵🤖

> **Orquestrador multi-agente de IA em CLI local com planejamento em DAG, execução paralela e custo zero de billing por token.**

O **Geppetto CLI** é um sistema de orquestração autônoma de tarefas onde um modelo orquestrador (por padrão, **Claude Opus 5.6**) decompõe demandas complexas em um Grafo Acíclico Dirigido (DAG) de subtarefas, distribuindo a execução entre agentes especializados (como **Claude Sonnet 5.6** e **Google Gemini 4**).

Diferente de frameworks tradicionais que consomem APIs pagas por token (Anthropic Messages API / Google GenAI SDK), o Geppetto CLI roda **100% através de CLIs locais em modo headless** (`claude -p` e `agy -p`), utilizando as sessões autenticadas das suas assinaturas já contratadas (*Claude Pro/Max* e *Google AI Pro/Ultra*).

---

## 📸 Telas

| Início | Orquestração |
|---|---|
| ![Tela inicial do Geppetto](docs/imagens/01-inicio.png) | ![Orquestrador e agentes trabalhando](docs/imagens/02-orquestracao.png) |
| **Escritório** | **Papéis** |
| ![Palco Escritório 2D](docs/imagens/03-escritorio.png) | ![Configuração de papéis](docs/imagens/04-papeis.png) |

---

## 🖥️ Geppetto Desktop (aplicativo executável)

O modo principal de uso é o aplicativo desktop (`Geppetto.app` no macOS e `Geppetto.exe` no Windows): uma janela nativa (não é página no navegador) onde **cada IA roda o seu CLI de verdade**, num terminal próprio (PTY POSIX no macOS e ConPTY no Windows, com xterm.js na interface): a TUI completa do Claude Code, do Antigravity CLI (`agy`), do Codex e outros, com cores, diálogos de permissão e possibilidade de digitar em qualquer painel.

- **IAs instaladas configuráveis** (Configurações → *IAs instaladas*): detecta `claude`, `agy`,
  `gemini`, `cursor-agent`/`agent` e `codex` no PATH, e aceita outros CLIs interativos pelo adaptador genérico.
- **Papéis e Catálogo** (Configurações → *Papéis*): você define quais perfis (IA + modelo) são
  **orquestradores** e quais são **agentes**. O catálogo cobre os modelos atuais: Claude Opus 5.6, Sonnet 5.6, Haiku 5.5 e Fable 5.2; Gemini 4 Carbon, Neon e Hydrogen e Gemini Helium; GPT-6.3 Astra, 6.2 Sol, 6.1 Terra e 6 Luna.
- **Multissessões e Workspaces**: cada *workspace* é uma sessão de trabalho (um orquestrador numa pasta), e
  vários podem ficar abertos em abas ao mesmo tempo. O botão **+ Sessão** abre mais CLIs avulsos no
  mesmo workspace.
- **Orquestrador que delega com MCP**: o orquestrador é um CLI interativo com o servidor MCP `geppetto`
  (`list_executors`, `spawn_agents`, `wait_agents`, `list_agents`, `send_to_agent`, `stop_agent`). Quando
  ele delega, cada subagente abre automaticamente num painel novo, e o grid se reorganiza dinamicamente.
- **Palco Escritório 2D Pixel Art Futurista** (opcional, Configurações → Automação e avisos → Palco):
  escritório em Canvas 2D isométrico 2:1 estilo Habbo Hotel na lateral, onde os agentes vivos aparecem trabalhando com sprites streetwear animados, skyline com carros voadores, mesa holográfica 3D do DAG, estações duplas que escalam de 4 a 12 agentes, pathfinding A* entre as baias e o Hall de apresentação ao orquestrador, overlay HUD nítido e modal expandido com inspetor.
- **Sem licença e sem servidor próprio**: o app abre direto e não chama a API da empresa. O aviso de versão nova vem do GitHub, com link para baixar manualmente. O código de licenciamento continua no repositório, desligado (veja [Usar como base / contribuir](#-usar-como-base--contribuir)).
- **Remote Control (`RC`) do Claude Code**: switch "RC" no topo do painel do orquestrador Claude e tag na barra lateral, com sincronização bidirecional do rodapé `/rc` e religamento automático.
- **Controle de Zoom**: atalhos **Ctrl/Cmd +**, **Ctrl/Cmd −** e **Ctrl/Cmd 0** (escala de 50% a 200%), persistido e com aviso rápido via `ZoomToast`.
- **Usage na tela**: a barra superior mostra o uso das janelas de 5h e 7d da assinatura Claude e o
  custo do dia; cada painel mostra o custo e o contexto usado daquela sessão.

## 🚀 Como rodar o Geppetto Desktop

### Instalar no Windows

Baixe o arquivo `Geppetto-Setup-<versão>.exe` na página de
[Releases](https://github.com/Lens-Tech-BR/geppetto-releases/releases/latest), execute-o e siga o
assistente. Não é necessário baixar o código-fonte, Python ou Node.js. Depois, abra o Geppetto pelo
Menu Iniciar, instale e autentique os CLIs das IAs que deseja usar e configure-os em
**Configurações → IAs instaladas**.

### Instalação no macOS

**Pelo código-fonte** (Python 3.12+, com 3.14 recomendado; Node/npm; git):

```bash
git clone https://github.com/Lens-Tech-BR/geppetto-releases.git && cd geppetto-releases
./packaging/install-macos.sh
open -a Geppetto
```

O script cria o `.venv`, instala as dependências, compila a interface, gera o `Geppetto.app` e o
copia para `/Applications` (ou `~/Applications`, sem permissão de escrita).

**Pelo `.dmg` do release**: baixe `Geppetto-<versão>-macos-<arch>.dmg` na página de
[Releases](https://github.com/Lens-Tech-BR/geppetto-releases/releases/latest), abra-o e arraste o
Geppetto para Applications na janela do instalador. O app **não é assinado por um desenvolvedor Apple nem notarizado**
(só tem assinatura ad-hoc), então o Gatekeeper bloqueia a primeira abertura; libere com:

```bash
xattr -dr com.apple.quarantine /Applications/Geppetto.app
```

O estado fica em `~/.geppetto` (ou `%USERPROFILE%\.geppetto` no Windows). Os CLIs de IA
(`claude`, `agy`, ...) são instalados e autenticados à parte.

### 1. Pré-requisitos

| O quê | Versão | Para quê |
|---|---|---|
| Windows | 10 ou 11 | o app usa ConPTY (terminais) e WebView2 (janela), que já vêm no Windows 11 |
| Python | 3.12+; **3.14** para gerar o instalador (`.python-version`) | backend do app |
| Node.js | 20.19+ ou 22.12+ | compilar a interface (`ui/`) |
| Git | qualquer recente | worktrees dos subagentes com `isolate: true` |
| [Claude Code](https://code.claude.com) (`claude`) | instalado e **logado** (Pro/Max) | orquestrador e agentes Claude (opcional) |
| [Codex CLI](https://github.com/openai/codex) (`codex`) | instalado e **logado** | orquestrador e agentes Codex (opcional) |
| Antigravity CLI (`agy`) | instalado e **logado** (Google AI Pro/Ultra) | agente Gemini (opcional) |

Confira que os CLIs abrem e estão autenticados antes de usar o app:

```bash
claude --version
agy --version
```

Se algum CLI pedir login, faça o login uma vez direto no terminal (`claude`, depois `agy`). O app usa
a mesma sessão autenticada, sem chave de API.

> O app encontra CLIs instalados mesmo depois de aberto (ele lê o PATH atual do registro do
> Windows), então não é preciso reiniciar o Windows após instalar um CLI.

### 2. Instalar (a partir do código-fonte)

```bash
git clone https://github.com/Lens-Tech-BR/geppetto-releases.git
cd geppetto-releases

python -m venv .venv
.venv\Scripts\activate

pip install -r requirements.txt

cd ui
npm install
npm run build
cd ..
```

### 3. Rodar

**Opção A: pelo código-fonte** (com o `.venv` ativo, na raiz do repositório):

```bash
python -m geppetto_app
```

**Opção B: gerar e usar o executável:**

```bash
python packaging/build.py
```

O `build.py` compila a interface e empacota tudo em `dist\Geppetto\`. Depois, abra:

```bash
dist\Geppetto\Geppetto.exe
```

A pasta `dist\Geppetto\` é o app inteiro: `Geppetto.exe` (a janela), `geppetto-helper.exe`
(chamado pelos CLIs para o MCP e o statusLine) e `_internal\`. Para usar em outro lugar, copie a
pasta inteira, não só o `.exe`. **Feche o app antes de rodar o build de novo**, porque o Windows não
deixa substituir um `.exe` aberto.

### Instalador para Windows

Para gerar o instalador, instale o [Inno Setup 6](https://jrsoftware.org/isdl.php) na máquina
de desenvolvimento e execute na raiz do projeto:

```powershell
.\.venv\Scripts\python.exe packaging\build.py --installer
```

O instalador será criado em `dist\Geppetto-Setup-<versão>.exe`. Para instalar em outra máquina,
execute esse arquivo e escolha se deseja criar um atalho na Área de Trabalho. O instalador cria
automaticamente um atalho no Menu Iniciar e aparece em **Aplicativos instalados** para
desinstalação. Para atualizar, execute o novo instalador com o Geppetto fechado e mantenha a
mesma pasta de instalação.

Python e Node.js são necessários apenas para gerar o instalador. Quem usa o instalador precisa do
WebView2 Runtime e dos CLIs de IA desejados, instalados e autenticados separadamente. Se o WebView2
não estiver presente, instale o
[Runtime oficial da Microsoft](https://developer.microsoft.com/microsoft-edge/webview2/).
Atualizações e desinstalação preservam `%USERPROFILE%\.geppetto\`, com as configurações e sessões
de cada usuário.

**Instalação por usuário ou por máquina.** Por padrão o instalador é por usuário
(`%LOCALAPPDATA%\Programs\Geppetto`, sem administrador). A janela do instalador oferece também a
instalação para todos os usuários (Program Files, pede administrador); no modo silencioso use
`Geppetto-Setup-<versão>.exe /VERYSILENT /CURRENTUSER` ou `/ALLUSERS`.

#### Como o build é feito

- **Python 3.14** (arquivo `.python-version`; a CI usa o mesmo). `build.py` avisa se o Python em
  execução for outro.
- **Inno Setup 6 ou mais novo**: o `build.py` procura o `ISCC.exe` no PATH, em
  `%LOCALAPPDATA%\Programs`, em Program Files (x86) e em Program Files.
- Depois do PyInstaller o `build.py` **valida o bundle** e falha se faltar algo: sem
  `winpty-agent.exe` (só serve ao backend WinPTY, que o app não usa), com `winpty.dll`, `conpty.dll`
  e `OpenConsole.exe`, e com ícone e recurso de versão nos dois `.exe`. UPX fica desligado.
- Os metadados (editor, URL, copyright, descrições) vivem num ponto único: `packaging/metadata.py`.
  O ícone (`packaging/geppetto.ico`) é versionado e gerado por `packaging/make_icon.py` (precisa de
  Pillow, só para regerá-lo; não está no `requirements.txt`).
- **Bootloader:** o bootloader pré-compilado do PyInstaller é igual para todo mundo e cai em listas
  de reputação de antivírus/EDR. `python packaging/build_bootloader.py` o recompila (mesma versão do
  PyInstaller instalada, MSVC) e mostra o SHA-256 antes e depois. Requer o *Visual Studio Build
  Tools* com C++; sem compilador sai com erro claro sem alterar nada. A CI roda esse passo antes do
  build.
- Ao final o `build.py` grava e imprime `dist\SHA256SUMS.txt` (Setup, `Geppetto.exe`,
  `geppetto-helper.exe`) e diz `ASSINADO` ou `NÃO ASSINADO`. A Release publica o
  `SHA256SUMS.txt` junto do Setup.

#### Assinatura Authenticode (opcional)

Sem configuração o build segue **sem assinar** e avisa. Para assinar, defina `GEPPETTO_SIGN_MODE`
(`azure`, `store` ou `pfx`); com modo definido e variável obrigatória faltando o build falha antes
de compilar. A assinatura cobre **todo** `.exe`/`.dll`/`.pyd` do bundle sem assinatura embutida
(inclusive as DLLs de terceiros e as x86) com o mesmo certificado, mais o Setup e o desinstalador;
o que já vem assinado pela Microsoft/PSF fica intacto. Cada arquivo recebe carimbo de tempo e a
assinatura é verificada ao final.

| Variável | Uso |
|---|---|
| `GEPPETTO_SIGN_MODE` | `azure` \| `store` \| `pfx` (vazio = não assina) |
| `GEPPETTO_SIGN_TIMESTAMP_URL` | opcional (azure: `timestamp.acs.microsoft.com`; demais: `timestamp.digicert.com`) |
| `GEPPETTO_SIGNTOOL` | opcional: caminho do `signtool.exe` (senão PATH e Windows Kits) |
| `GEPPETTO_SIGN_ALLOW_UNTRUSTED` | `1` só em teste com certificado autoassinado (status ≠ Valid vira aviso) |
| azure | `GEPPETTO_SIGN_AZURE_DLIB`, `_ENDPOINT`, `_ACCOUNT`, `_PROFILE`; credenciais padrão do Azure |
| store | `GEPPETTO_SIGN_CERT_SHA1`, opcionais `GEPPETTO_SIGN_CERT_STORE` (My) e `GEPPETTO_SIGN_CERT_MACHINE=1` (token físico, HSM em nuvem) |
| pfx | `GEPPETTO_SIGN_PFX`, `GEPPETTO_SIGN_PFX_PASSWORD` (testes/legado) |

`python
packaging/signing.py status <pasta|arquivo>` lista a assinatura de cada PE.

Os instaladores publicados em [Releases](https://github.com/Lens-Tech-BR/geppetto-releases/releases) são gerados
pelo workflow de release do repositório de desenvolvimento, que não faz parte deste código público.

### 4. Primeiro uso

1. **Configurações → IAs instaladas.** Clique em **Detectar instaladas**. Cada IA mostra ✓ com o
   caminho e a versão encontrados. Adicione as IAs que deseja usar nesta máquina.
2. **Configurações → Papéis.** Configure os **orquestradores** e **agentes** para as IAs
   instaladas. A descrição de cada agente é o que
   o orquestrador lê para decidir a quem delegar. Claude oferece **Effort** (`--effort`) e Codex
   oferece **Reasoning** (`--reasoning`, quando disponível; senão `-c model_reasoning_effort`).
   Os níveis disponíveis dependem do modelo e CLI; **Padrão** preserva a escolha do Codex.
   O orquestrador Codex recebe seu papel por instruções, sem exibi-lo como mensagem inicial. Salve.
3. **Novo projeto.** Escolha a pasta e o orquestrador. O CLI dele abre no terminal à esquerda.
   Para iniciar outra conversa na mesma pasta, use **Nova sessão** ao lado do projeto na lateral.
4. **Pasta nova?** O Claude pergunta se você confia na pasta, e a opção pré-selecionada é "No,
   exit". Use ↓ e Enter no próprio painel para escolher "Yes, I trust this folder". O agy faz a
   mesma pergunta na primeira vez que um subagente dele abrir ali.
5. **Passe a demanda.** Digite diretamente no terminal do orquestrador. Quando ele delegar, os subagentes abrem em painéis
   à direita, e você acompanha e pode digitar em qualquer um.
6. **Painel com "precisa de você"** (borda amarela, "!" na aba): o CLI está parado esperando uma
   resposta sua, como confiança na pasta ou permissão para um comando. Responda no painel.

O usage fica no canto superior direito (janelas de 5h e 7d da assinatura Claude e custo do dia);
clique para ver o detalhe. Cada painel Claude mostra o custo e o contexto daquela sessão.

Os workspaces abertos voltam na próxima vez que você abrir o app, com o orquestrador retomando a
conversa anterior.

### 5. Onde ficam os dados

Tudo fica em `%USERPROFILE%\.geppetto\`:

| Arquivo | Conteúdo |
|---|---|
| `app.json` | IAs, papéis e opções gerais (o que você edita em Configurações) |
| `workspaces.json` | workspaces reabertos na próxima execução |
| `usage-ledger.json` | custo acumulado por dia |
| `sessions\<agente>\` | `settings.json`/`mcp.json` gerados para cada CLI e o `task.md` de cada tarefa |
| `app.log` | log do app |
| `runtime.json` | porta e token do app em execução (reescrito a cada abertura) |

Para voltar à configuração padrão, feche o app e apague o `app.json`.

### 6. Problemas comuns

| Sintoma | Causa e solução |
|---|---|
| IA aparece como "não encontrado no PATH" | Confira `claude --version` num terminal novo. Se o CLI estiver fora do PATH, informe o caminho completo do executável no campo *Comando* (ex.: `C:\Users\voce\.local\bin\claude.exe`). |
| Orquestrador fecha logo ao abrir | Veja a última linha do painel. Normalmente é falta de login (rode `claude` num terminal e faça login) ou "No, exit" escolhido na pergunta de confiança. Use **Reiniciar orquestrador**. |
| Subagente parado sem avançar | Procure o chip "precisa de você": ele está esperando uma permissão no próprio painel. |
| O agy pede confirmação a cada comando | É o `--mode accept-edits`, que aprova edições mas não comandos de shell. Ajuste os argumentos da IA em Configurações. `--dangerously-skip-permissions` elimina as perguntas, mas só use em pastas descartáveis. |
| "Interface não compilada" na janela | Faltou `npm run build` em `ui/` (o `packaging/build.py` já faz isso). |
| Build falha com acesso negado em `dist\` | O `Geppetto.exe` está aberto. Feche e rode de novo. |

Para investigar, veja `%USERPROFILE%\.geppetto\app.log`. `python -m geppetto_app --debug` abre a
janela com DevTools, e `--headless` sobe só o backend, sem janela.

### Desenvolvimento

```bash
cd ui
npm run dev
```

Em outro terminal, na raiz do repositório:

```bash
python -m geppetto_app --ui-url http://localhost:5173
```

A janela carrega a interface do Vite com recarregamento automático. Para os testes do app (inclui
um ponta a ponta com ConPTY real e um CLI simulado, sem gastar cota):

```bash
python -m pytest tests/test_desktop_app.py -q
```

### Como o app sabe o que cada CLI está fazendo

| Sinal | Claude Code | CLI genérico (agy, Gemini CLI…) |
|---|---|---|
| CLI pronto | primeira atualização do `statusLine` | primeira saída no terminal |
| Terminou o turno + resultado | hook `Stop` → `last_assistant_message` | N segundos sem saída (ajustável em Geral) → resposta extraída da tela |
| Voltou a trabalhar | hook `UserPromptSubmit` | Enter digitado no painel |
| Esperando você | pergunta detectada na tela | pergunta detectada na tela |
| Usage | `statusLine` → `geppetto-helper statusline` | indisponível |

Os hooks e o statusLine são injetados por agente via `--settings`, e o seu `~/.claude/settings.json`
não é alterado. A resposta de um CLI genérico é o texto depois da última linha de ferramenta
(`● Read(...)`) ou de raciocínio (`▸ Thought`) e antes do rodapé. O backend ouve só em
`127.0.0.1`, numa porta efêmera, com token novo a cada execução.

Um CLI que está esperando você nunca conta como concluído. Claude Code e agy perguntam **uma vez
por pasta** se você confia nela. Com `isolate: true`, cada subagente roda num worktree novo e a
pergunta se repete.

---

## 🧱 Usar como base / contribuir

**Rodar do código-fonte** (macOS/Linux; no Windows, use os comandos de [Instalar](#2-instalar-a-partir-do-código-fonte)):

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt ruff
(cd ui && npm ci && npm run build)
python -m geppetto_app
```

Para não misturar com as suas configurações reais, aponte `GEPPETTO_HOME` para uma pasta de teste
(ex.: `GEPPETTO_HOME=/tmp/geppetto-dev python -m geppetto_app`).

**Antes de abrir um pull request:**

```bash
python -m pytest tests -q
python -m ruff check geppetto_app tests
node --test ui/tests/*.test.*
```

**Onde ficam as coisas:**

| Caminho | O que é |
|---|---|
| `geppetto_app/` | backend do app: servidor local, terminais, sessões, MCP do orquestrador, catálogo de modelos |
| `ui/src/` | interface (React, TypeScript, xterm.js e o Palco 2D) |
| `core/`, `cli.py` | motor em linha de comando (legado) |
| `tests/`, `ui/tests/` | testes Python e Node |
| `packaging/` | geração do `.app`, do `.exe` e dos instaladores |
| `docs/` | documentação; comece por [`docs/1-visao-geral.md`](docs/1-visao-geral.md) |
| [`.agents/AGENTS.md`](.agents/AGENTS.md) | regras do projeto, para pessoas e para agentes de IA |

**Como religar a API:** licença, updates assinados e envio de relatórios dependem de um servidor e vêm
desligados. Para religar os três, troque `REMOTE_API_ENABLED` para `True` em `geppetto_app/features.py` e
ajuste o teste do valor padrão em `tests/test_open_mode.py`. Para usar um servidor seu, troque também
`API_BASE` e as chaves públicas (`LICENSE_KEYS` e `RESPONSE_KEYS`) em `geppetto_app/licensing.py`. O que o app
espera do servidor está descrito em [docs/5-licenciamento-e-updates.md](docs/5-licenciamento-e-updates.md) e no próprio
código (`licensing.py`, `update.py`, `bugreport.py`).

O aviso de versão nova olha os releases do repositório definido em `geppetto_app/update.py` (`GITHUB_LATEST`,
`GITHUB_LIST` e `GITHUB_RELEASES`). Num fork, aponte para o seu.

---

## 🎯 Principais Características (motor em linha de comando)

- **Planejamento em DAG Real:** O Claude Opus decompõe qualquer demanda em tarefas interdependentes (`depends_on`) em formato JSON estrito, permitindo paralelismo onde não há dependência e ordem estrita onde há.
- **Especialização por Agente:**
  - `sonnet`: Engenharia de software, geração, refatoração e revisão de código, arquitetura técnica.
  - `gemini`: Pesquisa abrangente, síntese de documentação, dados e contexto geral.
- **Sessões Isoladas por Tarefa:** Cada execução roda em um subprocesso novo e sem histórico compartilhado. O agente recebe estritamente a sua instrução e as saídas das dependências imediatas, evitando contaminação de contexto e loops de alucinação.
- **Tolerância a Falhas e Bloqueio Transitivo:** Se uma tarefa falha, suas dependentes diretas e indiretas são marcadas como `blocked` no banco e não são disparadas.
- **Persistência Local em SQLite:** Cada run possui seu próprio banco `runs/<run_id>/state.sqlite`, sem necessidade de infraestrutura pesada (Redis/Postgres/Celery).
- **Relatórios Consolidados:** Ao fim de cada execução, todos os resultados, prompts e status são compilados em um relatório final em `runs/<run_id>/result.md`.

---

## 🏗️ Arquitetura do Sistema

```
geppetto-cli/
├── cli.py                 # Entrypoint Typer — comando: python cli.py run "<demanda>"
├── core/
│   ├── planner.py          # Chama Opus via Claude CLI, decompõe demanda em DAG (JSON)
│   ├── scheduler.py        # Loop assíncrono: dispara tarefas prontas, trata falhas e bloqueios
│   ├── state.py            # Persistência SQLite local usando biblioteca padrão (sem ORM)
│   └── sessions/
│       ├── base.py         # Contrato abstrato para subprocessos de CLI headless
│       ├── sonnet.py        # Sessão isolada via Claude CLI (`claude -p`)
│       └── gemini.py        # Sessão isolada via Antigravity CLI (`agy -p`)
├── config.yaml              # Executáveis, modelos padrão, timeouts e limites de concorrência
├── requirements.txt         # Dependências mínimas de CLI e formatação
└── runs/                    # Diretório gerado em runtime
    └── <run_id>/
        ├── plan.json        # DAG gerado pelo planejador
        ├── state.sqlite     # Estado transacional de cada tarefa
        └── result.md        # Relatório final consolidado
```

### Fluxo de Execução

```mermaid
graph TD
    CLI["Entrada via CLI (python cli.py run)"] --> PLANNER["Planejador (Claude Opus via claude -p)"]
    PLANNER --> DAG["Gera DAG em plan.json"]
    DAG --> STATE["Persiste tarefas no SQLite como 'pending'"]
    STATE --> SCHEDULER["Scheduler Assíncrono"]
    
    subgraph Execução Concorrente
        SCHEDULER -->|Sem dependências / Pronta| S1["Claude Sonnet (claude -p)"]
        SCHEDULER -->|Sem dependências / Pronta| S2["Google Gemini (agy -p)"]
    end
    
    S1 -->|Status: done| UPDATE1["Atualiza SQLite"]
    S2 -->|Status: done| UPDATE2["Atualiza SQLite"]
    
    UPDATE1 --> NEXT["Libera tarefas subsequentes"]
    UPDATE2 --> NEXT
    
    NEXT --> REPORT["Compila runs/<run_id>/result.md"]
```

---

## 🧰 Motor em linha de comando (legado)

O modo abaixo roda o planner headless antigo, sem interface. Para o app, veja [Como rodar o Geppetto Desktop](#-como-rodar-o-geppetto-desktop).

### Pré-requisitos
- **Python 3.12+** (testado até Python 3.14)
- **Claude CLI (`claude`)** instalado e autenticado na máquina com Claude Pro/Max
- **Antigravity CLI (`agy`)** instalado e autenticado na máquina com Google AI Pro/Ultra

### Instalação
As mesmas dependências do app (seção acima):

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

---

## 💻 Como Usar

Para disparar uma execução completa a partir de uma demanda em linguagem natural:

```bash
python cli.py run "Construa uma API REST em FastAPI com autenticação JWT e documente os endpoints"
```

### O que acontece durante a execução:
1. O terminal exibe a tabela com as tarefas planejadas pelo Opus, seus agentes atribuídos e dependências.
2. O Scheduler dispara tarefas concorrentes respeitando o limite de `max_parallel_tasks`.
3. O status de cada tarefa (`RUNNING`, `DONE`, `FAILED`, `BLOCKED`) é atualizado em tempo real.
4. Ao concluir, o caminho do relatório consolidado (`runs/<run_id>/result.md`) e do banco SQLite é exibido.

---

## ⚙️ Configuração (`config.yaml`)

O arquivo [`config.yaml`](config.yaml) centraliza o comportamento dos agentes e da concorrência:

```yaml
# Executáveis locais
commands:
  claude: "claude"
  agy: "agy"

# Modelos padrão por papel
models:
  orchestrator:
    cli: "claude"
    model: "opus"       # ou identificador específico, ex: claude-opus-5-6

  sonnet:
    cli: "claude"
    model: "sonnet"     # ou identificador específico, ex: claude-sonnet-5-6

  gemini:
    cli: "agy"
    model: "default"    # usa o modelo padrão autenticado no agy

# Limites de Execução
execution:
  max_parallel_tasks: 2       # Evita concorrência excessiva e throttling de cotas
  task_timeout_seconds: 300   # Timeout por subprocesso individual

paths:
  runs_dir: "runs"
```

---

## 🧪 Testes

```bash
python -m pytest tests -q
```

`tests/test_desktop_app.py` cobre o app desktop, `tests/test_packaging.py` o empacotamento e a
assinatura, e os demais arquivos o motor CLI legado. No Python 3.14 todos passam
(inclusive `test_integration.py`, `test_scheduler_dispatch.py` e `test_daemon_ws.py`).

---

## 🗺️ Roadmap e Próximos Passos

Para detalhes sobre as ondas de desenvolvimento e especificações técnicas, consulte:
- 📊 **[Dashboard do Projeto (Versão HTML)](docs/dashboard.html)** · **[Versão Markdown](docs/DASHBOARD.md)**
- 📋 **[Plano de Migração Técnica](docs/MIGRATION.md)**
- ⚡ **[Prompts e Estrutura de Ondas](docs/PROMPTS.md)**
- 🏛️ **[Documentação de Arquitetura](PROJECT.md)**

---

## 🕸️ Grafo de Arquitetura (`graphify-out/`)

As regras do projeto pedem consulta ao grafo do [`graphify`](.agents/AGENTS.md) antes de explorar o código. O grafo
gerado (`graphify-out/`) não vai no repositório público; gere o seu com `graphify update .`.

---

## 📄 Licença

O Geppetto é distribuído sob a [licença MIT](LICENSE).

A arte do escritório 2D vem do Habblaud, também MIT, (c) 2026 Márcio Junior:
[`ui/src/vendor/habblaud/LICENSE`](ui/src/vendor/habblaud/LICENSE).
