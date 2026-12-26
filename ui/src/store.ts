/**
 * Conexão com o backend local do app e o estado compartilhado da interface.
 *
 * Estado estrutural (workspaces, agentes, usage, settings) vive num store externo lido com
 * useSyncExternalStore. A saída dos terminais NÃO passa pelo React: vai direto para o xterm de cada
 * painel por listeners, porque re-renderizar a cada bloco de saída travaria com vários agentes.
 */
import { useSyncExternalStore } from 'react'
import type {
  Agent,
  Detected,
  EffortSpec,
  License,
  LicenseSummary,
  Notice,
  Settings,
  UpdateInfo,
  UpdateInstallState,
  UsageSummary,
  Workspace,
} from './types'
import { resolveLang, setLang, translate } from './i18n'
import { applyUpdateProgress, normalizeInstallState } from './updateFlow'

const UI_TOKEN_KEY = 'geppetto.ui_token'

function resolveUiToken(searchParams: URLSearchParams): string {
  const fromUrl = searchParams.get('token')
  if (fromUrl) {
    try {
      window.sessionStorage?.setItem(UI_TOKEN_KEY, fromUrl)
    } catch {
      /* ignora falha de storage em ambientes restritos */
    }
  }
  if (searchParams.has('token')) {
    searchParams.delete('token')
    const qs = searchParams.toString()
    const clean = `${window.location.pathname ?? '/'}${qs ? `?${qs}` : ''}${window.location.hash ?? ''}`
    try {
      window.history?.replaceState?.(null, '', clean)
    } catch {
      /* ignora falha de history */
    }
  }
  if (fromUrl) return fromUrl
  try {
    return window.sessionStorage?.getItem(UI_TOKEN_KEY) ?? ''
  } catch {
    return ''
  }
}

const params = new URLSearchParams(window.location.search)
export const TOKEN = resolveUiToken(params)
export const BACKEND = (params.get('backend') ?? window.location.origin).replace(/\/$/, '')

export interface AppState {
  connected: boolean
  workspaces: Record<string, Workspace>
  workspaceOrder: string[]
  agents: Record<string, Agent>
  usage: UsageSummary | null
  settings: Settings | null
  settingsPath: string | null
  detected: Detected | null
  /** Taxonomia de tipos de tarefa do catálogo (id → rótulo), vinda do backend. */
  taskTypes: Record<string, string>
  /** Especificação de effort/reasoning por CLI, vinda do backend. */
  cliEfforts: Record<string, EffortSpec>
  notices: Notice[]
  activeWorkspace: string | null
  updateAvailable: UpdateInfo | null
  updateInstall: UpdateInstallState | null
  license: License | null
  licenseLoadError: string | null
  /** O backend tem janela nativa (seletor de pasta / abrir link no navegador). */
  nativeDialogs: boolean
}

let state: AppState = {
  connected: false,
  workspaces: {},
  workspaceOrder: [],
  agents: {},
  usage: null,
  settings: null,
  settingsPath: null,
  detected: null,
  taskTypes: {},
  cliEfforts: {},
  notices: [],
  activeWorkspace: null,
  updateAvailable: null,
  updateInstall: null,
  license: null,
  licenseLoadError: null,
  nativeDialogs: false,
}

const listeners = new Set<() => void>()

function set(patch: Partial<AppState>) {
  state = { ...state, ...patch }
  listeners.forEach((l) => l())
}

export function useApp<T>(selector: (s: AppState) => T): T {
  return useSyncExternalStore(
    (cb) => {
      listeners.add(cb)
      return () => listeners.delete(cb)
    },
    () => selector(state),
  )
}

export const getState = () => state

/**
 * Base aberta (`features.REMOTE_API_ENABLED = False` no backend): sem licença e sem a API remota, então a
 * interface esconde a licença e o envio de relatórios. Desconhecido ou ausente = modo normal.
 */
export const isOpenMode = (s: AppState): boolean => s.license?.required === false

export function setActiveWorkspace(id: string | null) {
  set({ activeWorkspace: id })
  try {
    if (id) localStorage.setItem('geppetto.activeWorkspace', id)
  } catch {
    /* armazenamento indisponível: só não lembra a sessão ativa */
  }
  reportFocusState()
}

