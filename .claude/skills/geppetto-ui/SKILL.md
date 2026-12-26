---
name: geppetto-ui
description: Convenções e padrões de desenvolvimento da interface do Geppetto Desktop (React, TypeScript, Vite e xterm.js). Use para editar componentes, temas, estilos, integração com ConPTY e identidade visual dos CLIs.
---

# Convenções da Interface (Geppetto UI)

Diretrizes de arquitetura, estilos e componentes para a interface gráfica do Geppetto Desktop localizada no diretório `ui/`.

## 1. Arquitetura da Interface

A interface é uma aplicação React + TypeScript montada pelo Vite:
- **Execução**: É embutida no aplicativo desktop (`Geppetto.app` no macOS via WKWebView / `Geppetto.exe` no Windows via WebView2) e servida pelo backend FastAPI local (`geppetto_app/server.py`).
- **Comunicação em tempo real**: O arquivo `ui/src/store.ts` mantém uma conexão única via WebSocket multiplexado (`/ws`).
- **Terminais PTY sem sobrecarga no React**: A saída bruta dos terminais (PTY POSIX no macOS e ConPTY no Windows) flui via eventos de WebSocket (`out`) diretamente para as instâncias do xterm.js em `TerminalView.tsx`, sem passar pelo estado do React, evitando re-renderizações e mantendo alta performance.

## 2. Tokens de Design (`ui/src/styles.css`)

Utilize sempre as variáveis CSS declaradas na raiz:

| Variável | Valor | Aplicação |
|---|---|---|
| `--bg` | `#111111` | Fundo principal da aplicação |
| `--bg-2` | `#181818` | Fundo secundário (cabeçalhos, barras laterais) |
| `--bg-3` | `#1f1f1f` | Fundo de botões, cartões e elementos interativos |
| `--term` | `#0c0c0c` | Fundo dos terminais e áreas de código |
| `--line` | `#2a2a2a` | Bordas e divisores primários |
| `--line-2` | `#3a3a3a` | Bordas de foco e botões |
| `--text` | `#d4d4d4` | Cor primária do texto |
| `--muted` | `#8a8a8a` | Texto secundário e legendas |
| `--accent` | `#5ea8ff` | Destaque e links |
| `--ok` | `#5fd38d` | Sucesso / status idle |
| `--warn` | `#e8c35a` | Atenção / waiting / precisa de você |
| `--crit` | `#ff6b6b` | Erros / falhas / cancelamento |
| `--run` | `#5ea8ff` | Status running |
| `--orch` | `#c792ea` | Identificação de orquestrador |
| `--radius` | `6px` | Raio padrão de borda |
| `--ui-font` | `'Segoe UI Variable', 'Segoe UI', system-ui, sans-serif` | Tipografia da interface |
| `--mono` | `'Cascadia Mono', 'Cascadia Code', Consolas, monospace` | Tipografia de terminais e status |

## 3. Identidade Visual dos CLIs (`ui/src/cli.ts`)

A identidade visual de cada ferramenta está centralizada **exclusivamente** em `ui/src/cli.ts`:

```typescript
export interface CliLook {
  kind: CliKind
  label: string
  glyph: string
  color: string       // Destaque, borda ativa, cursor e seleção
  gradient?: string   // Opcional para degradês
}
```

### Mapeamento Atual de CLIs

| CLI | Glifo | Cor | Gradiente |
|---|---|---|---|
| **Claude Code** (`claude`) | `✻` | `#D97757` | — |
| **Antigravity** (`agy`) | `✦` | `#847ACE` | `linear-gradient(90deg, #4796E4, #847ACE, #C3677F)` |
| **Gemini CLI** (`gemini`) | `✦` | `#847ACE` | `linear-gradient(90deg, #4796E4, #847ACE, #C3677F)` |
| **Codex** (`codex`) | `>_` | `#d4d4d8` | — |
| **Cursor Agent** (`cursor-agent`, `agent`) | `◆` | `#a1a1aa` | — |
| **Genérico** (`generic`) | `❯` | `#5ea8ff` | — |

Para adicionar ou alterar cores e glifos, modifique apenas o objeto `CLI_LOOK` em `ui/src/cli.ts`. O painel (`Pane.tsx`) aplica a cor correspondente através da variável CSS `--cli`.

## 4. Tema Neutro do xterm.js (`TerminalView.tsx`)

As TUIs modernas dos CLIs desenham cores ANSI assumindo fundo neutro. Por essa razão:
- O `BASE_THEME` define uma paleta neutra e escura uniforme (`background: '#0c0c0c'`).
- A personalização de cada CLI afeta **apenas**:
  - `cursor: look.color`
  - `cursorAccent: BASE_THEME.background`
  - `selectionBackground: `${look.color}55`` (seleção translúcida)

## 5. Rodapé de Status por Painel (`Pane.tsx`)

