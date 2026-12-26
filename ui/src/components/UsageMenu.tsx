import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { flushSync } from 'react-dom'
import { Activity, Brain, Cpu, DollarSign, Gauge, Hash, Info, Layers, RefreshCw, TriangleAlert, type LucideIcon } from 'lucide-react'
import type { ProviderQuota, ProviderUsage, QuotaWindow, RateWindow, Workspace } from '../types'
import { isWindowExpired, money, pct, quotaPressure, resetShort, resetsIn, statusLabel, timeAgo, tokens } from '../format'
import { run, useApp } from '../store'
import { cliKind, CLI_LOOK, type CliKind } from '../cli'
import { cssRect, viewport } from '../zoom'
import { translate, useT } from '../i18n'

interface ChipMeter {
  window: QuotaWindow
  label: string
}

function quotaChipLabel(key: string, label: string): string {
  const [prefix, subtype] = (key || '').toLowerCase().split(':')
  if (prefix === 'weekly') return translate('usage.short.weekly')
  if (prefix === 'daily') return translate('usage.short.daily')
  if (prefix === '5h') return '5h'
  if (prefix === 'monthly') {
    if (!subtype || subtype === 'included') return translate('usage.short.monthly')
    if (subtype === 'on-demand') return translate('usage.short.onDemand')
    return subtype.slice(0, 3)
  }
  return (label || prefix).slice(0, 3)
}

function inferWindowKind(key?: string, explicitKind?: string): string | undefined {
  if (explicitKind) return explicitKind
  const prefix = (key ?? '').split(':')[0].toLowerCase()
  if (prefix === '7d') return 'seven_day'
  if (
    prefix === '5h' ||
    prefix === 'five_hour' ||
    prefix === 'weekly' ||
    prefix === 'seven_day' ||
    prefix === 'daily' ||
    prefix === 'monthly'
  ) {
    return prefix
  }
  return undefined
}

function pickWorstWindow(windows: QuotaWindow[]): QuotaWindow {
  const active = windows.filter((w) => !isWindowExpired(w.resets_at))
  const pool = active.length > 0 ? active : windows
  return pool.reduce((max, w) => ((w.used_percentage ?? 0) > (max.used_percentage ?? 0) ? w : max))
}

function selectChipMeters(quota?: ProviderQuota): ChipMeter[] {
  if (!quota?.windows) return []
  const valid = quota.windows.filter((w) => w.used_percentage != null)
  if (valid.length === 0) return []

  // Resumo do backend (agy): grupo mais consumido, com o nome do grupo no título (nunca como se fosse o total).
  if (quota.summary && (quota.summary.weekly || quota.summary['5h'])) {
    const out: ChipMeter[] = []
    for (const [kind, label, name] of [
      ['weekly', translate('usage.short.weekly'), translate('usage.name.weekly')],
      ['5h', '5h', translate('usage.name.5h')],
    ] as const) {
      const e = quota.summary[kind]
      if (!e) continue
      out.push({
        window: {
          key: `${kind}:summary`,
          label: `${name}${e.group ? ` · ${e.group}` : ''}`,
          used_percentage: e.used_percentage,
          resets_at: e.resets_at,
          detail: '',
          kind,
        },
        label,
      })
    }
    return out
  }

  const weeklyWindows = valid.filter((w) => w.key.split(':')[0].toLowerCase() === 'weekly')
  const fiveHourWindows = valid.filter((w) => w.key.split(':')[0].toLowerCase() === '5h')

  const result: ChipMeter[] = []

  // Janela semanal com o MAIOR used_percentage entre os grupos ativos (fallback para expiradas se todas expiraram)
  if (weeklyWindows.length > 0) {
    result.push({ window: pickWorstWindow(weeklyWindows), label: translate('usage.short.weekly') })
  }

  // Janela de 5h com o MAIOR used_percentage entre os grupos ativos (fallback para expiradas se todas expiraram)
  if (fiveHourWindows.length > 0) {
    result.push({ window: pickWorstWindow(fiveHourWindows), label: '5h' })
  }

  // Fallback para provedores com chaves não padronizadas (prioriza janelas ativas)
  if (result.length === 0) {
    const ordered = [...valid.filter((w) => !isWindowExpired(w.resets_at)), ...valid.filter((w) => isWindowExpired(w.resets_at))]
    for (const w of ordered.slice(0, 2)) {
      result.push({ window: w, label: quotaChipLabel(w.key, w.label) })
    }
  }

  return result.slice(0, 2)
}

