# Geppetto — Visão Geral do Sistema

> **Versão de referência:** v0.9.1+  
> **Status:** Ativo / Estável  
> **Compatibilidade:** macOS (Apple Silicon / Intel) e Windows (10 / 11 64-bit)

---

## 1. O que é o Geppetto

O **Geppetto** é um sistema avançado de orquestração multi-agente de inteligência artificial projetado para decompor demandas de engenharia de software e pesquisa em tarefas estruturadas, distribuí-las entre múltiplos modelos e acompanhar sua execução em tempo real.

O produto é estruturado em duas camadas principais:

1. **Geppetto Desktop (`Geppetto.app` no macOS / `Geppetto.exe` no Windows):**
   Aplicação nativa e produto principal, integrando um backend FastAPI empacotado em Python com uma interface gráfica em React/TypeScript via `pywebview`. Cada IA (orquestrador ou agente) é executada em um **pseudo-terminal real** (PTY POSIX no macOS e ConPTY no Windows), permitindo interação completa, compatibilidade com ferramentas de terminal (TUIs), fluxos de permissão interativos e visualização em tempo real via `xterm.js`. Conta ainda com o **Palco Escritório 2D Futurista** (arte top-down 3/4 procedural no Habblaud Canvas 2D) para observabilidade visual dos agentes vivos.

2. **Motor CLI Legado (`core/`, `cli.py`, `daemon.py`):**
   Camada headless e de automação original baseada em Typer e FastAPI. Permite execução de planos via terminal com despacho orientado a eventos NDJSON, persistência SQLite de dois níveis e git worktrees automáticos por trilha.

---

## 2. Objetivos Centrais

O design do Geppetto foi guiado por três princípios fundamentais:

### 2.1 Custo Zero de Billing por Token (CLIs Locais Autenticados)
Diferente de frameworks que consomem APIs proprietárias cobradas por token (como OpenAI API, Anthropic Messages API ou Google GenAI SDK), o Geppetto opera **100% através de CLIs locais instalados no sistema operacional** (`claude`, `agy`, `codex`, `cursor`):
- Aproveita as assinaturas ativas já contratadas pelo usuário (*Claude Pro/Max*, *Google AI Pro/Ultra*, planos ChatGPT Plus/Team/Pro e Cursor).
- Elimina surpresas na fatura: a inferência ocorre dentro das cotas mensais de uso de cada assinatura.
- Conecta-se às sessões já logadas no sistema do usuário, sem necessidade de cadastrar chaves de API pagas.

### 2.2 Isolamento e Paralelismo com Git Worktrees
Para permitir que múltiplos agentes editem código simultaneamente sem gerar condições de corrida na árvore de trabalho do repositório:
- Agentes que alteram código podem rodar com `isolate: true`, criando um `git worktree` em diretório isolado dentro do projeto (`.geppetto/worktrees/`).
- Cada trilha de trabalho é commitada atomicamente ao concluir.
- Conflitos de mesclagem são detectados programaticamente sem corromper o branch principal do usuário.

### 2.3 Visibilidade e Controle em Tempo Real
- **Terminais Reais:** O usuário enxerga a interface original do CLI de cada modelo, com saída colorida, spinners, diálogos de confirmação e a possibilidade de intervir manualmente a qualquer momento.
- **Detecção Inteligente:** O sistema monitora o ciclo de vida do processo, detecta silêncio e pedidos de entrada (`screen_input.py` / `screen_text.py`) e notifica o usuário caso seja necessária aprovação manual.
- **Observabilidade Visual:** O Palco Escritório 2D reflete os agentes trabalhando em tempo real em suas baias e salas de reunião holográficas.

---

## 3. Stack Tecnológica Real

