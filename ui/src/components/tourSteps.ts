/** Passos do tutorial e regras puras de alvo/modal/menu (sem DOM). Testado em ui/tests/tour.test.mjs. */

export type SettingsTab = 'providers' | 'roles' | 'general'

/** Foto simples do estado do app usada para decidir se a ação esperada de um passo já aconteceu. */
export interface TourSnapshot {
  /** Provedores no rascunho das Configurações (ou salvos, se o diálogo está fechado). */
  providersCount: number
  hasOrchestrator: boolean
  executorsCount: number
  sessionsCount: number
  settingsOpen: boolean
  /** Detecção de IAs em andamento. */
  detecting: boolean
  /** Já rodou uma detecção neste tutorial e ela terminou. */
  scanned: boolean
  /** A última detecção terminou sem achar nenhuma IA instalada. */
  scanFoundNone: boolean
  /** Rascunho das Configurações com alterações não salvas. */
  settingsDirty: boolean
  /** Diálogo de nova sessão aberto e com pasta preenchida. */
  newSessionOpen: boolean
  newSessionHasFolder: boolean
}

export const EMPTY_SNAPSHOT: TourSnapshot = {
  providersCount: 0,
  hasOrchestrator: false,
  executorsCount: 0,
  sessionsCount: 0,
  settingsOpen: false,
  detecting: false,
  scanned: false,
  scanFoundNone: false,
  settingsDirty: false,
  newSessionOpen: false,
  newSessionHasFolder: false,
}

export type TourCondition = 'providersDetected' | 'hasOrchestrator' | 'hasExecutors' | 'settingsSaved' | 'folderChosen' | 'sessionCreated'

/** Condições de avanço: funções puras do snapshot. */
export const CONDITIONS: Record<TourCondition, (s: TourSnapshot) => boolean> = {
  providersDetected: (s) => s.providersCount > 0 && !s.detecting,
  hasOrchestrator: (s) => s.hasOrchestrator,
  hasExecutors: (s) => s.executorsCount >= 1,
  settingsSaved: (s) => s.providersCount > 0 && !s.settingsDirty,
  folderChosen: (s) => s.sessionsCount > 0 || (s.newSessionOpen && s.newSessionHasFolder),
  sessionCreated: (s) => s.sessionsCount > 0,
}

export type TourAdvance =
  /** Avança quando o usuário clica no alvo (a ação real acontece; `done` diz se já estava feita ao entrar). */
  | { kind: 'click'; target: string; done?: TourCondition }
  /** Avança quando a condição passa a valer; `auto: false` só libera o "Próximo" (sem avançar sozinho). */
  | { kind: 'condition'; id: TourCondition; auto?: boolean }

export interface TourStep {
  id: string
  /**
   * Valores de `data-tour`, do mais específico ao contêiner pai. O primeiro com tamanho na tela é o
   * destacado; sem nenhum (sem sessão aberta, por exemplo) o passo fica centralizado.
   */
  targets: string[]
  /** O alvo só existe com uma sessão aberta. */
  needsSession?: boolean
  cta?: boolean
  /** Aba das Configurações que o tutorial abre (e mantém aberta) neste passo. */
  tab?: SettingsTab
  /** Abre o menu "CLIs" do cabeçalho da sessão quando o alvo principal (targets[0]) não está na tela. */
  menuWhenFallback?: boolean
  /** Ação do usuário que faz o passo avançar; sem isso o passo é só informativo. */
  advance?: TourAdvance
  /** Passo opcional (avançado): rotulado como tal, nunca bloqueia. */
  optional?: boolean
  /** Botão "Próximo" vira "Começar configuração". */
  start?: boolean
}