let pendingFocus: string | null = null
const focusListeners = new Set<(agentId: string) => void>()

/** Pede à área de trabalho para focar (maximizar/restaurar) o painel do agente (ex.: clique no Palco). */
export function focusAgent(id: string) {
  const agent = state.agents[id]
  if (!agent || agent.hidden || !state.workspaces[agent.workspace_id]?.open) return
  if (state.activeWorkspace !== agent.workspace_id) {
    pendingFocus = id
    setActiveWorkspace(agent.workspace_id)
  } else focusListeners.forEach((l) => l(id))
}

/** A área de trabalho ativa escuta os pedidos de foco; devolve a função de cancelar. */
export function onFocusAgent(listener: (agentId: string) => void, workspaceId?: string): () => void {
  focusListeners.add(listener)
  if (pendingFocus && state.agents[pendingFocus]?.workspace_id === workspaceId) {
    const id = pendingFocus
    pendingFocus = null
    listener(id)
  }
  return () => focusListeners.delete(listener)
}

let noticeSeq = 0
export function notify(text: string, level: Notice['level'] = 'info', report?: Notice['report']) {
  const notice: Notice = { id: ++noticeSeq, level, text, report }
  set({ notices: [...state.notices, notice].slice(-5) })
  window.setTimeout(() => set({ notices: state.notices.filter((n) => n.id !== notice.id) }), level === 'info' ? 4500 : level === 'error' ? 15000 : 9000)
}

// ------------------------------------------------------------------------------ terminais
type OutputListener = (data: string, replay: boolean) => void
const outputListeners = new Map<string, Set<OutputListener>>()
// seq do último bloco já entregue a cada terminal; blocos 'out' com seq <= isso são repetidos.
const deliveredSeq = new Map<string, number>()

export function onTerminalOutput(agentId: string, listener: OutputListener): () => void {
  let set = outputListeners.get(agentId)
  if (!set) outputListeners.set(agentId, (set = new Set()))
  set.add(listener)
  return () => {
    set!.delete(listener)
    if (set!.size === 0) outputListeners.delete(agentId)
  }
}

function emitOutput(agentId: string, data: string, replay: boolean) {
  outputListeners.get(agentId)?.forEach((l) => l(data, replay))
}

// ------------------------------------------------------------------------------ WebSocket
let socket: WebSocket | null = null
let retry = 0

function send(msg: unknown) {
  if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify(msg))
}

export const terminalInput = (id: string, data: string) => send({ type: 'input', id, data })
export const terminalResize = (id: string, rows: number, cols: number) => send({ type: 'resize', id, rows, cols })
export function reportFocusState() {
  const focused = typeof document !== 'undefined' ? document.hasFocus() && document.visibilityState === 'visible' : true
  send({ type: 'focus', focused, workspace_id: state.activeWorkspace })
}

if (typeof window !== 'undefined') {
  window.addEventListener('focus', reportFocusState)
  window.addEventListener('blur', reportFocusState)
  window.addEventListener('pageshow', reportFocusState)
  window.addEventListener('pagehide', reportFocusState)
  document.addEventListener('visibilitychange', reportFocusState)
}
export function terminalAttach(id: string) {
  deliveredSeq.set(id, Number.MAX_SAFE_INTEGER) // segura a saída ao vivo até o replay chegar
  send({ type: 'attach', id })
}

function toUpdateInfo(raw: any): UpdateInfo {
  return {
    version: raw.version,
    url: raw.url,
    verified: raw.verified === true,
    sha256: raw.sha256 || undefined,
    download_url: raw.download_url || undefined,
    notes_url: raw.notes_url || undefined,
    released_at: raw.released_at ?? undefined,
    min_supported: raw.min_supported || undefined,
    current_supported: typeof raw.current_supported === 'boolean' ? raw.current_supported : undefined,
    can_install_in_app: typeof raw.can_install_in_app === 'boolean' ? raw.can_install_in_app : undefined,
    reason: typeof raw.reason === 'string' ? raw.reason : null,
  }
}

