import type { MessageKey } from './i18n'
import type {
  UpdateErrorCode,
  UpdateInAppReason,
  UpdateInfo,
  UpdateInstallState,
  UpdateInstallStatus,
} from './types'

export type UpdateViewMode = UpdateInstallStatus | 'manual'

export interface UpdateProgressView {
  percent: number | null
  indeterminate: boolean
  label: string
}

export interface UpdateViewModel {
  mode: UpdateViewMode
  canInstallInApp: boolean
  reasonKey: MessageKey | null
  errorKey: MessageKey | null
  primaryAction: 'download' | 'install' | 'retry' | null
  primaryLabelKey: MessageKey | null
  showCancel: boolean
  showManualLink: boolean
  statusKey: MessageKey | null
  progress: UpdateProgressView | null
  runningAgents: number
}

const VALID_STATES = new Set<UpdateInstallStatus>([
  'idle',
  'downloading',
  'verifying',
  'ready',
  'installing',
  'error',
])

const REASON_KEYS: Record<UpdateInAppReason, MessageKey> = {
  dev_mode: 'update.reason.dev_mode',
  unverified: 'update.reason.unverified',
  platform: 'update.reason.platform',
  unsupported_package: 'update.reason.unsupported_package',
  not_writable: 'update.reason.not_writable',
  translocated: 'update.reason.translocated',
}

const ERROR_KEYS: Record<UpdateErrorCode, MessageKey> = {
  network: 'update.error.network',
  too_large: 'update.error.too_large',
  bad_redirect: 'update.error.bad_redirect',
  checksum_mismatch: 'update.error.checksum_mismatch',
  bad_package: 'update.error.bad_package',
  not_writable: 'update.error.not_writable',
  apply_failed: 'update.error.apply_failed',
  cancelled: 'update.error.cancelled',
}

export function reasonKey(reason: UpdateInAppReason | string | null | undefined): MessageKey | null {
  if (!reason) return null
  return REASON_KEYS[reason as UpdateInAppReason] ?? null
}

export function errorKey(code: UpdateErrorCode | string | null | undefined): MessageKey {
  if (!code) return 'update.error.unknown'
  return ERROR_KEYS[code as UpdateErrorCode] ?? 'update.error.unknown'
}

export function formatBytes(bytes: number): string {
  const safe = Number.isFinite(bytes) && bytes > 0 ? bytes : 0
  if (safe < 1024) return `${Math.round(safe)} B`
  const units = ['KB', 'MB', 'GB']
  let val = safe / 1024
  let idx = 0
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024
    idx++
  }
  const decimals = val >= 100 ? 0 : val >= 10 ? 1 : 2
  return `${val.toFixed(decimals)} ${units[idx]}`
}

export function formatProgress(received: number, total: number | null): UpdateProgressView {
  const safeReceived = Number.isFinite(received) && received > 0 ? received : 0
  if (total === null || !Number.isFinite(total) || total <= 0) {
    return {
      percent: null,
      indeterminate: true,
      label: formatBytes(safeReceived),
    }
  }
  const clamped = Math.min(total, safeReceived)
  const percent = Math.round((clamped / total) * 100)
  return {
    percent,
    indeterminate: false,
    label: `${formatBytes(clamped)} / ${formatBytes(total)} (${percent}%)`,
  }
}

export function normalizeInstallState(raw: any): UpdateInstallState {
  const state: UpdateInstallStatus = VALID_STATES.has(raw?.state) ? raw.state : 'idle'
  const received = typeof raw?.received === 'number' && Number.isFinite(raw.received) ? raw.received : 0
  const total = typeof raw?.total === 'number' && Number.isFinite(raw.total) ? raw.total : null
  const error = raw?.error && typeof raw.error.code === 'string' ? { code: raw.error.code } : null
  const running = typeof raw?.running_agents === 'number' && Number.isFinite(raw.running_agents) ? raw.running_agents : 0
  return {
    state,
    version: typeof raw?.version === 'string' ? raw.version : null,
    received,
    total,
    error,
    can_install_in_app: Boolean(raw?.can_install_in_app),
    reason: typeof raw?.reason === 'string' ? (raw.reason as UpdateInAppReason) : null,
    running_agents: running,
  }
}