| Componente | Tecnologias Utilizadas | Papel no Sistema |
|---|---|---|
| **Backend Desktop** | Python 3.12+ (3.14 para builds de release), FastAPI, Uvicorn, asyncio | Gerenciador de processos, rotas HTTP/WS, servidor MCP, verificação de licença e segurança local. |
| **Janela Nativa** | `pywebview` (WKWebView no macOS, WebView2 no Windows) | Exibição da interface gráfica como aplicativo desktop desacoplado de navegadores externos. |
| **Terminais Virtuais** | `ptyprocess` (POSIX macOS/Linux), ConPTY (Windows), `geppetto_app/proc.py` | Emulação nativa de PTY para rodar subprocessos interativos sem piscar janelas de console. |
| **Frontend UI** | React 19, TypeScript, Vite, `xterm.js`, CSS Custom Properties | Terminal interativo, grids de painéis dinâmicos, modais de configuração e telemetria de consumo. |
| **Escritório 2D** | HTML5 Canvas, Habblaud Engine (`ui/src/vendor/habblaud/`), A* Pathfinding | Visualização top-down 3/4 (Habblaud Canvas 2D) dos agentes em pixel art com temas Futuro, Cyberpunk e Academia. |
| **Persistência** | SQLite 3 (modo WAL), JSON em `~/.geppetto/` | Armazenamento de workspaces, configurações, histórico de agentes e ledger de consumo de tokens. |
| **Criptografia** | `cryptography` (Ed25519, SHA256) | Verificação offline de tokens de licenciamento comercial (`GEP1`) e respostas de atualização (`GEPR1`). |
| **Motor Legado** | Python Typer, Rich, Git Worktrees | Execução CLI pura em lote com despacho em grafo acíclico dirigido (DAG). |

---

## 4. Mapa da Documentação

A pasta `docs/` reúne a documentação viva e canônica do projeto. Abaixo está o índice estruturado dos manuais e especificações técnicas:

| Documento | Assunto e Conteúdo Principal |
|---|---|
| [**`docs/1-visao-geral.md`**](1-visao-geral.md) | **(Este documento)** Visão geral do produto desktop e CLI, objetivos de custo zero, stack real e mapa da documentação. |
| [**`docs/2-arquitetura.md`**](2-arquitetura.md) | **Arquitetura Geral do Sistema:** Backend FastAPI, pywebview, PTYs nativos, ocultação de console no Windows (`proc.py`), persistência em `~/.geppetto/`, worktrees git e tokens locais de segurança. |
| [**`docs/3-orquestracao-e-execucao.md`**](3-orquestracao-e-execucao.md) | **Protocolo de Orquestração e Execução:** Servidor MCP `geppetto-helper` (6 ferramentas), hooks HTTP, contrato "negar e relatar", resolução de `effort`/`reasoning`, cota inteligente e sugestões de agentes. |
| [**`docs/4-interface-e-escritorio.md`**](4-interface-e-escritorio.md) | **Interface do Usuário e Palco 2D:** Frontend React, streaming xterm.js via WebSocket, sistema de zoom (`50-200%`), tokens CSS, temas e Escritório 2D Habblaud multi-workspace. |
| [**`docs/5-licenciamento-e-updates.md`**](5-licenciamento-e-updates.md) | **Licenciamento Comercial e Atualizações:** Assinaturas Ed25519 offline, Machine ID (`GEP-XXXX`), `LicenseGate`, `/v1/updates/latest` e guias de segurança corporativa. |
| [**`docs/6-progresso.md`**](6-progresso.md) | **Progresso e Histórico Vivo:** Registro cronológico de entregas e releases (v0.8.4 → v0.9.1) e guia para registro padronizado de novas entregas. |
| **`docs/RELEASE.md`** (interno) | **Manual de Release e Deploy:** Checklist obrigatório do fluxo "subir na main = publicar release", versionamento nos 4 pontos e geração de instaladores DMG e EXE. |
| [**`docs/SKILLS-AGENTS.md`**](SKILLS-AGENTS.md) | **Catálogo de Skills, Regras e Agentes:** Índice de especializações para IAs e desenvolvedores, regras de área (`.claude/rules/`) e fluxo por demanda. |

### Documentações Complementares Especializadas

Os itens marcados como *interno* ficam só no repositório de desenvolvimento, fora do código público.

- `docs/ASSINATURA.md` (interno): Guias para assinatura de código no Windows (Azure Trusted Signing, tokens HSM e certificados PFX).
- `docs/LICENCIAMENTO-API.md` (interno): Especificação completa do contrato HTTP entre o Geppetto Desktop e o backend de licenciamento.
- `docs/EDR.md` (interno) e `docs/FALSO-POSITIVO.md` (interno): Conformidade com antivírus corporativos e homologação de telemetria.
- [`docs/MIGRATION.md`](MIGRATION.md), [`docs/FINDINGS.md`](FINDINGS.md) e [`docs/PROMPTS.md`](PROMPTS.md): Registros históricos de transição do motor de eventos e testes empíricos de ambiente.
