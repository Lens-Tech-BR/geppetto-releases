# Interface do Usuário e Palco Escritório 2D

> **Versão de referência:** v0.9.1+  
> **Status:** Ativo / Estável

---

## 1. Estrutura do Frontend (`ui/src/`)

A interface gráfica do Geppetto é construída em **React 19**, **TypeScript** e empacotada com **Vite**. Ela roda embarcada na janela nativa via `pywebview`:

```
ui/src/
├── components/
│   ├── Pane.tsx                  # Painel individual de terminal com cabeçalho e rodapé
│   ├── TerminalView.tsx          # Wrapper xterm.js desacoplado com canvas de renderização
│   ├── Stage.tsx                 # Palco Escritório 2D Canvas multi-workspace
│   ├── office/                   # Motor de simulação, mundo e temas do escritório
│   │   ├── world.ts              # Estado top-down 3/4, baias, mesas e avatares dos agentes
│   │   ├── simulation.ts         # Pathfinding A*, ciclo de caminhada, animações e turnos
│   │   └── themes/               # Temas de arte procedural (office, cyberpunk, gym)
│   ├── Dialogs.tsx               # Modais de Configuração, IAs, Perfis e Workspaces
│   ├── LicenseGate.tsx           # Tela de bloqueio e ativação de licença comercial
│   ├── LicensePanel.tsx          # Painel de detalhes da licença em Configurações
│   ├── UsageMenu.tsx             # Telemetria de cotas, janelas de 5h/7d e consumo diário
│   ├── ExecutorSuggestions.tsx   # Recomendações dos pacotes Econômico, Equilibrado e Completo
│   └── ZoomToast.tsx             # Notificação visual de nível de zoom
├── vendor/
│   └── habblaud/                 # Engine de sprites e rendering top-down 3/4 (Habblaud Canvas 2D)
├── store.ts                      # Zustand store: estado de workspaces, agentes e sockets
├── cli.ts                        # Identidade visual, cores, ícones e badges por provedor
├── zoom.ts                       # Gerenciador global de escala (50% a 200%)
├── breakpoints.ts                # Sincronização de breakpoints responsivos com o zoom
└── styles.css                    # Variáveis de design (tokens CSS) e layout do grid
```

---

## 2. Terminais de Alto Desempenho: xterm.js Direto do WebSocket

Em sessões onde múltiplos agentes geram milhares de linhas de log ou saídas ruidosas de compilação, atualizar o estado do React para cada pedaço de texto geraria re-renderizações infinitas e congelamento da UI.

Por esse motivo, o Geppetto adota uma arquitetura de streaming desacoplada:
1. **Canal WebSocket Único e Multiplexado (`/ws`):**
   O arquivo `store.ts` mantém uma conexão WebSocket autenticada com o backend.
2. **Ignorando o Estado do React:**
   Quando chegam pacotes de saída de terminal (`output` com o `agent_id`), os bytes são enviados **diretamente para a instância `Terminal` do `xterm.js`** associada àquele painel em `TerminalView.tsx`.
3. **Desempenho Nativo:**
   O React é responsável apenas por montar a casca visual do painel (`Pane.tsx`) e seu cabeçalho. Toda a renderização de texto, escape sequences ANSI, seleção e rolagem é processada pelo WebGL/Canvas do `xterm.js`, garantindo 60 FPS mesmo sob carga pesada.
   No cabeçalho do painel (`Pane.tsx`), `agent.activity || agent.title` aparece como texto principal e `agent.name` (slug) fica secundário. Na barra lateral (`Sidebar.tsx`), o rótulo da sessão prioriza `orchAgent.activity` > `workspace.summary` > nome customizado > `slug`, mantendo o `slug` no tooltip e no `aria-label`.