/** Reducer puro para o evento WS `update_progress`. */
export function applyUpdateProgress(current: UpdateInstallState | null, event: any): UpdateInstallState {
  const base: UpdateInstallState = current ?? {
    state: 'idle',
    version: null,
    received: 0,
    total: null,
    error: null,
    can_install_in_app: false,
    reason: null,
    running_agents: 0,
  }
  const merged = {
    state: event?.state ?? base.state,
    version: event?.version !== undefined ? event.version : base.version,
    received: event?.received !== undefined ? event.received : base.received,
    total: event?.total !== undefined ? event.total : base.total,
    error: event?.error !== undefined ? event.error : null,
    can_install_in_app:
      typeof event?.can_install_in_app === 'boolean' ? event.can_install_in_app : base.can_install_in_app,
    reason: event?.reason !== undefined ? event.reason : base.reason,
    running_agents:
      typeof event?.running_agents === 'number' ? event.running_agents : base.running_agents,
  }
  return normalizeInstallState(merged)
}

/** Decide ações, textos e barra de progresso a exibir no UpdateBanner e no MandatoryUpdateGate. */
export function resolveUpdateView(info: UpdateInfo, install: UpdateInstallState | null): UpdateViewModel {
  const installMatches =
    !install ||
    install.version === info.version ||
    (!install.version && install.state !== 'idle') // idle sem versão é estado velho: info manda
  const activeInstall = installMatches ? install : null
  const rawCanInstall = activeInstall ? activeInstall.can_install_in_app : Boolean(info.can_install_in_app)
  const canInstallInApp = Boolean(info.verified && rawCanInstall)
  const rawReason = !info.verified
    ? (activeInstall?.reason ?? info.reason ?? 'unverified')
    : (activeInstall?.reason ?? info.reason ?? null)
  const runningAgents = activeInstall?.running_agents ?? 0

  if (!canInstallInApp) {
    return {
      mode: 'manual',
      canInstallInApp: false,
      reasonKey: reasonKey(rawReason),
      errorKey: null,
      primaryAction: null,
      primaryLabelKey: null,
      showCancel: false,
      showManualLink: true,
      statusKey: null,
      progress: null,
      runningAgents,
    }
  }

  const mode: UpdateInstallStatus = activeInstall?.state ?? 'idle'
  switch (mode) {
    case 'downloading':
      return {
        mode,
        canInstallInApp: true,
        reasonKey: null,
        errorKey: null,
        primaryAction: null,
        primaryLabelKey: null,
        showCancel: true,
        showManualLink: false,
        statusKey: 'update.downloading',
        progress: formatProgress(activeInstall?.received ?? 0, activeInstall?.total ?? null),
        runningAgents,
      }
    case 'verifying':
      return {
        mode,
        canInstallInApp: true,
        reasonKey: null,
        errorKey: null,
        primaryAction: null,
        primaryLabelKey: null,
        showCancel: false,
        showManualLink: false,
        statusKey: 'update.verifying',
        progress: { percent: 100, indeterminate: true, label: '' },
        runningAgents,
      }
    case 'ready':
      return {
        mode,
        canInstallInApp: true,
        reasonKey: null,
        errorKey: null,
        primaryAction: 'install',
        primaryLabelKey: 'update.restartAndUpdate',
        showCancel: false,
        showManualLink: false,
        statusKey: null,
        progress: null,
        runningAgents,
      }
    case 'installing':
      return {
        mode,
        canInstallInApp: true,
        reasonKey: null,
        errorKey: null,
        primaryAction: null,
        primaryLabelKey: null,
        showCancel: false,
        showManualLink: false,
        statusKey: 'update.installing',
        progress: { percent: 100, indeterminate: true, label: '' },
        runningAgents,
      }
    case 'error':
      return {
        mode,
        canInstallInApp: true,
        reasonKey: null,
        errorKey: errorKey(activeInstall?.error?.code),
        primaryAction: 'retry',
        primaryLabelKey: 'update.retry',
        showCancel: false,
        showManualLink: true,
        statusKey: null,
        progress: null,
        runningAgents,
      }
    case 'idle':
    default:
      return {
        mode: 'idle',
        canInstallInApp: true,
        reasonKey: null,
        errorKey: null,
        primaryAction: 'download',
        primaryLabelKey: 'update.downloadAndInstall',
        showCancel: false,
        showManualLink: false,
        statusKey: null,
        progress: null,
        runningAgents,
      }
  }
}

/** Versão de teste (sufixo de pré-lançamento semver, ex.: 0.9.7-beta.1). */
export const isBetaVersion = (version: string): boolean => /^v?\d+(\.\d+)*-[0-9A-Za-z]/.test(version)