O rodapé de cada agente exibe métricas em fonte monoespaçada:
- **Status e Duração**: Etiqueta colorida (`running`, `idle`, `waiting`...) com contador de tempo decorrido.
- **Modelo e Esforço**: Nome do modelo e esforço efetivo (ex.: `opus · medium`).
- **Contexto**: Percentual de contexto ocupado (`ctx 45%`).
- **Consumo**: Valor monetário (`$0.12` para Claude) ou contagem de tokens (`1.2k↓ 3.4k↑` para outros CLIs).
- **Indicador de Branch**: Mostra o nome da branch se estiver em worktree isolado (`git-branch` chip).
- **Dependências**: Número de dependências com tooltip listando cada uma (`Link2` chip).
- **Correções**: Contador de intervenções do orquestrador via `send_to_agent` (`RefreshCw` chip).

## 6. Onde Realizar Alterações

- **Estado e Comunicação Backend**: `ui/src/store.ts` (ações de API, WebSocket, listeners).
- **Barra Superior e Telemetria**: `ui/src/components/TopBar.tsx` (auto-mode e configurações) e `ui/src/components/UsageMenu.tsx` (usage e limites por IA vindos de `usage.quota` em chips e popovers detalhados).
- **Menu Lateral Ocultável**: `ui/src/App.tsx` (estado `sidebarHidden` persistido em `localStorage` na chave `geppetto.sidebar.hidden`), botão na topbar e estilos colapsáveis.
- **Painéis e Terminais**:
  - `ui/src/components/Pane.tsx`: Cabeçalho, chips de justificativa (`ReasonStrip`), terminal e rodapé.
  - `ui/src/components/TerminalView.tsx`: Instanciação e ciclo de vida do xterm.js, listeners de redimensionamento e replay.
- **Disposição dos Agentes (Grid)**: `ui/src/components/WorkspaceView.tsx` (orquestrador fixo à esquerda e grid dinâmico de subagentes à direita).
- **Configurações e Modais**: `ui/src/components/dialogs.tsx` (configuração de IAs instaladas, papéis, seletor de esforço `EffortSelect` e novo workspace).
- **Licenciamento e Atualizações**: `ui/src/components/LicensePanel.tsx` (`LicensePanel` em Configurações e `LicenseGate` em tela isolada de ativação), `UpdateBanner.tsx` (`UpdateBanner` e `MandatoryUpdateGate` assinado). Sem licença ativa, o `App.tsx` isola a tela com o `LicenseGate`, ocultando workspaces e barra lateral.
- **Palco / escritório das sessões em andamento (opcional)**: `ui/src/components/Stage.tsx` e `office/` (`world.ts`: adaptador puro da store + `RoomTracker`, `simulation.ts`: chegadas/entregas/saídas comuns, `building.ts`: compositor Canvas 2D top-down 3/4 genérico, `themes/`: um arquivo por tema). Arte procedural Habblaud (MIT) em `ui/src/vendor/habblaud/`, com licença original e README de origem. Só há sala para workspace aberto com o CLI do orquestrador vivo (sem jardins nem salas apagadas; o prédio encolhe; sem sessões, lobby com "Nenhuma sessão em andamento"); a sala só fica o tempo da saída curta de uma sessão que fecha com o escritório visível. Temas (`general.office_theme`: office/cyberpunk/gym, seletor em Configurações → "Automação e avisos" e no modal expandido): contrato `OfficeTheme` documentado no topo de `themes/types.ts`; registro em `themes/index.ts`; ids em `themes/ids.ts` + `OFFICE_THEMES` de `geppetto_app/settings.py`. Nomes por `profile_label` opcional/modelo. Modal `wide` com prédio, diretório, detalhe e cotas por grupo. Mantém `general.agent_stage`; `focusAgent` troca de sessão e entrega o foco após montar o painel. Loop limitado a 24 FPS, pausado com documento oculto; reduced-motion estático. Testes: `node --test ui/tests/office.test.mjs`.
- **Zoom e Feedback**: `ui/src/zoom.ts` (escala 50–200%), `ui/src/components/ZoomToast.tsx` (aviso rápido de porcentagem) e `ui/src/breakpoints.ts` (breakpoints do JS sincronizados com CSS).
- **Formatações**: `ui/src/format.ts` (tempo decorrido, moedas, tokens e rótulos de status).

## 7. Diretrizes e Comandos

> [!IMPORTANT]
> **Não introduza novas dependências npm** sem alinhamento prévio. Mantenha o bundle leve e as dependências restritas às necessárias para terminal e interface.

- **Servidor de desenvolvimento**:
  ```bash
  cd ui
  npm run dev
  ```
- **Verificação de lint (oxlint)**:
  ```bash
  cd ui
  npm run lint
  ```
- **Compilação de tipos e produção**:
  ```bash
  cd ui
  npm run build
  ```

## 8. Responsividade

A janela tem `min_size=(960, 600)` (`geppetto_app/desktop.py`), mas com a escala do Windows em 125–150% a viewport em CSS cai para ~640–770 px. O layout precisa funcionar de **~640×480 px CSS** até 2560+ px, sem rolagem horizontal da página, sem botões cortados e sem quebra de linha nas barras de altura fixa.

### Zoom da aplicação (Ctrl/Cmd + `+` `-` `0`)

