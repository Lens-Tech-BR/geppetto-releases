/** Habblaud's procedural art, Geppetto's live multi-workspace office. */
import { useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Maximize2 } from 'lucide-react'
import { focusAgent, run, useApp } from '../store'
import { cliLook } from '../cli'
import { statusLabel } from '../format'
import { translate, useT, type MessageKey } from '../i18n'
import type { Settings, UsageSummary } from '../types'
import { Modal } from './dialogs'
import { layoutBuilding, toWorld, isPresent, snapshotKey, RoomTracker, type Room, type Resident, type Activity } from './office/world'
import { OfficeSimulation } from './office/simulation'
import { buildingBackground, renderBuilding } from './office/building'
import { THEME_LIST, getTheme, normalizeThemeId, type OfficeTheme, type ThemeId } from './office/themes'

const themeName = (id: ThemeId) => translate(`office.theme.${id}.name` as MessageKey)
const themeDesc = (id: ThemeId) => translate(`office.theme.${id}.description` as MessageKey)
const themeAria = (id: ThemeId) => translate(`office.theme.${id}.aria` as MessageKey)
const themeEmpty = (id: ThemeId) => translate(`office.theme.${id}.empty` as MessageKey)
const themeActivity = (id: ThemeId, activity: Activity) => translate(`office.theme.${id}.activity.${activity}` as MessageKey)