function quotaGroupName(window: QuotaWindow): string {
  if (window.label.includes(' · ')) {
    return window.label.split(' · ').slice(1).join(' · ').trim()
  }
  const parts = window.key.split(':')
  if (parts.length > 1) {
    return parts.slice(1).join(':')
  }
  return ''
}

/** Rótulo curto (2–3 letras) da janela; o nome completo vai no tooltip (`quotaRowTitle`). */
function quotaRowLabel(window: QuotaWindow): string {
  const [prefix, subtype] = window.key.toLowerCase().split(':')
  if (prefix === 'weekly') return translate('usage.short.weekly')
  if (prefix === '5h') return '5h'
  if (prefix === 'daily') return translate('usage.short.daily')
  if (prefix === 'monthly' && !subtype) return translate('usage.short.monthly')
  if (prefix === 'monthly' && subtype === 'on-demand') return translate('usage.short.onDemand')
  return quotaRowTitle(window).slice(0, 3).toLowerCase()
}

function quotaRowTitle(window: QuotaWindow): string {
  const prefix = window.key.split(':')[0].toLowerCase()
  if (prefix === 'weekly') return translate('usage.name.weekly')
  if (prefix === '5h') return translate('usage.name.5h')
  if (prefix === 'daily') return translate('usage.name.daily')
  const raw = window.label.split(' · ')[0].trim()
  if (prefix === 'monthly') return raw && raw.toLowerCase() !== 'monthly' ? raw : translate('usage.name.monthly')
  return raw.replace(/^Limite\s+(de\s+)?/i, '') || raw
}

function hasTokenTelemetry(kind: CliKind, isClaude: boolean, provUsage?: ProviderUsage | null): boolean {
  if (isClaude) return false
  if (kind === 'agy' || kind === 'cursor' || kind === 'codex') return true
  return Boolean(provUsage && (provUsage.tokens_in > 0 || provUsage.tokens_out > 0 || provUsage.reporting > 0))
}

interface QuotaGroup {
  name: string
  windows: QuotaWindow[]
}

function groupQuotaWindows(windows: QuotaWindow[]): QuotaGroup[] {
  const groups: QuotaGroup[] = []
  const groupMap = new Map<string, QuotaGroup>()

  for (const w of windows) {
    const groupName = quotaGroupName(w)
    let g = groupMap.get(groupName)
    if (!g) {
      g = { name: groupName, windows: [] }
      groupMap.set(groupName, g)
      groups.push(g)
    }
    g.windows.push(w)
  }

  return groups
}

export function Meter({
  label,
  window,
  title,
  windowKind,
  compact = false,
}: {
  label: string
  window?: RateWindow
  title?: string
  windowKind?: string
  compact?: boolean
}) {
  const t = useT()
  const value = window?.used_percentage
  const displayTitle = title ?? label
  const p = quotaPressure(value, window?.resets_at, windowKind)
  const resetText = window?.resets_at ? resetsIn(window.resets_at) : ''
  const tip = window
    ? t('usage.meterUsed', {
        title: displayTitle,
        pct: pct(value),
        reset: resetText ? ` · ${resetText}` : '',
        note: p.note ? ` · ${p.note}` : '',
      })
    : t('usage.meterNoData', { title: displayTitle })
  return (
    <div
      className={`meter meter-${p.level}${p.expired ? ' meter-expired' : ''} ${compact ? 'meter-compact' : ''}`}
      title={tip}
    >
      <span className="meter-label">{label}</span>
      <span className="meter-track">
        <span className="meter-fill" style={{ width: `${Math.min(100, value ?? 0)}%` }} />
      </span>
      <span className="meter-value">{pct(value)}</span>
    </div>
  )
}