4. **Links nos terminais:**
   URLs em texto puro (`WebLinksAddon`) e hyperlinks OSC 8 (`linkHandler`) só abrem com **Ctrl+Clique** (Windows/Linux) ou **⌘+Clique** (macOS); clique simples preserva a seleção de texto. A abertura passa por `openExternal` (`ui/src/format.ts`) → `POST /api/native/open-url` (a ponte JS do pywebview não funciona com a CSP sem `'unsafe-eval'`; ver `docs/2-arquitetura.md`) → `open_external_url` em `geppetto_app/desktop.py`, que só aceita `http`, `https` e `mailto` (macOS `open`, Linux `xdg-open` via `proc.popen_hidden`, Windows `webbrowser.open`); sem janela nativa (`native_dialogs` falso) cai em `window.open`. O seletor de pasta usa `pickFolder()` (`ui/src/store.ts`): `POST /api/native/pick-folder` devolve um `id` na hora e a Promise só resolve quando o WS entrega `pick_folder_result` com o mesmo `id` (Map de pendentes; `busy` = cancelamento silencioso; teto de 15 min resolve como cancelado; reconexão do WS não a rejeita). O mesmo helper atende os links do `UpdateBanner` e o link do portal do cliente (`PORTAL_URL`) na tela de ativação de licença.

---

## 3. Identidade Visual e Tokens de Design

### 3.1 Identidade por CLI (`ui/src/cli.ts`)
Cada provedor de inteligência artificial possui uma identidade visual única no app, facilitando o reconhecimento instantâneo pelo usuário:

| CLI / Provedor | Cor Principal | Badge / Rótulo | Ícone |
|---|---|---|---|
| **Claude Code** (`claude`) | Coral / Laranja | `CLAUDE` | Símbolo Anthropic |
| **Antigravity** (`agy`) | Roxo / Índigo | `ANTIGRAVITY` | Ícone Antigravity |
| **Gemini CLI** (`gemini`) | Azul Google | `GEMINI` | Estrela Gemini |
| **Codex CLI** (`codex`) | Verde Esmeralda | `CODEX` | Emblema OpenAI |
| **Cursor Agent** (`cursor`) | Ciano Metálico | `CURSOR` | Ponteiro Cursor |

### 3.2 Tokens CSS em `styles.css`
A interface adota tema escuro (Dark Mode) moderno e neutro, com tokens semânticos:
- Cores de fundo em camadas (`--bg-app`, `--bg-surface`, `--bg-pane`, `--bg-header`).
- Bordas sutis (`--border-subtle`, `--border-focus`).
- Destaques de status (`--status-running`, `--status-idle`, `--status-needs-user`, `--status-error`).
- Margens e espaçamentos padronizados para garantir que o grid de terminais escale fluidamente de 1 a 12 agentes simultâneos.

---

## 4. Sistema de Zoom da Aplicação e Breakpoints Sincronizados

O Geppetto conta com um mecanismo próprio de escala contínua de interface através dos atalhos de teclado:
- **Ctrl/Cmd +** (aumentar zoom)
- **Ctrl/Cmd −** (diminuir zoom)
- **Ctrl/Cmd 0** (restaurar para 100%)

### 4.1 Escala de 50% a 200% (`zoom.ts`)
Os passos de zoom são estritamente tabulados:
`[50, 67, 75, 80, 90, 100, 110, 125, 150, 175, 200]%`. O valor é persistido no `localStorage` sob a chave `geppetto.zoom`.

### 4.2 Alinhamento do Mouse no xterm.js (`zoom: 1/z`)
Ao aplicar CSS `zoom` no elemento raiz `<html>`, o posicionamento de eventos de clique do mouse em elementos canvas nativos do `xterm.js` sofre distorções ópticas.

Para corrigir isso:
- O contêiner de cada `TerminalView` recebe uma regra compensatória dinâmica: `zoom: calc(1 / var(--zoom))`.
- O xterm.js roda com zoom efetivo neutro (`1.0`), preservando com precisão absoluta o clique do mouse e o foco do cursor. A fonte do terminal é escalada proporcionalmente pela propriedade `fontSize`.

### 4.3 Breakpoints Sincronizados (`breakpoints.ts`)
Como `@media (max-width: ...)` no CSS ignora a propriedade `zoom` da raiz, a interface utiliza o utilitário `breakpoints.ts`:
- Calcula a largura efetiva da janela: `largura_efetiva = innerWidth / zoom`.
- Aplica classes dinâmicas no elemento `<html>`: `.bp-xs`, `.bp-sm`, `.bp-md`, `.bp-lg`.
- As regras de layout em `styles.css` respondem a essas classes em vez de media queries cegas, garantindo que o layout nunca quebre quando o usuário aproxima ou afasta o zoom.

---

## 5. Escritório 2D Habblaud Multi-Workspace (`Stage.tsx` + `office/`)