function tooltip(r: Resident, settings: Settings | null, theme: OfficeTheme) {
  return `${r.label} · ${cliLook(r.agent, settings).label} · ${r.agent.model}\n${r.agent.title || r.agent.name}\n${themeActivity(theme.id, r.activity)}${r.agent.attention_kind === 'trust' ? translate('stage.trustSuffix') : ''}`
}
function Office({ rooms, theme, settings, onPick, onInspect, paused = false }: {
  rooms: Room[]; theme: OfficeTheme; settings: Settings | null; onPick: (id: string) => void; onInspect: (id: string) => void; paused?: boolean
}) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const buttons = useRef(new Map<string, HTMLButtonElement>())
  // Trocar de tema remonta o Office (`key`): a cena recomeça e todo mundo reaparece nas estações do novo cenário.
  const [simulation] = useState(() => new OfficeSimulation())
  const [tracker] = useState(() => new RoomTracker())
  const [, refresh] = useState(0)
  const clock = useRef(0)
  const cachedBackground = useRef<{ key: string; canvas: HTMLCanvasElement } | null>(null)
  // A sala de uma sessão que acabou de fechar só fica no prédio o tempo da saída curta, e só se alguém vê.
  const animate = !paused && document.visibilityState !== 'hidden' && !window.matchMedia('(prefers-reduced-motion: reduce)').matches
  const shown = tracker.update(rooms, animate, id => simulation.hasRoom(id))
  const building = useMemo(() => layoutBuilding(shown, theme.layout), [shown, theme])
  const people = rooms.flatMap(r => r.residents)
  useEffect(() => {
    const ctx = canvas.current?.getContext('2d')
    if (!ctx) return
    const media = window.matchMedia('(prefers-reduced-motion: reduce)')
    const key = snapshotKey(building, theme.id)
    if (cachedBackground.current?.key !== key) cachedBackground.current = { key, canvas: buildingBackground(building, theme) }
    const background = cachedBackground.current.canvas
    let timer = 0, last = 0
    const draw = (dt: number) => {
      simulation.step(dt, clock.current, media.matches)
      renderBuilding(ctx, background, building, simulation, theme, clock.current, media.matches)
      if (tracker.size && tracker.prune(id => simulation.hasRoom(id))) refresh(n => n + 1)
      for (const [id, button] of buttons.current) {
        const actor = simulation.actors.get(id)
        button.hidden = !actor
        if (actor) {
          button.style.left = `${actor.x / building.width * 100}%`
          button.style.top = `${actor.y / building.height * 100}%`
        }
      }
    }
    const frame = () => {
      const now = performance.now(), dt = last ? Math.min((now - last) / 1000, .1) : 0
      last = now; clock.current += dt * 1000
      draw(dt)
      timer = window.setTimeout(frame, 42)
    }
    const restart = () => {
      clearTimeout(timer); last = 0
      simulation.sync(building, media.matches)
      if (document.visibilityState === 'hidden' || paused) return
      draw(0)
      if (!media.matches) timer = window.setTimeout(frame, 42)
    }
    restart()
    document.addEventListener('visibilitychange', restart)
    media.addEventListener('change', restart)
    return () => { clearTimeout(timer); document.removeEventListener('visibilitychange', restart); media.removeEventListener('change', restart) }
  }, [building, theme, simulation, tracker, paused])
  return <div className="hb-viewport">
    <div className="hb-building" style={{ aspectRatio: `${building.width}/${building.height}`, background: theme.palette.backdrop }}>
      <canvas ref={canvas} width={building.width} height={building.height}
        aria-label={shown.length ? themeAria(theme.id) : `${themeAria(theme.id)}. ${themeEmpty(theme.id)}`} />
      {people.map(r => <button key={r.id} type="button" hidden className={`hb-person ${r.activity === 'attention' ? 'hb-attention' : ''}`}
        ref={el => { if (el) buttons.current.set(r.id, el); else buttons.current.delete(r.id) }}
        title={tooltip(r, settings, theme)} aria-label={tooltip(r, settings, theme)}
        onMouseEnter={() => onInspect(r.id)} onFocus={() => onInspect(r.id)} onClick={() => onPick(r.id)}>
        <span>{r.principal ? '♛ ' : ''}{r.label}</span>
      </button>)}
    </div>
    {shown.length === 0 && <p className="hb-empty-note" role="status">{themeEmpty(theme.id)}</p>}
  </div>
}
function Quotas({ usage, settings }: { usage: UsageSummary | null; settings: Settings | null }) {
  const t = useT()
  if (!usage) return null
  const rate = usage.rate_limits
  return <div className="hb-quotas" aria-label={t('stage.quotasAria')}>
    {(rate?.five_hour || rate?.seven_day) && (
      <p>{t('stage.claudeLine', { five: rate.five_hour?.used_percentage ?? '—', week: rate.seven_day?.used_percentage ?? '—' })}</p>
    )}
    {Object.entries(usage.quota ?? {}).map(([id, quota]) => <div key={id}>
      <strong>{settings?.providers.find(p => p.id === id)?.name || id}</strong>
      {quota.windows.map(w => <p key={`${w.group}:${w.key}`} title={w.detail}>{w.group ? `${w.group} · ` : ''}{w.label}: {w.used_percentage == null ? '—' : `${Math.round(w.used_percentage)}%`}</p>)}
      {quota.error && <p>{t('stage.quotaUnavailable')}</p>}
    </div>)}
  </div>
}
/** Tema escolhido: o valor salvo em `general.office_theme` (ou o que acabou de ser enviado). */
function useOfficeTheme(settings: Settings | null) {
  const stored = normalizeThemeId(settings?.general.office_theme)
  // Override otimista até o valor salvo chegar pelo WebSocket: vale enquanto o salvo ainda é o de antes.
  const [pending, setPending] = useState<{ id: ThemeId; base: ThemeId } | null>(null)
  if (pending && stored !== pending.base) setPending(null)
  const choose = async (id: ThemeId) => {
    if (!settings || id === stored) return
    setPending({ id, base: stored })
    const saved = await run('PUT', '/api/settings', { ...settings, general: { ...settings.general, office_theme: id } })
    if (!saved) setPending(null)
  }
  return { theme: getTheme(pending && stored === pending.base ? pending.id : stored), choose }
}
export function Stage({ onNavigate }: { onNavigate?: () => void }) {
  const t = useT()
  const workspaces = useApp(s => s.workspaces), agents = useApp(s => s.agents)
  const settings = useApp(s => s.settings), usage = useApp(s => s.usage)
  // Só sessões em andamento viram sala (workspace aberto + CLI do orquestrador vivo).
  const rooms = useMemo(() => toWorld(workspaces, agents), [workspaces, agents])
  const { theme, choose } = useOfficeTheme(settings)
  const [expanded, setExpanded] = useState(false), [inspectedId, setInspected] = useState<string | null>(null)
  const inspected = rooms.flatMap(r => r.residents).find(r => r.id === inspectedId)
  const attention = rooms.flatMap(r => r.residents).filter(r => r.activity === 'attention').length
  const pick = (id: string) => { focusAgent(id); setExpanded(false); onNavigate?.() }
  const currentThemeName = themeName(theme.id)
  return <section className="side-stage" aria-label={t('stage.aria')}>
    <div className="hb-head"><span>{t('stage.headCount', { theme: currentThemeName, count: rooms.length })}</span>
      <button type="button" className="icon-btn" title={t('stage.expandTitle')} aria-label={t('stage.expandTitle')} onClick={() => setExpanded(true)}><Maximize2 size={13} /></button>
    </div>
    {attention > 0 && <div className="hb-alert">{t(attention === 1 ? 'stage.attention.one' : 'stage.attention.other', { count: attention })}</div>}
    <Office key={theme.id} rooms={rooms} theme={theme} settings={settings} onPick={pick} onInspect={setInspected} paused={expanded} />
    {expanded && createPortal(<Modal title={t('stage.modalTitle', { theme: currentThemeName })} wide onClose={() => setExpanded(false)}>
      <div className="hb-expanded">
        <Office key={theme.id} rooms={rooms} theme={theme} settings={settings} onPick={pick} onInspect={setInspected} />
        <aside className="hb-directory" aria-label={t('stage.directoryAria')}>
          <label className="hb-theme">
            <span>{t('stage.themeLabel')}</span>
            <select value={theme.id} disabled={!settings} onChange={e => void choose(normalizeThemeId(e.target.value))}>
              {THEME_LIST.map(th => <option key={th.id} value={th.id} title={themeDesc(th.id)}>{themeName(th.id)}</option>)}
            </select>
          </label>
          <p className="hb-help">{t('stage.help')}</p>
          {rooms.map(room => <section key={room.id}>
            <h3>{room.name} <small>· {t('stage.inProgress')}</small></h3>
            {room.residents.filter(isPresent).map(r => <button key={r.id} type="button" className="hb-entry" onClick={() => setInspected(r.id)}>
              <span>{r.principal ? '♛ ' : ''}{r.label}</span><small className={r.activity === 'attention' ? 'hb-alert' : ''}>{themeActivity(theme.id, r.activity)}</small>
            </button>)}
          </section>)}
          {inspected && <section className="hb-detail" aria-label={t('stage.detailAria')}>
            <h3>{inspected.label}</h3><p>{cliLook(inspected.agent, settings).label} · {inspected.agent.model}</p>
            <p>{inspected.agent.title || inspected.agent.name}</p><p>{statusLabel(inspected.agent.status)} · {themeActivity(theme.id, inspected.activity)}</p>
            {inspected.agent.attention_kind && <p>{inspected.agent.attention_kind === 'trust' ? t('stage.waitingTrust') : t('stage.waitingAnswer')}</p>}
            {inspected.agent.question && <p>{inspected.agent.question}</p>}
            {!!inspected.agent.denied?.length && (
              <p>{t(inspected.agent.denied.length === 1 ? 'stage.denied.one' : 'stage.denied.other', { count: inspected.agent.denied.length })}</p>
            )}
            <button type="button" className="btn" disabled={!workspaces[inspected.roomId]?.open || inspected.agent.hidden} onClick={() => pick(inspected.id)}>{t('stage.openPane')}</button>
          </section>}
          <Quotas usage={usage} settings={settings} />
          <p className="hb-credit">{t('stage.credit')}</p>
        </aside>
      </div>
    </Modal>, document.body)}
  </section>
}
