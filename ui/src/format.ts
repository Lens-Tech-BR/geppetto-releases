import type { AgentStatus, CatalogCard, Detected, Detection, EffortSpec, Provider } from './types'
import { api, hasNativeDialogs } from './store'
import { getLang, translate, type MessageKey } from './i18n'

const STATUS_KEYS: Record<AgentStatus, MessageKey> = {
  waiting: 'format.status.waiting',
  queued: 'format.status.queued',
  starting: 'format.status.starting',
  running: 'format.status.running',
  idle: 'format.status.idle',
  exited: 'format.status.exited',
  failed: 'format.status.failed',
  blocked: 'format.status.blocked',
  killed: 'format.status.killed',
}

export function statusLabel(status: AgentStatus): string {
  const key = STATUS_KEYS[status]
  return key ? translate(key) : status
}

const SPEED_KEYS: Record<string, MessageKey> = {
  slow: 'format.speed.slow',
  moderate: 'format.speed.moderate',
  fast: 'format.speed.fast',
  fastest: 'format.speed.fastest',
}

export function speedLabel(speed: string): string {
  const key = SPEED_KEYS[speed]
  return key ? translate(key) : speed
}

const DIFFICULTY_KEYS: Record<string, MessageKey> = {
  low: 'format.difficulty.low',
  medium: 'format.difficulty.medium',
  high: 'format.difficulty.high',
}

export function difficultyLabel(difficulty: string): string {
  const key = DIFFICULTY_KEYS[difficulty]
  return key ? translate(key) : difficulty
}

const COST_KEYS: Record<number, MessageKey> = {
  1: 'format.cost.1',
  2: 'format.cost.2',
  3: 'format.cost.3',
  4: 'format.cost.4',
  5: 'format.cost.5',
}

export function costLabel(tier: number): string {
  const key = COST_KEYS[tier]
  return key ? translate(key) : String(tier)
}

export function formatUsdRate(v: number): string {
  if (!Number.isFinite(v)) return '—'
  if (Math.abs(v - Math.round(v)) < 1e-6) return `$${Math.round(v)}`
  const fixed = v.toFixed(2)
  return getLang() === 'pt-BR' ? `$${fixed.replace('.', ',')}` : `$${fixed}`
}

export function formatTokenPrice(price?: [number, number] | null, priceNote?: string): string {
  if (price && price.length >= 2) {
    return `${formatUsdRate(price[0])} / ${formatUsdRate(price[1])} · 1M tok`
  }
  if (priceNote) {
    const lower = priceNote.toLowerCase()
    if (lower.includes('incluso') || lower.includes('sem cobrança') || lower.includes('sem custo') || lower.includes('included') || lower.includes('free')) {
      return translate('format.price.included')
    }
    return translate('format.price.variable')
  }
  return translate('format.price.estimated')
}

export function formatTokenPriceDetail(price?: [number, number] | null, blended?: number | null, priceNote?: string): string {
  if (price && price.length >= 2) {
    const base = translate('format.price.detailBase', { inRate: formatUsdRate(price[0]), outRate: formatUsdRate(price[1]) })
    const blendPart = blended != null ? translate('format.price.detailBlend', { rate: formatUsdRate(blended) }) : ''
    const quotaPart = translate('format.price.detailQuota')
    return `${base}${blendPart}${quotaPart}${priceNote ? `\n${priceNote}` : ''}`
  }
  return priceNote || translate('format.price.detailNone')
}

export function formatBenchmarkDetail(avg?: number | null, benchmarks?: CatalogCard['benchmarks']): string {
  if (avg == null) return translate('format.bench.none')
  const parts: string[] = []
  if (benchmarks?.terminal != null) parts.push(translate('format.bench.terminal', { score: benchmarks.terminal }))
  if (benchmarks?.swe_pro != null) parts.push(translate('format.bench.swe', { score: benchmarks.swe_pro }))
  if (benchmarks?.livebench != null) parts.push(translate('format.bench.live', { score: benchmarks.livebench }))
  return [
    translate('format.bench.avg', { avg: Math.round(avg) }),
    ...parts,
    translate('format.bench.footer'),
  ].join('\n')
}

export const hasTerminal = (status: AgentStatus, startedAt: number | null) =>
  startedAt !== null && !['waiting', 'queued'].includes(status)