export const TOUR_STEPS: TourStep[] = [
  { id: 'welcome', targets: [], start: true },
  { id: 'cfgDetect', targets: ['settings-detect', 'settings-providers'], tab: 'providers', advance: { kind: 'condition', id: 'providersDetected' } },
  { id: 'cfgOrch', targets: ['settings-orch-sug', 'settings-orch-list', 'settings-roles'], tab: 'roles', advance: { kind: 'condition', id: 'hasOrchestrator' } },
  { id: 'cfgExec', targets: ['settings-exec-sug', 'settings-add-executors', 'settings-roles'], tab: 'roles', advance: { kind: 'condition', id: 'hasExecutors' } },
  { id: 'cfgExecFields', targets: ['settings-exec-fields', 'settings-add-executors', 'settings-roles'], tab: 'roles' },
  { id: 'cfgSave', targets: ['settings-save', 'settings-roles'], tab: 'roles', advance: { kind: 'condition', id: 'settingsSaved' } },
  { id: 'newSession', targets: ['new-session'], advance: { kind: 'click', target: 'new-session', done: 'sessionCreated' } },
  { id: 'newFolder', targets: ['new-ws-folder', 'new-ws'], advance: { kind: 'condition', id: 'folderChosen', auto: false } },
  { id: 'newStart', targets: ['new-ws-start', 'new-ws'], advance: { kind: 'condition', id: 'sessionCreated' } },
  { id: 'orchestrator', targets: ['orchestrator'], needsSession: true },
  { id: 'executors', targets: ['executors', 'cli-pop', 'cli-menu'], needsSession: true, menuWhenFallback: true },
  { id: 'addCli', targets: ['add-cli'], needsSession: true },
  { id: 'autoMode', targets: ['auto-mode'] },
  { id: 'usage', targets: ['usage'] },
  { id: 'sessions', targets: ['sessions'] },
  { id: 'settings', targets: ['settings'], optional: true },
  { id: 'cfgClose', targets: ['settings-close-mode', 'settings-general'], tab: 'general', optional: true },
  { id: 'cfgLang', targets: ['settings-language', 'settings-general'], tab: 'general', optional: true },
  { id: 'cfgCustom', targets: ['settings-custom', 'settings-general'], tab: 'general', optional: true },
  { id: 'guide', targets: ['guide'], cta: true },
]

/** Avalia a ação esperada do passo: true = já cumprida (✓). Passo sem `advance` é sempre true. */
export function stepSatisfied(step: TourStep, snap: TourSnapshot): boolean {
  const a = step.advance
  if (!a) return true
  if (a.kind === 'condition') return CONDITIONS[a.id](snap)
  return a.done ? CONDITIONS[a.done](snap) : false
}

/** Deve avançar sozinho: só quando a condição passou de não cumprida (na entrada) para cumprida. */
export function shouldAutoAdvance(step: TourStep, satisfiedOnEntry: boolean, satisfiedNow: boolean): boolean {
  const a = step.advance
  if (!a || a.kind !== 'condition' || a.auto === false) return false
  return !satisfiedOnEntry && satisfiedNow
}

/** Primeiro uso: tutorial nunca concluído e nenhuma IA configurada. */
export function shouldAutoOpenTour(onboardingDone: boolean | undefined, providersCount: number): boolean {
  return onboardingDone === false && providersCount === 0
}

/** Primeiro alvo da cadeia que está visível; null se nenhum (passo centralizado). */
export function pickTarget(targets: string[], isVisible: (name: string) => boolean): string | null {
  return targets.find((name) => isVisible(name)) ?? null
}

export interface ModalState {
  open: boolean
  /** O modal está aberto por causa do tutorial (só então o tutorial pode fechá-lo). */
  owns: boolean
}
export interface ModalTransition extends ModalState {
  action: 'open' | 'switch' | 'close' | 'none'
}

/** O que fazer com o Settings ao entrar num passo que pede `tab` (undefined = nenhum modal). */
export function modalTransition(tab: SettingsTab | undefined, state: ModalState): ModalTransition {
  if (tab && !state.open) return { action: 'open', open: true, owns: true }
  if (tab) return { action: 'switch', open: true, owns: state.owns }
  if (state.open && state.owns) return { action: 'close', open: false, owns: false }
  return { action: 'none', ...state }
}

/** O menu "CLIs" fica aberto só enquanto o passo está ancorado no fallback (sem painéis de executor). */
export function wantsMenu(step: TourStep, resolved: string | null): boolean {
  return !!step.menuWhenFallback && resolved !== null && resolved !== step.targets[0]
}