/** Linha de cota do popover: rótulo curto, barra, % e reset curto; o texto completo fica no `title`. */
function QuotaRow({
  label,
  title,
  value,
  resetsAt,
  detail,
  windowKind,
}: {
  label: string
  title: string
  value: number | null | undefined
  resetsAt?: number | null
  detail?: string
  windowKind?: string
}) {
  const t = useT()
  const p = quotaPressure(value, resetsAt, windowKind)
  const reset = resetsIn(resetsAt ?? undefined)
  const tip = t('usage.meterUsed', {
    title,
    pct: pct(value),
    reset: reset ? ` · ${reset}` : '',
    note: (p.note ? ` · ${p.note}` : '') + (detail ? ` · ${detail}` : ''),
  })
  return (
    <div className={`qrow meter-${p.level}${p.expired ? ' meter-expired' : ''}`} title={tip}>
      <span className="meter-label">{label}</span>
      <span className="meter-track">
        <span className="meter-fill" style={{ width: `${Math.min(100, value ?? 0)}%` }} />
      </span>
      <span className={`qrow-pct v-${p.level}`}>{pct(value)}</span>
      <span className="qrow-reset">{resetShort(resetsAt)}</span>
    </div>
  )
}

/** Par ícone + número do cabeçalho do cartão. */
function Stat({ icon: Icon, value, title }: { icon: LucideIcon; value: string; title: string }) {
  return (
    <span className="pop-stat" title={title} aria-label={`${title}: ${value}`}>
      <Icon size={12} aria-hidden />
      {value}
    </span>
  )
}

function getShortName(name: string): string {
  const cleaned = name.split(' (')[0].replace(/ (CLI|Agent|Code)$/i, '').trim()
  return cleaned || name.split(' ')[0] || name
}

/**
 * Densidade dos chips na topbar, escolhida pela largura disponível (não por breakpoint fixo,
 * porque depende de quantas IAs estão configuradas):
 * 0 completo · 1 sem o nome · 2 só o medidor mais crítico · 3 um único botão "uso" com popover.
 */
type Density = 0 | 1 | 2 | 3
const ALL = '__all__'
const POP_WIDTH = 340

interface ChipMeterView {
  key: string
  label: string
  title?: string
  kind?: string
  window: RateWindow
}

interface ChipView {
  id: string
  name: string
  look: (typeof CLI_LOOK)[keyof typeof CLI_LOOK]
  active: number
  meters: ChipMeterView[]
  metric: { text: string; muted: boolean; tip: string }
  tip: string
}

const PRESSURE_RANK = { ok: 0, warn: 1, crit: 2 } as const

const meterRank = (m: ChipMeterView) =>
  PRESSURE_RANK[quotaPressure(m.window.used_percentage, m.window.resets_at, m.kind ?? inferWindowKind(m.key)).level]

const worstMeter = (meters: ChipMeterView[]) => {
  const active = meters.filter((m) => !isWindowExpired(m.window.resets_at))
  const pool = active.length > 0 ? active : meters
  return pool.reduce<ChipMeterView | null>((worst, m) => {
    if (!worst) return m
    const rankDiff = meterRank(m) - meterRank(worst)
    if (rankDiff !== 0) return rankDiff > 0 ? m : worst
    return (m.window.used_percentage ?? -1) > (worst.window.used_percentage ?? -1) ? m : worst
  }, null)
}

/** Posição do popover sempre dentro da viewport (laterais e altura com rolagem interna). */
function placePopover(anchorRect: DOMRect) {
  const anchor = cssRect(anchorRect)
  const { width: vw, height: vh } = viewport()
  const width = Math.min(POP_WIDTH, vw - 24)
  const left = Math.max(12, Math.min(anchor.left, vw - width - 12))
  const top = anchor.bottom + 6
  return { top, left, width, maxHeight: Math.max(160, vh - top - 12) }
}
type PopoverPos = ReturnType<typeof placePopover>