export function money(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—'
  return value < 10 ? `$${value.toFixed(2)}` : `$${value.toFixed(0)}`
}

export function pct(value: number | null | undefined): string {
  return value === null || value === undefined ? '—' : `${Math.round(value)}%`
}

export function tokens(value: number | null | undefined): string {
  if (!value) return '0'
  return value >= 1000 ? `${(value / 1000).toFixed(value >= 100000 ? 0 : 1)}k` : String(value)
}

export function elapsed(from: number | null, to?: number | null): string {
  if (!from) return ''
  const secs = Math.max(0, Math.round((to ?? Date.now() / 1000) - from))
  if (secs < 60) return `${secs}s`
  const m = Math.floor(secs / 60)
  if (m < 60) return `${m}m${String(secs % 60).padStart(2, '0')}`
  return `${Math.floor(m / 60)}h${String(m % 60).padStart(2, '0')}`
}

export function timeAgo(epoch: number | null | undefined): string {
  if (!epoch) return ''
  const secs = Math.max(0, Math.round(Date.now() / 1000 - epoch))
  if (secs < 60) return `${secs}s`
  const m = Math.floor(secs / 60)
  if (m < 60) return `${m}min`
  const h = Math.floor(m / 60)
  if (h < 24) return `${h}h`
  return `${Math.floor(h / 24)}d`
}

export function resetsIn(epoch?: number): string {
  if (!epoch) return ''
  const secs = epoch - Date.now() / 1000
  if (secs <= 0) return translate('format.resetsIn.renewing')
  const h = Math.floor(secs / 3600)
  const m = Math.floor((secs % 3600) / 60)
  if (h >= 24) return translate('format.resetsIn.days', { days: Math.floor(h / 24), hours: h % 24 })
  return h > 0
    ? translate('format.resetsIn.hours', { hours: h, mins: String(m).padStart(2, '0') })
    : translate('format.resetsIn.mins', { mins: m })
}

const WEEKDAY_KEYS: readonly MessageKey[] = [
  'format.weekday.0',
  'format.weekday.1',
  'format.weekday.2',
  'format.weekday.3',
  'format.weekday.4',
  'format.weekday.5',
  'format.weekday.6',
]

/** Reset curto para medidores: "↻ 2h13", "↻ 40min", "↻ renov." ou, a partir de 24 h, o dia da semana ("↻ seg"). */
export function resetShort(epoch?: number | null): string {
  if (!epoch || epoch <= 0) return ''
  const secs = epoch - Date.now() / 1000
  if (secs <= 0) return translate('format.resetShort.renewing')
  if (secs >= 86400) return `↻ ${translate(WEEKDAY_KEYS[new Date(epoch * 1000).getDay()])}`
  const h = Math.floor(secs / 3600)
  const m = Math.floor((secs % 3600) / 60)
  return h > 0 ? `↻ ${h}h${String(m).padStart(2, '0')}` : `↻ ${m}min`
}

export function level(value: number | null | undefined): 'ok' | 'warn' | 'crit' {
  if (value === null || value === undefined) return 'ok'
  return value >= 90 ? 'crit' : value >= 70 ? 'warn' : 'ok'
}

export function isWindowExpired(resetsAt?: number | null, nowSec = Date.now() / 1000): boolean {
  if (resetsAt == null || !Number.isFinite(resetsAt) || resetsAt <= 0) return false
  return resetsAt <= nowSec
}

const WINDOW_DURATION_SEC: Record<string, number> = {
  '5h': 18000,
  five_hour: 18000,
  daily: 86400,
  weekly: 604800,
  seven_day: 604800,
  '7d': 604800,
  monthly: 2592000,
}

export interface QuotaPressure {
  level: 'ok' | 'warn' | 'crit'
  expired: boolean
  note: string
}