Lançado na v0.8.4 e expandido na v0.9.0, o **Palco Escritório 2D** oferece uma representação visual lúdica e funcional do trabalho dos agentes:

```
┌────────────────────────────────────────────────────────────────────────┐
│               PALCO ESCRITÓRIO 2D FUTURISTA (Habblaud Canvas)          │
│                                                                        │
│        [Skyline com Carros Voadores ao Fundo]                          │
│                                                                        │
│      ┌─────────────────────────┐                                       │
│      │ Mesa Holográfica 3D DAG │     ┌────────────────────────┐        │
│      │  (Grafo de tarefas)     │     │ Hall de Apresentação   │        │
│      └─────────────────────────┘     │ (Reunião com Orq.)     │        │
│                                      └────────────────────────┘        │
│                                                                        │
│     [Baia 1-2]                [Baia 3-4]                [Baia 5-6]     │
│     Agent-1 (Digitando)       Agent-2 (Pensando)        Agent-3 (Idle) │
│     Monitores Duplos          Monitores Duplos          Monitores D.   │
└────────────────────────────────────────────────────────────────────────┘
```

### Características Principais
1. **Multi-Workspace Unificado (v0.9.0):**
   O escritório reúne todos os agentes ativos de todos os workspaces em um espaço compartilhado, mostrando apenas quem está realmente trabalhando.
2. **Sprites Streetwear Animados:**
   Bonecos em pixel art com múltiplos frames de animação (digitando nos computadores, levantando da mesa, caminhando e gesticulando em reuniões).
3. **Mesa Holográfica do DAG:**
   Exibe o grafo tridimensional de tarefas em tempo real sobre a mesa central.
4. **Pathfinding A\*:**
   Quando um agente conclui sua tarefa ou precisa reportar ao orquestrador, o personagem se desloca pelas baias usando o algoritmo A\* até o Hall de Apresentação.
5. **Três Temas Completos (`themes/`):**
   - **`office` (Futuro):** Ambientação corporativa futurista de alta tecnologia, vidros transparentes e iluminação suave.
   - **`cyberpunk`:** Cidade noturna iluminada por néon, estruturas escuras, computadores com hologramas vibrantes e detalhes de ficção científica.
   - **`gym` (Academia):** Espaço de treino completo, com esteiras, pesos livres e áreas de aquecimento, simbolizando o esforço computacional dos agentes.

---

## 6. Componentes Especiais da Interface

### 6.1 `UsageMenu.tsx` (Menu de Consumo e Cotas)
Exibe no cabeçalho superior:
- Utilização das janelas de 5 horas e 7 dias da assinatura Claude.
- Custo acumulado do dia (calculado com base nas taxas de entrada/saída e tokens de cache).
- Gráfico de pressão de consumo (`ok`, `warning`, `critical`).

### 6.2 `ExecutorSuggestions.tsx` (Sugestões de Agentes)
Aba especializada nas Configurações que exibe cartões dos pacotes sugeridos (**Econômico**, **Equilibrado** e **Completo**). O usuário pode clicar em **Aplicar** em qualquer pacote para reconfigurar instantaneamente seus agentes padrão sem digitação manual.
Cada cartão mostra os preços por 1M de tokens (entrada/saída e custo agêntico combinado) e a nota multi-benchmark de **Demandas** (média 0–100 com qualidade /5). O mesmo arquivo exporta `OrchestratorSuggestions`, com as recomendações de orquestrador (**Custo-benefício** e **Máxima capacidade**) e botão de aplicar.