`ui/src/zoom.ts`: passos 50–200%, salvo em `localStorage['geppetto.zoom']`, aplicado como CSS `zoom` no `<html>` (+ `--zoom`). Com zoom, `getBoundingClientRect`, `clientX/Y` e `innerWidth` ficam em px físicos: use `cssRect`/`viewport`/`cssPx` ao posicionar popovers `fixed`, use `calc(Nvw / var(--zoom, 1))` em `vw/vh`, e **não use `@media` de largura** — os breakpoints de viewport são as classes `bp-md/bp-sm/bp-xs` no `<html>` (`:where(:root.bp-md) { … }`). O xterm vive em `.terminal-inner` (`zoom: 1/z`, zoom efetivo 1, mouse alinhado) e a fonte é `13 × zoom`. Teclas de zoom nunca vão ao PTY (`handleZoomKey`).

### Breakpoints (fonte única)

A tabela fica no comentário do topo de `ui/src/styles.css`; o JS usa os mesmos números em `ui/src/breakpoints.ts` (`BP`, `PANE_MIN`, `useMediaQuery`). CSS não aceita variáveis em `@media`/`@container`, então mude os dois juntos.

| Onde | Limite | O que muda |
|---|---|---|
| Viewport `@media` | `max-width: 1099px` (`BP.drawer`) | Menu lateral vira gaveta sobreposta, começa fechado; topbar sem o texto "Geppetto" e sem o rótulo do auto-mode; status bar sem "CLIs abertos" |
| Viewport `@media` | `max-width: 799px` | Topbar e status bar mais justas (sem custo, "N trabalhando"); linhas de perfil dos diálogos em 3 linhas |
| Viewport `@media` | `max-width: 639px` | Diálogos em uma coluna (`.grid2`), paddings menores; status bar só com o ponto de conexão |
| `@container ws` (`.workspace`) | `1100px` / `900px` / `520px` | Some "orquestrador: …" e a pasta encurta → some a pasta, contagens só com número, botões só ícone → some o custo |
| JS (ResizeObserver no `.ws-body`) | `< 900px` (`BP.wsStack`) | Com subagentes, empilha: orquestrador em cima, subagentes embaixo; splitter vertical com razão em `localStorage['geppetto.orchHeight']` |
| `@container pane` (`.pane`) | `660px` / `420px` / `340px` | Terminal mantém largura mínima (`TERM_MIN`, 660 px / ≥80 colunas) e `.pane-body` rola na horizontal → some modelo·effort, nome do CLI, chips de dependências/correções e "refaz" → some ctx, branch, texto do motivo; "precisa de você" vira "!" |

### Regras

- **Topbar**: os chips de usage não rolam. `UsageMenu` mede o espaço livre (`.usage-slot`, `flex: 1 1 0`) contra a fileira auto-mode + chips (`.usage-row`) e escolhe a densidade que cabe: completo → sem nome (nome no `title`) → só o medidor mais crítico (`Meter compact`) ou um número compacto → um único botão "uso" (ícone + pior %) cujo popover lista as IAs. A medição roda no callback do ResizeObserver com `flushSync`, então não pisca. Menu lateral e configurações ficam sempre visíveis (`flex: none`).
- **Popovers** (`placePopover` em `UsageMenu.tsx`, `CliList` em `WorkspaceView.tsx`): `position: fixed`, limitados às laterais da viewport e com `max-height` + rolagem interna. Não dependem de `overflow` das barras.
- **Gaveta** (`App.tsx`): só em `≤ BP.drawer`; fundo escurecido, fecha ao clicar fora, com Esc e ao escolher sessão/novo projeto (`Sidebar` recebe `onNavigate`). Em telas largas vale `localStorage['geppetto.sidebar.hidden']` como antes. O ponto de atenção no botão aparece sempre que o menu está fora da tela.
- **Grid de subagentes** (`bestGrid`): nunca mais colunas do que cabem com `PANE_MIN.width` (280 px); linhas com no mínimo `PANE_MIN.height` (160 px). Se não couber, o grid rola na vertical em vez de encolher terminais.
- **Barras de altura fixa** (topbar, toolbar, cabeçalho/rodapé do painel, status bar): `white-space: nowrap`, itens de prioridade baixa com `min-width: 0` + reticências, botões `flex: none`. Ao adicionar um item novo, dê a ele uma classe e decida em qual limite ele some.
- **Nome do painel** (`slug-N`): encolhe antes do título, com reticências à esquerda (`direction: rtl` + `<bdi>`), para o número do CLI continuar visível.
- Coloque cada regra responsiva **junto da seção correspondente** do `styles.css`, não num bloco no fim.

### Verificação visual

Não conecte a interface à instância do app em uso (ela envia `resize` aos terminais). Suba uma instância isolada com `GEPPETTO_HOME` temporário e `python -m geppetto_app --headless` (porta e token em `runtime.json`), sem herdar variáveis `GEPPETTO_*` da sessão atual, e configure IAs falsas (`tests/fixtures/fake_claude.py`) via `PUT /api/settings`. Capture com o Edge headless (`--headless=new --screenshot` ou via CDP) em 1920×1080, 1440×900, 1280×800, 1100×700, 960×600, 800×600 e 640×480, com 0, 3 e 6 painéis.