export function quotaPressure(
  value: number | null | undefined,
  resetsAt?: number | null,
  kind?: string,
  nowSec = Date.now() / 1000,
): QuotaPressure {
  if (isWindowExpired(resetsAt, nowSec)) {
    return { level: 'ok', expired: true, note: translate('format.quota.renewed') }
  }
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return { level: 'ok', expired: false, note: '' }
  }

  const remaining =
    resetsAt != null && Number.isFinite(resetsAt) && resetsAt > nowSec ? resetsAt - nowSec : null
  const duration = kind ? (WINDOW_DURATION_SEC[kind.toLowerCase()] ?? null) : null
  const elapsedFrac =
    duration !== null && remaining !== null ? Math.max(0, Math.min(1, 1 - remaining / duration)) : null
  const projected =
    elapsedFrac !== null ? (elapsedFrac > 0 ? value / elapsedFrac : value > 0 ? Infinity : 0) : null

  if (value >= 90) {
    return {
      level: 'crit',
      expired: false,
      note: elapsedFrac !== null && elapsedFrac < 0.5 ? translate('format.quota.highPace') : translate('format.quota.critical'),
    }
  }
  if (value >= 85 && remaining !== null && remaining > 900) {
    return {
      level: 'crit',
      expired: false,
      note: elapsedFrac !== null && elapsedFrac < 0.5 ? translate('format.quota.highPace') : translate('format.quota.highBeforeReset'),
    }
  }
  if (value >= 75 && elapsedFrac !== null && elapsedFrac < 0.5) {
    return { level: 'crit', expired: false, note: translate('format.quota.highPace') }
  }
  if (value >= 70 && elapsedFrac !== null && elapsedFrac >= 0.85) {
    return { level: 'ok', expired: false, note: translate('format.quota.nearResetMargin') }
  }
  if (value >= 70) {
    return { level: 'warn', expired: false, note: translate('format.quota.elevated') }
  }
  if (value >= 55 && elapsedFrac !== null && elapsedFrac < 0.3 && projected !== null && projected >= 115) {
    return { level: 'warn', expired: false, note: translate('format.quota.earlyPace') }
  }

  return { level: 'ok', expired: false, note: '' }
}

/** Modelos oferecidos para uma IA: os que o CLI instalado listou + os configurados à mão. */
export function modelOptions(provider: Provider | undefined, detected: Detected | null): string[] {
  if (!provider) return []
  return [...new Set([...(detectionOf(provider.id, detected)?.models ?? []), ...provider.models])]
}

/** Detecção de uma IA configurada, ou do preset de mesmo id (IA recém-adicionada, ainda não salva). */
export function detectionOf(id: string, detected: Detected | null): Detection | undefined {
  return detected?.providers[id] ?? detected?.presets.find((p) => p.id === id)?.detection
}

/** Ainda não tem terminal vivo e pode ser reaberto. */
export const isClosed = (status: AgentStatus) => ['exited', 'failed', 'killed'].includes(status)

export function when(epoch: number | null | undefined): string {
  if (!epoch) return ''
  return new Date(epoch * 1000).toLocaleString(getLang(), { dateStyle: 'short', timeStyle: 'short' })
}

export function slugify(text: string): string {
  return text
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 40)
}

/** Copia texto para a área de transferência (com fallback para webviews sem a API assíncrona). */
export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    try {
      const area = document.createElement('textarea')
      area.value = text
      area.style.position = 'fixed'
      area.style.opacity = '0'
      document.body.appendChild(area)
      area.select()
      const ok = document.execCommand('copy')
      area.remove()
      return ok
    } catch {
      return false
    }
  }
}

export const REASONING_LEVELS = ['none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max', 'ultra'] as const
const LEVEL_SUFFIX_RE = /^(.+)-(none|minimal|low|medium|high|xhigh|max|ultra)$/

export function splitModelLevel(model: string): { base: string; level: string | null } {
  const m = LEVEL_SUFFIX_RE.exec(model)
  return m ? { base: m[1], level: m[2] } : { base: model, level: null }
}

export function joinModelLevel(base: string, level: string | null): string {
  if (!level || base === 'default') return base
  return `${base}-${level}`
}

export interface GroupedModels {
  bases: string[]
  levelsByBase: Record<string, string[]>
  hasUnsuffixed: Record<string, boolean>
}

export function groupModelsByBase(options: string[]): GroupedModels {
  const bases: string[] = []
  const levelsByBase: Record<string, string[]> = {}
  const hasUnsuffixed: Record<string, boolean> = {}
  const order = new Map<string, number>(REASONING_LEVELS.map((l, idx) => [l, idx]))

  for (const opt of options) {
    if (!opt) continue
    if (opt === 'default') {
      if (!bases.includes('default')) bases.push('default')
      continue
    }
    const { base, level } = splitModelLevel(opt)
    if (!bases.includes(base)) bases.push(base)
    if (level) {
      const list = (levelsByBase[base] ??= [])
      if (!list.includes(level)) {
        list.push(level)
        list.sort((a, b) => (order.get(a) ?? 99) - (order.get(b) ?? 99))
      }
    } else {
      hasUnsuffixed[base] = true
    }
  }
  return { bases, levelsByBase, hasUnsuffixed }
}