### 6.3 `Dialogs.tsx` (Configurações e Perfis ao Vivo)
- **Pré-visualização de ID em Tempo Real:** Ao criar ou editar perfis de agentes, o formulário calcula imediatamente o identificador canônico via `profile_id_for(provider, model, effort)`.
- **`OrchestratorFields`:** no perfil de orquestrador, exibe a aderência do modelo escolhido como etiqueta `Ideal p/ orquestrar`, `Bom` ou `Pouco indicado p/ orquestrar`; `OrchestratorSuggestions` é renderizado na aba de orquestradores das Configurações.
- **Persistência sem Fechamento:** Na v0.9.0+, salvar alterações nas configurações atualiza o backend sem fechar o modal, permitindo múltiplos ajustes sequenciais com maior agilidade.
- **Exportar agentes para o Orca (v0.9.11, `AgentsExport.tsx`):** no fim da aba Papéis, o botão "Exportar agentes" chama `POST /api/agents/export` e grava em `~/Documents/geppetto-export-orca` um guia (`AGENTES.md` / en `AGENTS-EXPORT.md`), os dados (`agentes.json` / `agents.json`) e a skill `skill/geppetto-agentes/SKILL.md` (en `geppetto-agents`). O resultado mostra a pasta ("Abrir pasta" via `POST /api/agents/export/reveal`, "Copiar caminho") e a **sugestão** de instalar a skill no Claude Code com o comando da plataforma (`cp -R` / `Copy-Item`) e botão de copiar: o app nunca grava em `~/.claude`. Usa as configurações **salvas** (aviso se o rascunho estiver sujo) e funciona com a licença bloqueada, porque a tela de licença abre as Configurações e a rota só exige o token da UI.
- **Aba Geral (novidades):**
  - **Fechamento dos agentes:** switch segmentado (`Segmented`, `role="radiogroup"`, setas do teclado) com `auto` | `review` (padrão) | `timer`, mapeado em `general.executor_close_mode` e `executor_close_after_seconds` (10..3600, input visível só no modo `timer`). O antigo `close_completed_clis` foi removido do frontend.
  - **`idle_seconds`:** rótulo deixa claro que é *detecção de fim de turno* dos CLIs sem hook (agy, codex, cursor, gemini), não tempo de fechamento.
  - **Idioma:** seletor Português (Brasil) | English. Aplica `setLang` na hora (prévia); fechar sem salvar volta ao último idioma persistido; salvar grava `general.language`.
  - **Instruções personalizadas:** dois textareas (`orchestrator_extra_instructions`, `executor_extra_instructions`) com contador `n/4000`, bloqueio de salvar acima do limite e "Restaurar padrão". O núcleo do protocolo é fixo e as extras são anexadas ao fim; "Ver núcleo fixo" mostra o núcleo somente leitura via `GET /api/prompts/preview?language=` no idioma do rascunho.
  - **Ver tutorial novamente:** reabre o `Tour`.
  - **Aviso de `auto_mode`:** o switch do modo automático exibe aviso de que injeta flags dos CLIs que dispensam confirmações (`--dangerously-*`, `--yolo`, `--force`).

### 6.4 Token da UI (`store.ts`)
O backend entrega o `ui_token` na URL da primeira carga; `store.ts` o lê, **remove `?token=` da URL** (`history.replaceState`) e o guarda em `sessionStorage` (`geppetto.ui_token`), usando-o nas chamadas `/api/*` e em `/ws?token=`. O token nunca é persistido em `localStorage`. Teste: `ui/tests/store-token.test.cjs`. O backend responde com CSP, `X-Frame-Options: DENY` e Host guard (ver `docs/2-arquitetura.md` §6.1), então recursos externos e iframes não funcionam na UI.

### 6.5 Update dentro do app (`UpdateBanner.tsx` + `updateFlow.ts`)
`UpdateBanner` mostra o aviso `update_available`. Quando `can_install_in_app`, oferece **Baixar** → barra de progresso (evento WS `update_progress`, `applyUpdateProgress`) → **Instalar e reiniciar** (confirmação com aviso de `running_agents` interrompidos; envia `POST /api/update/install {confirm:true}`) e **Cancelar** durante o download; em erro, **Tentar de novo** com mensagem `update.error.<code>`. Sem capacidade, mostra o `reason` (`update.reason.<reason>`) e o link manual de download. A lógica pura (`resolveUpdateView`, `reasonKey`, `errorKey`, `formatProgress`) fica em `ui/src/updateFlow.ts` e é testada por `ui/tests/update-flow.test.cjs`; o estado `UpdateInstallState` vive em `store.ts`/`types.ts`. Após instalar, o app fecha e reabre sozinho; no boot seguinte um aviso informa sucesso ou falha. Contrato completo em `docs/5-licenciamento-e-updates.md` §5.1.

**Canal de atualização:** O seletor "Canal de atualizações" foi **removido** de Configurações → Geral (betas ficam só no repositório privado e não chegam pelo update in-app); `general.update_channel` segue no backend (padrão `stable`) e as chaves i18n `updateChannel*` foram apagadas. Versões beta (`isBetaVersion` em `updateFlow.ts`) exibem a etiqueta `update.betaTag` e o aviso `update.betaNotice` no `UpdateBanner`. Detalhes em `docs/5-licenciamento-e-updates.md` §5.0.