function handle(msg: any) {
  switch (msg.type) {
    case 'snapshot': {
      const workspaces: Record<string, Workspace> = {}
      msg.workspaces.forEach((w: Workspace) => (workspaces[w.id] = w))
      const agents: Record<string, Agent> = {}
      msg.agents.forEach((a: Agent) => (agents[a.id] = a))
      const order = msg.workspaces.map((w: Workspace) => w.id)
      let remembered: string | null = null
      try {
        remembered = localStorage.getItem('geppetto.activeWorkspace')
      } catch {
        remembered = null
      }
      const isOpen = (id: string | null) => Boolean(id && workspaces[id]?.open)
      const active = isOpen(state.activeWorkspace)
        ? state.activeWorkspace
        : isOpen(remembered)
          ? remembered
          : (order.find(isOpen) ?? null)
      let nextLicense = state.license
      if (msg.license) {
        const snapLic = msg.license as LicenseSummary
        if (!nextLicense) {
          nextLicense = {
            machine_id: null,
            installed: snapLic.status !== 'none',
            valid: snapLic.status === 'active',
            status: snapLic.status,
            plan: snapLic.plan ?? null,
            required: snapLic.required,
            email: null,
            lid: null,
            seats: null,
            ent: null,
            iat: null,
            nbf: null,
            exp: snapLic.exp ?? null,
            remote_status: null,
            checked_at: null,
            error: null,
          }
          void refreshLicense()
        } else if (
          nextLicense.status !== snapLic.status ||
          nextLicense.plan !== snapLic.plan ||
          nextLicense.exp !== snapLic.exp ||
          (nextLicense.required ?? true) !== (snapLic.required ?? true)
        ) {
          nextLicense = {
            ...nextLicense,
            status: snapLic.status,
            valid: snapLic.status === 'active',
            installed: snapLic.status !== 'none',
            plan: snapLic.plan ?? nextLicense.plan,
            required: snapLic.required,
            exp: snapLic.exp ?? nextLicense.exp,
          }
          void refreshLicense()
        }
      }
      if (msg.settings?.general) {
        setLang(resolveLang(msg.settings.general.language))
      }
      set({
        workspaces,
        workspaceOrder: order,
        agents,
        usage: msg.usage,
        settings: msg.settings,
        settingsPath: msg.settings_path ?? null,
        detected: msg.detected,
        taskTypes: msg.task_types ?? {},
        cliEfforts: msg.cli_efforts ?? {},
        activeWorkspace: active,
        nativeDialogs: Boolean(msg.native_dialogs),
        ...(nextLicense !== state.license ? { license: nextLicense } : {}),
        ...(msg.update_available?.version ? { updateAvailable: toUpdateInfo(msg.update_available) } : {}),
      })
      // Terminais já montados re-anexam (reconexão): o replay reconstrói a tela inteira.
      if (!msg.relang) outputListeners.forEach((_, id) => terminalAttach(id)) // troca de idioma não refaz os terminais
      break
    }
    case 'workspace': {
      const w: Workspace = msg.workspace
      const order = state.workspaceOrder.includes(w.id) ? state.workspaceOrder : [...state.workspaceOrder, w.id]
      set({ workspaces: { ...state.workspaces, [w.id]: w }, workspaceOrder: order })
      if (w.open && !state.activeWorkspace) setActiveWorkspace(w.id)
      // Sessão encerrada deixa de ser a ativa: vai para outra aberta.
      if (!w.open && state.activeWorkspace === w.id)
        setActiveWorkspace(order.find((id) => state.workspaces[id]?.open) ?? null)
      break
    }
    case 'workspace_removed': {
      const { [msg.id]: _removed, ...rest } = state.workspaces
      const order = state.workspaceOrder.filter((id) => id !== msg.id)
      set({ workspaces: rest, workspaceOrder: order })
      if (state.activeWorkspace === msg.id) setActiveWorkspace(order.find((id) => rest[id]?.open) ?? null)
      break
    }
    case 'agent':
      set({ agents: { ...state.agents, [msg.agent.id]: msg.agent } })
      break
    case 'agent_removed': {
      const { [msg.id]: _removed, ...rest } = state.agents
      set({ agents: rest })
      break
    }
    case 'usage':
      set({ usage: msg.usage })
      break
    case 'settings':
      if (msg.settings?.general) {
        setLang(resolveLang(msg.settings.general.language))
      }
      set({ settings: msg.settings })
      break
    case 'detected':
      set({ detected: msg.detected })
      break
    case 'update_available':
      set({ updateAvailable: msg.version ? toUpdateInfo(msg) : null }) // sem versão = aviso retirado (troca de canal)
      if (msg.version) void refreshUpdate() // capacidade de instalação pode ter ficado velha (UI abriu antes do update)
      break
    case 'pick_folder_result':
      pendingPicks.get(msg.id)?.({ path: msg.path ?? null, error: msg.error ?? null })
      break
    case 'update_progress':
      set({ updateInstall: applyUpdateProgress(state.updateInstall, msg) })
      break
    case 'license':
      // O evento só traz um resumo (status, plano, exp): o estado completo vem do GET.
      void refreshLicense()
      break
    case 'notice':
      notify(msg.text, msg.level)
      break
    case 'replay':
      deliveredSeq.set(msg.id, msg.seq)
      emitOutput(msg.id, msg.data, true)
      break
    case 'out': {
      const last = deliveredSeq.get(msg.id) ?? 0
      if (msg.seq <= last) break
      deliveredSeq.set(msg.id, msg.seq)
      emitOutput(msg.id, msg.data, false)
      break
    }
  }
}