const KNOWN_CLI_STEMS: Record<string, string> = {
  agy: 'agy',
  gemini: 'gemini',
  codex: 'codex',
  'cursor-agent': 'cursor',
  agent: 'cursor',
}

const EFFORT_NOTE_KEYS: Record<string, MessageKey> = {
  claude: 'format.effort.claude',
  codex: 'format.effort.codex',
  agy: 'format.effort.agy',
  cursor: 'format.effort.cursor',
  gemini: 'format.effort.gemini',
  generic: 'format.effort.generic',
}

export function cliEffortNote(cliKey: string, fallbackNote?: string): string {
  const key = EFFORT_NOTE_KEYS[cliKey]
  return key ? translate(key) : (fallbackNote || translate('format.effort.generic'))
}

export const DEFAULT_CLI_EFFORTS: Record<string, EffortSpec> = {
  claude: { mode: 'flag', label: 'Effort', levels: ['low', 'medium', 'high', 'xhigh', 'max'], flag: '--effort={level}', note: '' },
  codex: { mode: 'flag', label: 'Reasoning', levels: ['minimal', 'low', 'medium', 'high', 'xhigh', 'max', 'ultra'], flag: '--reasoning {level} | -c model_reasoning_effort={level}', note: '' },
  agy: { mode: 'model_suffix', label: 'Reasoning', levels: ['low', 'medium', 'high', 'xhigh', 'max'], flag: '', note: '' },
  cursor: { mode: 'model_suffix', label: 'Reasoning', levels: ['minimal', 'low', 'medium', 'high', 'xhigh', 'max'], flag: '', note: '' },
  gemini: { mode: 'none', label: 'Reasoning', levels: [], flag: '', note: '' },
  generic: { mode: 'none', label: 'Reasoning', levels: [], flag: '', note: '' },
}

export function resolveCliKey(provider: Provider | undefined, cliEfforts?: Record<string, EffortSpec>): string {
  if (!provider) return 'generic'
  if (provider.adapter === 'claude') return 'claude'
  const name = (provider.command.trim().split(/[\\/]/).pop() ?? '').toLowerCase()
  const stem = name.replace(/\.(exe|cmd|bat)$/, '')
  if (stem in KNOWN_CLI_STEMS) return KNOWN_CLI_STEMS[stem]
  const known = cliEfforts && Object.keys(cliEfforts).length > 0 ? cliEfforts : DEFAULT_CLI_EFFORTS
  return provider.id in known ? provider.id : 'generic'
}

function idSlug(text: string): string {
  return text
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9.-]+/g, '-')
    .replace(/^-+|-+$/g, '')
}

export function profileIdFor(providerId: string, model: string, effort = ''): string {
  const m = (model || '').trim().toLowerCase() || 'default'
  const e = (effort || '').trim().toLowerCase()
  const parts = [providerId, m]
  if (e && splitModelLevel(m).level !== e) {
    parts.push(e)
  }
  return parts.map(idSlug).filter(Boolean).join('-') || 'perfil'
}

export function assignProfileIds(
  profiles: ReadonlyArray<{ provider: string; model: string; effort?: string }>,
): string[] {
  const used = new Set<string>()
  return profiles.map((prof) => {
    const base = profileIdFor(prof.provider, prof.model, prof.effort)
    let next = base
    let n = 2
    while (used.has(next)) {
      next = `${base}-${n}`
      n += 1
    }
    used.add(next)
    return next
  })
}

/** URL do portal do cliente (geração/ativação de licença). */
export const PORTAL_URL = 'https://geppetto.lenstech.com.br/painel'

/** Abre um link no navegador do sistema pela API local (window.open não funciona no WKWebView/WebView2). */
export function openExternal(url: string): void {
  if (hasNativeDialogs()) {
    void api('POST', '/api/native/open-url', { url }).catch(() => {})
    return
  }
  window.open(url, '_blank', 'noopener,noreferrer')
}