---

## 7. Internacionalização (`ui/src/i18n/`)
- `pt-BR.ts` é a fonte (`as const`, define `MessageKey`); `en.ts` é `Record<MessageKey, string>`. `index.ts` expõe `Lang`, `detectLang()`, `resolveLang()`, `setLang()`/`getLang()`, `translate(key, vars?)` e os hooks `useT()`/`useLang()` (reativos: trocar o idioma re-renderiza a UI inteira). O store aplica `setLang(resolveLang(settings.general.language))` a cada snapshot; `language === ''` usa `detectLang()`.
- **Adicionar texto:** crie a chave nos DOIS arquivos (placeholders `{var}` idênticos) e use `t('chave', { var })`. `ui/tests/i18n.test.mjs` confere a paridade. Nada de texto hardcoded em componentes.
- O conteúdo do guia (`ui/src/guide/content.ts`, `GUIDE[lang]`) é bilíngue por objeto, fora do dicionário.

## 8. Tutorial (`Tour.tsx` + `tourLayout.ts`)
- Overlay com spotlight (`.tour-spot`, recorte por `box-shadow` + contorno) e card (`role="dialog"`, `aria-modal`, foco no card). Teclas: Esc pula, Enter/→ avançam, ← volta. Alvos via `data-tour="<id>"`; sem alvo visível (sessão fechada, Palco/sidebar ocultos, gaveta fechada) o passo fica centralizado (e os passos de sessão avisam que é preciso abrir uma).
- Geometria pura em `tourLayout.ts` (`placeCard`, `spotlightBox`, `isTargetVisible`; testada em `ui/tests/tour.test.mjs`). Coordenadas lidas do DOM passam por `cssRect`/`viewport` de `zoom.ts` (funciona com zoom 150%+); o card reposiciona em resize, scroll, zoom e por poll de 250 ms.
- **Fluxo de primeiro uso (interativo)**, em `tourSteps.ts`: boas-vindas com idioma e botão "Começar configuração" → Configurações › IAs (`settings-detect`, espera a detecção) → orquestrador (`settings-orch-sug`/`settings-orch-list`, espera ≥1) → agentes (`settings-exec-sug`/`settings-add-executors`, espera ≥1) → campos de um agente (`settings-exec-fields`, informativo) → salvar (`settings-save`, espera o rascunho ser salvo) → Nova sessão (`new-session`, espera o clique) → pasta do projeto (`new-ws-folder`) → Iniciar (`new-ws-start`, espera a sessão existir) → painel do orquestrador (`orchestrator`, convida a digitar o 1º pedido) → agentes (`executors` → sem painéis cai em `cli-pop`/`cli-menu` e **abre o menu "CLIs"**) → "+ CLI" → modo automático → uso e cota → lista de sessões → *opcionais*: configurações (`settings`), fechamento, idioma e instruções personalizadas → Primeiros passos (`guide`, com CTA).
- **Mecânica de avanço**: `TourStep.advance` = `{kind:'click', target, done?}` (o clique real na UI avança; `done` diz se já estava cumprido) ou `{kind:'condition', id, auto?}`. As condições (`CONDITIONS`) são funções puras de um `TourSnapshot` (`providersCount`, `hasOrchestrator`, `executorsCount`, `sessionsCount`, `settingsOpen`, `detecting`, `scanned`, `scanFoundNone`, `settingsDirty`, `newSessionOpen/HasFolder`). Como o rascunho das Configurações e o diálogo de nova sessão guardam estado local, eles o publicam em `tourProbe.ts` (`useTourProbe`); o Tour usa a sonda e, sem ela, as configurações salvas. Enquanto a ação não é cumprida, "Próximo" fica desabilitado (dica "Faça a ação destacada"), com "Pular este passo" e "Pular tutorial" sempre disponíveis e "Voltar" livre; se a ação já estava cumprida ao entrar, mostra ✓ e libera "Próximo" sem avançar sozinho; se passa a valer durante o passo, mostra ✓ e avança após ~0,9 s (`shouldAutoAdvance`; a pasta não avança sozinha). Sem IA encontrada na detecção, o passo mostra ajuda para instalar Claude Code/Codex/Gemini/agy. Em passos interativos, quatro `.tour-block` cercam o recorte (`.tour-hole`), que fica clicável e pulsa (`.pulse`, sem animação com `prefers-reduced-motion`); as setas não são capturadas em campos de texto.
- Cada passo declara uma **cadeia de alvos** (`targets`, do específico ao contêiner pai): o primeiro visível é destacado; lista vazia ancora na seção/aba, nunca centraliza. `tab` faz o Tour abrir/trocar a aba do `SettingsDialog` (prop `tourTab`, estado em `App.tsx`) e fechá-la ao sair do trecho, nos dois sentidos; só fecha o modal que o próprio Tour abriu (`modalTransition`), pular/Esc também fecham. O passo "Salvar" é o único que persiste as Configurações (botão real do diálogo). O spotlight (`z-index: 3000`) fica acima do modal e o alvo recebe `scrollIntoView` antes da medição. O menu "CLIs" abre/fecha pelo evento `geppetto:tour-cli-menu`. Lógica pura (`pickTarget`, `modalTransition`, `wantsMenu`) testada em `ui/tests/tour.test.mjs`.
- Observações dos modelos (catálogo) no idioma da UI: `POST /api/catalog/resolve` e `/api/executors/suggestions` aceitam `language` (preferido ao salvo) e `useCatalogCard` inclui o idioma na chave do cache; descrição de perfil igual ao resumo do catálogo (pt ou en) é tratada como não personalizada (`catalog.executor_view`).
- **Abertura automática** (em `App.tsx`): uma vez por execução, com configurações carregadas, licença ativa e `onboarding_done === false` **e nenhuma IA configurada** (`shouldAutoOpenTour`; nunca sobre o `LicenseGate`). Concluir ou pular salva `onboarding_done: true` via `PUT /api/settings` preservando o resto. Reabre pelas Configurações e pelo `GuidePanel`.