/** `before`: itens da topbar que dividem o espaço com os chips (ficam à esquerda deles). */
export function UsageMenu({ before }: { before?: ReactNode }) {
  const t = useT()
  const settings = useApp((s) => s.settings)
  const detected = useApp((s) => s.detected)
  const usage = useApp((s) => s.usage)
  const agents = useApp((s) => s.agents)
  const workspaces = useApp((s) => s.workspaces)
  const workspaceOrder = useApp((s) => s.workspaceOrder)

  const [openProviderId, setOpenProviderId] = useState<string | null>(null)
  const [popoverPos, setPopoverPos] = useState<PopoverPos | null>(null)
  const [updatingIds, setUpdatingIds] = useState<Set<string>>(() => new Set())
  const slotRef = useRef<HTMLDivElement>(null)
  const rowRef = useRef<HTMLDivElement>(null)
  const menuRef = useRef<HTMLDivElement>(null)
  const autoRefreshedRef = useRef<Set<string>>(new Set())
  const [density, setDensity] = useState<Density>(0)

  const handleRefreshQuota = useCallback(async (providerId: string) => {
    setUpdatingIds((prev) => new Set(prev).add(providerId))
    try {
      await run('POST', `/api/providers/${providerId}/quota`)
    } finally {
      setUpdatingIds((prev) => {
        const next = new Set(prev)
        next.delete(providerId)
        return next
      })
    }
  }, [])

  useEffect(() => {
    if (!openProviderId) {
      autoRefreshedRef.current.clear()
      return
    }
    const provQuota = usage?.quota?.[openProviderId]
    if (!provQuota) return

    const nowSec = Date.now() / 1000
    const isStale = nowSec - provQuota.checked_at > 300
    const hasExpiredWindow =
      nowSec - provQuota.checked_at > 15 &&
      (provQuota.windows?.some((w) => isWindowExpired(w.resets_at, nowSec)) ?? false)
    if ((isStale || hasExpiredWindow) && !provQuota.refreshing && !autoRefreshedRef.current.has(openProviderId)) {
      autoRefreshedRef.current.add(openProviderId)
      void handleRefreshQuota(openProviderId)
    }
  }, [openProviderId, usage?.quota, handleRefreshQuota])

  const providers = (settings?.providers ?? []).filter((p) => {
    if (!p.enabled) return false
    if (!detected || !detected.providers) return true
    const d = detected.providers[p.id]
    if (!d) return true
    return d.installed
  })

  useEffect(() => {
    if (!openProviderId) return
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setOpenProviderId(null)
        setPopoverPos(null)
      }
    }
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as HTMLElement | null
      if (target?.closest('.cli-chip') || target?.closest('.usage-collapsed') || target?.closest('.usage-pop')) return
      setOpenProviderId(null)
      setPopoverPos(null)
    }
    const onResize = () => {
      setOpenProviderId(null)
      setPopoverPos(null)
    }
    const onScroll = () => {
      setOpenProviderId(null)
      setPopoverPos(null)
    }

    const menuEl = menuRef.current
    if (menuEl) {
      menuEl.addEventListener('scroll', onScroll, { passive: true })
    }
    window.addEventListener('keydown', onKeyDown)
    window.addEventListener('pointerdown', onPointerDown, true)
    window.addEventListener('resize', onResize)
    return () => {
      if (menuEl) {
        menuEl.removeEventListener('scroll', onScroll)
      }
      window.removeEventListener('keydown', onKeyDown)
      window.removeEventListener('pointerdown', onPointerDown, true)
      window.removeEventListener('resize', onResize)
    }
  }, [openProviderId])

  // Escolhe a maior densidade que cabe no espaço livre da topbar. Roda quando o slot muda de largura
  // ou a fileira muda de conteúdo; flushSync aplica cada tentativa no DOM para medir antes da pintura.
  const hasProviders = providers.length > 0
  useLayoutEffect(() => {
    const slot = slotRef.current
    const row = rowRef.current
    if (!slot || !row || !hasProviders) return
    const fit = () => {
      for (const d of [0, 1, 2, 3] as const) {
        flushSync(() => setDensity(d))
        if (d === 3 || cssRect(row.getBoundingClientRect()).width <= slot.clientWidth + 0.5) break
      }
    }
    const observer = new ResizeObserver(fit)
    observer.observe(slot)
    observer.observe(row)
    return () => observer.disconnect()
  }, [hasProviders])

  if (providers.length === 0) {
    return (
      <div className="usage-slot" ref={slotRef} data-tour="usage">
        <div className="usage-row" ref={rowRef}>
          {before}
          <div className="usage-empty">{t('usage.noAi')}</div>
        </div>
      </div>
    )
  }

  const togglePopover = (id: string, buttonEl: HTMLElement) => {
    if (openProviderId === id) {
      setOpenProviderId(null)
      setPopoverPos(null)
    } else {
      setPopoverPos(placePopover(buttonEl.getBoundingClientRect()))
      setOpenProviderId(id)
    }
  }

  const activeProvider = openProviderId ? providers.find((p) => p.id === openProviderId) : null
  const activeLook = activeProvider ? CLI_LOOK[cliKind(activeProvider.command, activeProvider.adapter)] : null
  const activeProvUsage = activeProvider ? usage?.by_provider?.[activeProvider.id] : null
  const activeOpenAgents = activeProvider
    ? Object.values(agents).filter((a) => workspaces[a.workspace_id]?.open && a.provider_id === activeProvider.id)
    : []
  const activeVersion =
    activeProvider && detected?.providers?.[activeProvider.id]?.version
      ? detected.providers[activeProvider.id].version.startsWith('v')
        ? detected.providers[activeProvider.id].version
        : `v${detected.providers[activeProvider.id].version}`
      : null

  const limits = usage?.rate_limits ?? {}
  const activeIsClaude = activeProvider?.adapter === 'claude'
  const activeIsTokens = Boolean(
    activeProvider && activeLook && hasTokenTelemetry(activeLook.kind, activeIsClaude, activeProvUsage),
  )

  const activeQuota = activeProvider ? usage?.quota?.[activeProvider.id] : null
  const supportsQuota =
    activeLook?.kind === 'agy' || activeLook?.kind === 'cursor' || activeLook?.kind === 'codex'
  const canRefresh = !activeIsClaude && Boolean(activeQuota || supportsQuota)
  const showQuotaSection = canRefresh
  const isUpdating = activeProvider ? updatingIds.has(activeProvider.id) : false
  const isRefreshing = Boolean(activeQuota?.refreshing || isUpdating)
  const quotaGroups = activeQuota ? groupQuotaWindows(activeQuota.windows) : []

  // Custo por workspace filtrando pelos agentes do Claude abertos
  const costByWorkspace: Record<string, number> = {}
  if (activeIsClaude) {
    for (const a of activeOpenAgents) {
      const cost = a.usage?.cost_usd ?? 0
      costByWorkspace[a.workspace_id] = (costByWorkspace[a.workspace_id] ?? 0) + cost
    }
  }
  const openSessionsForClaude = activeIsClaude
    ? workspaceOrder
        .map((id) => workspaces[id])
        .filter((w): w is Workspace =>
          Boolean(w?.open && (activeOpenAgents.some((a) => a.workspace_id === w.id) || (costByWorkspace[w.id] ?? 0) > 0)),
        )
    : []

  const totalCalls = activeIsTokens ? activeOpenAgents.reduce((sum, a) => sum + (a.usage?.calls ?? 0), 0) : 0
  const activeMaxCtx = (() => {
    const v = activeOpenAgents.map((a) => a.usage?.context_pct).filter((x): x is number => typeof x === 'number')
    return v.length > 0 ? Math.max(...v) : null
  })()
  const sourceNote = activeIsClaude
    ? t('usage.source.claude')
    : activeLook?.kind === 'agy'
      ? t('usage.source.agy')
      : activeLook?.kind === 'cursor'
        ? t('usage.source.cursor')
        : activeLook?.kind === 'codex'
          ? t('usage.source.codex')
          : t('usage.source.generic')
  const activeOpenCount = activeProvUsage?.agents ?? activeOpenAgents.length
  const activeActiveCount = activeProvUsage?.active ?? 0

  const chipViews: ChipView[] = providers.map((p) => {
    const look = CLI_LOOK[cliKind(p.command, p.adapter)]
    const provUsage = usage?.by_provider?.[p.id]
    const isClaude = p.adapter === 'claude'
    const provAgents = Object.values(agents).filter((a) => workspaces[a.workspace_id]?.open && a.provider_id === p.id)
    const openClis = provUsage?.agents ?? provAgents.length
    const isTokens = hasTokenTelemetry(look.kind, isClaude, provUsage)
    const totalTokens = (provUsage?.tokens_in ?? 0) + (provUsage?.tokens_out ?? 0)
    const ctxPcts = provAgents.map((a) => a.usage?.context_pct).filter((v): v is number => typeof v === 'number')
    const maxCtx = ctxPcts.length > 0 ? Math.max(...ctxPcts) : null

    const meters: ChipMeterView[] = isClaude
      ? [
          ...(limits.five_hour ? [{ key: '5h', label: '5h', kind: 'five_hour', window: limits.five_hour }] : []),
          ...(limits.seven_day ? [{ key: '7d', label: '7d', kind: 'seven_day', window: limits.seven_day }] : []),
        ]
      : selectChipMeters(usage?.quota?.[p.id]).map(({ window: w, label }, idx) => ({
          key: w.key || String(idx),
          label,
          title: w.label,
          kind: inferWindowKind(w.key, w.kind),
          window: { used_percentage: w.used_percentage ?? undefined, resets_at: w.resets_at ?? undefined },
        }))

    const cliCount = t(openClis === 1 ? 'usage.openClis.one' : 'usage.openClis.other', { count: openClis })
    const clis = { text: openClis > 0 ? `${openClis} cli` : '—', muted: true, tip: cliCount }
    const metric =
      isClaude && (meters.length > 0 || (usage?.today_cost_usd ?? 0) > 0)
        ? { text: money(usage?.today_cost_usd), muted: false, tip: t('usage.todayCostTip', { cost: money(usage?.today_cost_usd) }) }
        : isTokens && (totalTokens > 0 || maxCtx !== null)
          ? {
              text: totalTokens > 0 ? tokens(totalTokens) : pct(maxCtx),
              muted: false,
              tip:
                totalTokens > 0
                  ? t('usage.tokensTip', {
                      tokens: tokens(totalTokens),
                      ctx: maxCtx !== null ? t('usage.tokensCtxPart', { pct: pct(maxCtx) }) : '',
                    })
                  : t('usage.contextTip', { pct: pct(maxCtx) }),
            }
          : clis
    const tip = [
      p.name,
      ...meters.map((m) => {
        const pInfo = quotaPressure(m.window.used_percentage, m.window.resets_at, m.kind ?? inferWindowKind(m.key))
        return t('usage.meterUsed', {
          title: m.title ?? m.label,
          pct: pct(m.window.used_percentage),
          reset: m.window.resets_at ? ` · ${resetsIn(m.window.resets_at)}` : '',
          note: pInfo.note ? ` · ${pInfo.note}` : '',
        })
      }),
      metric.tip,
      ...(metric === clis ? [] : [cliCount]),
      t('usage.clickForDetails'),
    ].join('\n')
    return { id: p.id, name: p.name, look, active: provUsage?.active ?? 0, meters, metric, tip }
  })

  const chip = (c: ChipView, d: Density, inList = false) => {
    const worst = d >= 2 ? worstMeter(c.meters) : null
    return (
      <button
        key={c.id}
        type="button"
        className={`cli-chip ${openProviderId === c.id ? 'active' : ''}`}
        style={{ '--cli': c.look.color } as React.CSSProperties}
        onClick={(e) =>
          togglePopover(c.id, (inList && slotRef.current?.querySelector<HTMLElement>('.usage-collapsed')) || e.currentTarget)
        }
        title={c.tip}
        aria-label={t('usage.detailsAria', { name: c.name })}
      >
        <span
          className={`cli-glyph ${c.look.gradient ? 'gradient' : ''}`}
          style={c.look.gradient ? { backgroundImage: c.look.gradient } : undefined}
        >
          {c.look.glyph}
        </span>
        {d === 0 && <span className="cli-chip-title">{getShortName(c.name)}</span>}
        {c.active > 0 && <span className="cli-chip-active-dot" title={t('usage.workingDotTitle', { count: c.active })} />}
        {worst ? (
          <Meter
            compact
            label={worst.label}
            title={worst.title}
            windowKind={worst.kind ?? inferWindowKind(worst.key)}
            window={worst.window}
          />
        ) : (
          <>
            {d < 2 &&
              c.meters.map((m) => (
                <Meter
                  key={m.key}
                  label={m.label}
                  title={m.title}
                  windowKind={m.kind ?? inferWindowKind(m.key)}
                  window={m.window}
                />
              ))}
            <span className={`cli-chip-metric ${c.metric.muted ? 'muted' : ''}`} title={c.metric.tip}>
              {c.metric.text}
            </span>
          </>
        )}
      </button>
    )
  }

  // Pior % entre todas as IAs, para o botão único em larguras pequenas.
  const worstAll = worstMeter(chipViews.flatMap((c) => c.meters))
  const worstValue = worstAll?.window.used_percentage
  const worstPressure = worstAll
    ? quotaPressure(worstAll.window.used_percentage, worstAll.window.resets_at, worstAll.kind ?? inferWindowKind(worstAll.key))
    : null
  const anyActive = chipViews.some((c) => c.active > 0)

  return (
    <div className="usage-slot" ref={slotRef} data-tour="usage">
      <div className="usage-row" ref={rowRef}>
        {before}
        <div ref={menuRef} className={`usage-menu d-${density}`}>
          {density < 3 ? (
            chipViews.map((c) => chip(c, density))
          ) : (
            <button
              type="button"
              className={`usage-collapsed ${openProviderId ? 'active' : ''}`}
              onClick={(e) => togglePopover(ALL, e.currentTarget)}
              title={t('usage.collapsedTitle', { names: chipViews.map((c) => c.name).join(', ') })}
              aria-label={t('usage.collapsedAria')}
              aria-expanded={openProviderId !== null}
            >
              <Gauge size={15} />
              <span className="usage-collapsed-label">{t('usage.collapsedLabel')}</span>
              {anyActive && <span className="cli-chip-active-dot" />}
              {worstValue != null && worstPressure && (
                <span className={`meter-value v-${worstPressure.level}`}>{pct(worstValue)}</span>
              )}
            </button>
          )}
        </div>
      </div>

      {openProviderId === ALL && popoverPos && (
        <div
          className="usage-pop cli-pop-fixed usage-list-pop"
          role="dialog"
          aria-label={t('usage.listAria')}
          style={{ top: popoverPos.top, left: popoverPos.left, width: popoverPos.width, maxHeight: popoverPos.maxHeight }}
          onClick={(e) => e.stopPropagation()}
        >
          {chipViews.map((c) => chip(c, 0, true))}
        </div>
      )}

      {activeProvider && activeLook && popoverPos && (
        <div
          className="usage-pop cli-pop-fixed"
          role="dialog"
          aria-label={t('usage.providerAria', { name: activeProvider.name })}
          style={
            {
              top: popoverPos.top,
              left: popoverPos.left,
              width: popoverPos.width,
              maxHeight: popoverPos.maxHeight,
              '--cli': activeLook.color,
            } as React.CSSProperties
          }
          onClick={(e) => e.stopPropagation()}
        >
          <div className="cli-pop-head">
            <div className="cli-pop-title" title={activeProvider.name}>
              <span
                className={`cli-glyph ${activeLook.gradient ? 'gradient' : ''}`}
                style={activeLook.gradient ? { backgroundImage: activeLook.gradient } : undefined}
              >
                {activeLook.glyph}
              </span>
              <b>{getShortName(activeProvider.name)}</b>
              {activeVersion && <span className="pop-ver">{activeVersion}</span>}
              <span className="pop-info" role="img" aria-label={t('usage.dataSourceAria')} title={sourceNote}>
                <Info size={12} aria-hidden />
              </span>
            </div>
            {canRefresh && !activeIsClaude && (
              <button
                type="button"
                className="pop-icon-btn"
                onClick={() => handleRefreshQuota(activeProvider.id)}
                disabled={isRefreshing}
                title={t('usage.refreshTitle', {
                  status: activeQuota?.updated_at
                    ? t('usage.refreshUpdatedAgo', { ago: timeAgo(activeQuota.updated_at) })
                    : t('usage.refreshNever'),
                })}
                aria-label={t('usage.refreshAria')}
              >
                <RefreshCw size={13} className={isRefreshing ? 'spin' : ''} />
              </button>
            )}
          </div>

          <div className="pop-stats">
            {activeIsClaude && (
              <>
                <Stat icon={DollarSign} value={money(usage?.today_cost_usd)} title={t('usage.todayCostTitle')} />
                <Stat
                  icon={Layers}
                  value={money(activeProvUsage?.cost_usd ?? 0)}
                  title={[
                    t('usage.openSessionsCostTitle'),
                    ...openSessionsForClaude.map((w) => `${w.slug}: ${money(costByWorkspace[w.id] ?? 0)}`),
                  ].join('\n')}
                />
              </>
            )}
            {activeIsTokens && (
              <Stat
                icon={Hash}
                value={tokens((activeProvUsage?.tokens_in ?? 0) + (activeProvUsage?.tokens_out ?? 0))}
                title={t('usage.openTokensTitle', {
                  inTok: tokens(activeProvUsage?.tokens_in ?? 0),
                  outTok: tokens(activeProvUsage?.tokens_out ?? 0),
                  calls: totalCalls > 0 ? t('usage.openTokensCalls', { count: totalCalls }) : '',
                })}
              />
            )}
            {activeMaxCtx !== null && <Stat icon={Brain} value={pct(activeMaxCtx)} title={t('usage.maxContextTitle')} />}
            <Stat
              icon={activeActiveCount > 0 ? Activity : Cpu}
              value={`${activeActiveCount}/${activeOpenCount}`}
              title={t('usage.clisStatusTitle', {
                open: t(activeOpenCount === 1 ? 'usage.openClis.one' : 'usage.openClis.other', { count: activeOpenCount }),
                active: activeActiveCount,
              })}
            />
          </div>

          {activeIsClaude ? (
            <div className="pop-quota">
              {limits.five_hour || limits.seven_day ? (
                (
                  [
                    ['five_hour', '5h', t('usage.window5hTitle')],
                    ['seven_day', '7d', t('usage.window7dTitle')],
                    ['spend_limit', 'gas', t('usage.spendLimitTitle')],
                  ] as const
                ).map(([key, label, title]) =>
                  limits[key] ? (
                    <QuotaRow
                      key={key}
                      label={label}
                      title={title}
                      value={limits[key]!.used_percentage}
                      resetsAt={limits[key]!.resets_at}
                      windowKind={key}
                    />
                  ) : null,
                )
              ) : (
                <span className="pop-empty" title={t('usage.claudeNoDataTitle')}>
                  {t('usage.noData')}
                </span>
              )}
            </div>
          ) : (
            <>
              {showQuotaSection && (
                <div className="pop-quota">
                  {quotaGroups.length > 0 ? (
                    quotaGroups.map((group, gIdx) => (
                      <div key={group.name || gIdx} className="cli-pop-quota-group">
                        {group.name && <div className="cli-pop-subgroup">{group.name}</div>}
                        {group.windows.map((w, idx) => (
                          <QuotaRow
                            key={w.key || idx}
                            label={quotaRowLabel(w)}
                            title={quotaRowTitle(w)}
                            value={w.used_percentage}
                            resetsAt={w.resets_at}
                            detail={w.detail}
                            windowKind={inferWindowKind(w.key, w.kind)}
                          />
                        ))}
                      </div>
                    ))
                  ) : !activeQuota?.error ? (
                    <span className="pop-empty">{isRefreshing ? t('usage.reading') : t('usage.noData')}</span>
                  ) : null}
                  {activeQuota?.error && (
                    <div className="pop-error" title={activeQuota.error}>
                      <TriangleAlert size={12} aria-hidden />
                      <span>{activeQuota.error}</span>
                    </div>
                  )}
                </div>
              )}

              {activeIsTokens ? (
                activeOpenAgents.length > 0 && (
                  <div className="cli-pop-agents">
                    {activeOpenAgents.slice(0, 8).map((a) => {
                      const tok = (a.usage?.tokens_in ?? 0) + (a.usage?.tokens_out ?? 0)
                      const ctx = a.usage?.context_pct
                      return (
                        <div
                          key={a.id}
                          className="cli-pop-agent"
                          title={`${a.title ? `${a.name}: ${a.title}` : a.name} · ${statusLabel(a.status) || a.status}`}
                        >
                          <span className={`dot dot-${a.status}`} />
                          <span className="ellipsis">{a.name}</span>
                          <span className="pop-num" title={t('usage.contextOccupiedTitle')}>
                            {ctx != null ? pct(ctx) : '—'}
                          </span>
                          <span className="pop-num" title={t('usage.tokensTitle')}>
                            {tok > 0 ? tokens(tok) : '—'}
                          </span>
                        </div>
                      )
                    })}
                    {activeOpenAgents.length > 8 && <span className="pop-empty">+{activeOpenAgents.length - 8}</span>}
                  </div>
                )
              ) : (
                !showQuotaSection && (
                  <span className="pop-empty" title={t('usage.noMetricsTitle', { name: activeProvider.name })}>
                    {t('usage.noMetrics')}
                  </span>
                )
              )}
            </>
          )}
        </div>
      )}
    </div>
  )
}