export function connect() {
  void refreshLicense()
  void refreshUpdate()
  const url = `${BACKEND.replace(/^http/, 'ws')}/ws?token=${encodeURIComponent(TOKEN)}`
  socket = new WebSocket(url)
  socket.onopen = () => {
    retry = 0
    set({ connected: true })
    reportFocusState()
    void refreshLicense()
    void refreshUpdate()
  }
  socket.onmessage = (ev) => handle(JSON.parse(ev.data))
  socket.onclose = () => {
    set({ connected: false })
    const delay = Math.min(5000, 300 * 2 ** retry++)
    window.setTimeout(connect, delay)
  }
}

// ------------------------------------------------------------------------------ REST
/** Pede ao backend os textos sujeitos a idioma que só vêm no snapshot (tipos de tarefa, notas de effort). */
export async function refreshLocalized(language: string): Promise<void> {
  try {
    const r = await api<{ task_types?: Record<string, string>; cli_efforts?: Record<string, EffortSpec> }>(
      'GET',
      `/api/localized?language=${encodeURIComponent(language)}`,
    )
    set({ taskTypes: r.task_types ?? {}, cliEfforts: r.cli_efforts ?? {} })
  } catch {
    /* sem backend ainda: o próximo snapshot traz os textos */
  }
}

export async function api<T = any>(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const res = await fetch(`${BACKEND}${path}`, {
    signal,
    method,
    headers: { Authorization: `Bearer ${TOKEN}`, 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const data = await res.json().catch(() => null)
  if (!res.ok) {
    const detail = data && data.detail
    // `detail` pode ser texto ou um objeto estruturado ({code, message}, ex.: PUT /api/license).
    const message = typeof detail === 'string' ? detail : detail && typeof detail.message === 'string' ? detail.message : `HTTP ${res.status}`
    throw new ApiError(message, detail)
  }
  return data as T
}

/** Erro de `api()`: `detail` guarda o corpo estruturado do erro quando o backend manda um. */
export class ApiError extends Error {
  detail: unknown
  constructor(message: string, detail?: unknown) {
    super(message)
    this.detail = detail
  }
}

/** Relê o status; falhas iniciais permitem tentar novamente. */
export async function refreshLicense(): Promise<License | null> {
  set({ licenseLoadError: null })
  try {
    const license = await api<License>('GET', '/api/license', undefined, AbortSignal.timeout(15_000))
    if (!license || !['none', 'active', 'expired', 'revoked', 'released', 'invalid'].includes(license.status)) {
      throw new Error(translate('license.invalidResponse'))
    }
    set({ license, licenseLoadError: null })
    return license
  } catch {
    set({ licenseLoadError: translate('license.loadError') })
    return null
  }
}

export function setLicense(license: License) {
  set({ license, licenseLoadError: null })
}

export async function refreshUpdate(): Promise<void> {
  try {
    const data = await api<{ available?: any; install?: UpdateInstallState }>('GET', '/api/update')
    const patch: Partial<AppState> = {}
    if (data?.install) patch.updateInstall = normalizeInstallState(data.install)
    if (data?.available?.version) patch.updateAvailable = toUpdateInfo(data.available)
    if (Object.keys(patch).length > 0) set(patch)
  } catch {
    /* backend pode ainda não estar pronto */
  }
}

export async function downloadUpdate(): Promise<UpdateInstallState | null> {
  try {
    const install = normalizeInstallState(await api<UpdateInstallState>('POST', '/api/update/download'))
    set({ updateInstall: install })
    return install
  } catch (err) {
    notify(err instanceof Error ? err.message : String(err), 'error')
    return null
  }
}

export async function cancelUpdate(): Promise<UpdateInstallState | null> {
  try {
    const install = normalizeInstallState(await api<UpdateInstallState>('POST', '/api/update/cancel'))
    set({ updateInstall: install })
    return install
  } catch (err) {
    notify(err instanceof Error ? err.message : String(err), 'error')
    return null
  }
}

export async function installUpdate(): Promise<UpdateInstallState | null> {
  try {
    const install = normalizeInstallState(await api<UpdateInstallState>('POST', '/api/update/install', { confirm: true }))
    set({ updateInstall: install })
    return install
  } catch (err) {
    notify(err instanceof Error ? err.message : String(err), 'error')
    return null
  }
}

/**
 * Liga/desliga o Remote Control do Claude Code num orquestrador. Otimista: o switch muda na hora e
 * volta ao valor anterior (com aviso) se o backend recusar.
 */
export async function setRemoteControl(agentId: string, enabled: boolean): Promise<void> {
  const before = state.agents[agentId]
  if (!before) return
  const previous = !!before.remote_control
  set({ agents: { ...state.agents, [agentId]: { ...before, remote_control: enabled } } })
  try {
    const agent = await api<Agent>('POST', `/api/agents/${agentId}/remote-control`, { enabled })
    set({ agents: { ...state.agents, [agentId]: agent } })
  } catch (err) {
    const current = state.agents[agentId]
    if (current) set({ agents: { ...state.agents, [agentId]: { ...current, remote_control: previous } } })
    notify(err instanceof Error ? err.message : String(err), 'error')
  }
}

/** Chama a API e mostra o erro como aviso em vez de lançar. */
export async function run<T = any>(method: string, path: string, body?: unknown): Promise<T | null> {
  try {
    return await api<T>(method, path, body)
  } catch (err) {
    notify(err instanceof Error ? err.message : String(err), 'error')
    return null
  }
}

// ------------------------------------------------------------------------------ nativo
// Diálogos nativos vão pela API local autenticada: a CSP (sem 'unsafe-eval') impede a ponte JS do pywebview.

/** `path` null + `error` null = usuário cancelou; `error` preenchido = o seletor nativo falhou. */
export interface PickFolderResult {
  path: string | null
  error: string | null
}

const PICK_TIMEOUT_MS = 15 * 60 * 1000
const pendingPicks = new Map<string, (r: PickFolderResult) => void>()

/** O POST responde na hora com um `id`; o resultado chega pelo WS (`pick_folder_result`). */
export async function pickFolder(): Promise<PickFolderResult> {
  try {
    const r = await api<{ id: string | null; error: string | null }>('POST', '/api/native/pick-folder')
    if (r.error === 'busy') return { path: null, error: null } // já há um seletor aberto: ignora em silêncio
    if (!r.id) return { path: null, error: r.error ?? null }
    const id = r.id
    return await new Promise<PickFolderResult>((resolve) => {
      const timer = setTimeout(() => {
        pendingPicks.delete(id)
        resolve({ path: null, error: null }) // teto de segurança: trata como cancelado
      }, PICK_TIMEOUT_MS)
      pendingPicks.set(id, (res) => {
        clearTimeout(timer)
        pendingPicks.delete(id)
        resolve(res)
      })
    })
  } catch (err) {
    return { path: null, error: err instanceof Error ? err.message : String(err) }
  }
}

export const hasNativeDialogs = () => state.nativeDialogs