## 9. Painel Primeiros passos (`GuidePanel.tsx`)
- Botão `BookOpen` na TopBar (`data-tour="guide"`) abre um `Modal` com duas abas, conteúdo de `GUIDE[getLang()]` (reativo via `useLang()`): **Prompts prontos** (card com preview recolhível, "Copiar prompt" → "Copiado!", aviso da ordem AGENTS.md → rules/skills/agents → skills recomendadas) e **Skills recomendadas** (selo Global/Projeto, benefícios, comandos com copiar, nota e URL do repositório original sempre visível, aberta com `openExternal`; Graphify em destaque). Inclui "Ver tutorial novamente".


## "Enviar para os devs"

`ui/src/bugreport.ts` (+ `bugreportCore.ts`, puro e testado em `ui/tests/bugreport.test.mjs`) captura a janela no instante do
clique e abre `BugReportDialog` (miniatura removível, "O que aconteceu?", "Incluir log técnico" marcado, aviso de que a captura
pode conter os terminais, Enviar/Cancelar; cancelar apaga o rascunho). Pontos de entrada: avisos de nível `error` na barra de status,
botão no rodapé do painel com agente `failed`, `window.error`/`unhandledrejection` (viram aviso de erro com a ação), `ErrorBoundary`
no topo (tela de fallback com "Enviar para os devs" e "Recarregar") e o botão permanente **"Reportar problema"** (ícone `Bug` + texto; só ícone com tooltip em `bp-sm`) no canto direito da `StatusBar`, depois dos avisos
(`kind="manual"`), inclusive no modo `minimal` (licença/update), e o link "Encontrou um problema? Reportar" no fim do `GuidePanel`. O ícone antigo da TopBar foi removido.

**Diálogo:** "O que aconteceu?" com textarea maior e contador `n/4000` (obrigatória, ≥ 10 caracteres, no relato manual; opcional em erros);
até **3 imagens** PNG/JPEG de ≤ 5 MB por botão "Anexar imagem", arrastar e soltar ou colar (Ctrl/⌘+V), com miniaturas `blob:` locais
(CSP intacta), remover e contador `x/3`; HEIC/GIF/tamanho/limite dão mensagem PT/EN e não anexam (`validateAttachment` em `bugreportCore.ts`).
A "Captura da janela" segue separada e não conta no limite. Os anexos sobem para `/api/bugreport/{id}/attachments` (corpo cru, metadados removidos
no backend); contrato em `docs/bug-reports-api.md`.
