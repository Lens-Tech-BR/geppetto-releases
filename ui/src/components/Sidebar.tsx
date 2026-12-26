import { useState, type KeyboardEvent, type MouseEvent } from 'react'
import { ChevronDown, ChevronRight, Copy, FolderOpen, Loader2, Pause, Play, Plus, Trash2 } from 'lucide-react'
import type { Workspace } from '../types'
import { run, setActiveWorkspace, useApp } from '../store'
import { ContextMenu, type MenuItem } from './ContextMenu'
import { Stage } from './Stage'
import { ago, copyText, forgetWorkspace, getPauseHint, pauseWorkspace } from '../workspaceActions'
import { useT } from '../i18n'
import { cssPx, cssRect } from '../zoom'

/** Sessões encerradas mostradas por projeto antes do "mostrar mais". */
const CLOSED_PREVIEW = 10
const COLLAPSED_KEY = 'geppetto.sidebar.collapsed'
const WIDTH_KEY = 'geppetto.sidebar.width'
const DEFAULT_WIDTH = 250
const MIN_WIDTH = 180
const MAX_WIDTH = 520

/** Mesma pasta com grafia diferente (barra final, maiúsculas no Windows) é o mesmo projeto. */
const projectKey = (cwd: string) =>
  cwd
    .replace(/[\\/]+$/, '')
    .replace(/\//g, '\\')
    .toLowerCase()
const folderName = (cwd: string) => cwd.split(/[\\/]/).filter(Boolean).pop() || cwd
const lastActivity = (w: Workspace) => (w.open ? Number.MAX_SAFE_INTEGER : (w.closed_at ?? w.created_at))

interface Project {
  key: string
  cwd: string
  name: string
  sessions: Workspace[]
  recent: number
}

function groupByProject(workspaces: Workspace[]): Project[] {
  const map = new Map<string, Project>()
  for (const w of workspaces) {
    const key = projectKey(w.cwd)
    let p = map.get(key)
    if (!p)
      map.set(
        key,
        (p = {
          key,
          cwd: w.cwd,
          name: folderName(w.cwd),
          sessions: [],
          recent: 0,
        }),
      )
    p.sessions.push(w)
    p.recent = Math.max(p.recent, lastActivity(w), w.created_at)
  }
  for (const p of map.values())
    p.sessions.sort((a, b) => Number(b.open) - Number(a.open) || lastActivity(b) - lastActivity(a) || b.created_at - a.created_at)
  return [...map.values()].sort((a, b) => b.recent - a.recent || a.name.localeCompare(b.name))
}

interface MenuState {
  x: number
  y: number
  items: MenuItem[]
}

/** Ponto de abertura do menu: o do mouse; pelo teclado (sem coordenadas) ancora na linha focada. */
function anchorOf(e: MouseEvent | KeyboardEvent, row: HTMLElement) {
  if ('clientX' in e && (e.clientX || e.clientY)) return { x: e.clientX, y: e.clientY }
  const r = row.getBoundingClientRect()
  return { x: r.left + 28, y: r.bottom - 4 }
}

function without(set: Set<string>, id: string) {
  const next = new Set(set)
  next.delete(id)
  return next
}

function loadCollapsed(): Set<string> {
  try {
    return new Set(JSON.parse(localStorage.getItem(COLLAPSED_KEY) ?? '[]'))
  } catch {
    return new Set()
  }
}

export function Sidebar({
  onNewProject,
  onNewSession,
  onNavigate,
  onResizeSidebar,
  disabled: propDisabled,
}: {
  onNewProject: () => void
  onNewSession: (cwd: string) => void
  /** Chamado ao escolher uma sessão (fecha a gaveta em tela estreita). */
  onNavigate?: () => void
  onResizeSidebar?: (width: number) => void
  disabled?: boolean
}) {
  const t = useT()
  const workspaces = useApp((s) => s.workspaces)
  const agents = useApp((s) => s.agents)
  const active = useApp((s) => s.activeWorkspace)
  const settings = useApp((s) => s.settings)
  const license = useApp((s) => s.license)
  const updateAvailable = useApp((s) => s.updateAvailable)
  const disabled =
    propDisabled ??
    ((license !== null && license.status !== 'active') || updateAvailable?.current_supported === false)
  const [collapsed, setCollapsed] = useState(loadCollapsed)
  const [expanded, setExpanded] = useState<Set<string>>(new Set())
  // Ids com ação em andamento (por linha: uma sessão ocupada não trava as outras).
  const [resuming, setResuming] = useState<Set<string>>(new Set())
  const [pausing, setPausing] = useState<Set<string>>(new Set())
  const [menu, setMenu] = useState<MenuState | null>(null)

  const projects = groupByProject(Object.values(workspaces))
  const agentList = Object.values(agents)
  const busy = (id: string) =>
    agentList.filter((a) => a.workspace_id === id && (a.status === 'running' || a.status === 'starting')).length
  const waiting = (id: string) => agentList.some((a) => a.workspace_id === id && a.attention)

  const toggle = (set: Set<string>, key: string) => {
    const next = new Set(set)
    if (!next.delete(key)) next.add(key)
    return next
  }
  const toggleProject = (key: string) => {
    const next = toggle(collapsed, key)
    setCollapsed(next)
    try {
      localStorage.setItem(COLLAPSED_KEY, JSON.stringify([...next]))
    } catch {
      /* armazenamento indisponível: só não lembra */
    }
  }

  const select = async (w: Workspace) => {
    if (w.open) {
      setActiveWorkspace(w.id)
      onNavigate?.()
      return
    }
    if (disabled) return
    if (resuming.has(w.id)) return
    setResuming((s) => new Set(s).add(w.id))
    try {
      if (await run('POST', `/api/workspaces/${w.id}/resume`)) {
        setActiveWorkspace(w.id)
        onNavigate?.()
      }
    } finally {
      setResuming((s) => without(s, w.id))
    }
  }
  const pause = async (w: Workspace) => {
    if (pausing.has(w.id)) return
    setPausing((s) => new Set(s).add(w.id))
    try {
      await pauseWorkspace(w)
    } finally {
      setPausing((s) => without(s, w.id))
    }
  }

  const openMenu = (e: MouseEvent | KeyboardEvent, row: HTMLElement, items: MenuItem[]) => {
    e.preventDefault()
    e.stopPropagation()
    setMenu({ ...anchorOf(e, row), items })
  }
  const sessionMenu = (w: Workspace): MenuItem[] => [
    w.open
      ? { label: t('sidebar.menu.open'), icon: <FolderOpen size={14} />, onSelect: () => void select(w) }
      : { label: t('sidebar.menu.resume'), icon: <Play size={14} />, disabled, onSelect: () => void select(w) },
    ...(w.open ? [{ label: t('sidebar.menu.pause'), icon: <Pause size={14} />, onSelect: () => void pause(w) }] : []),
    { label: t('sidebar.menu.copyPath'), icon: <Copy size={14} />, onSelect: () => void copyText(w.cwd) },
    { separator: true as const },
    { label: t('sidebar.menu.forget'), icon: <Trash2 size={14} />, danger: true, onSelect: () => forgetWorkspace(w) },
  ]
  const projectMenu = (p: Project): MenuItem[] => [
    { label: t('sidebar.newSession'), icon: <Plus size={14} />, disabled: !settings || disabled, onSelect: () => onNewSession(p.cwd) },
    { label: t('sidebar.menu.copyPath'), icon: <Copy size={14} />, onSelect: () => void copyText(p.cwd) },
  ]
  /** Tecla ContextMenu ou Shift+F10 com o foco na linha. */
  const menuKey = (e: KeyboardEvent, items: MenuItem[]) => {
    if (e.key === 'ContextMenu' || (e.shiftKey && e.key === 'F10')) openMenu(e, e.currentTarget as HTMLElement, items)
  }

  const saveWidth = (w: number) => {
    try {
      localStorage.setItem(WIDTH_KEY, String(w))
    } catch {
      /* armazenamento indisponível: só não lembra */
    }
  }

  const startResize = (e: MouseEvent<HTMLDivElement>) => {
    if (!onResizeSidebar) return
    e.preventDefault()
    const bodyEl = e.currentTarget.closest('.body')
    if (!bodyEl) return
    const bodyLeft = cssRect(bodyEl.getBoundingClientRect()).left
    const clamp = (w: number) => Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, Math.round(w)))
    let last = clamp(cssPx(e.clientX) - bodyLeft)
    const move = (ev: globalThis.MouseEvent) => {
      last = clamp(cssPx(ev.clientX) - bodyLeft)
      onResizeSidebar(last)
    }
    const up = () => {
      window.removeEventListener('mousemove', move)
      window.removeEventListener('mouseup', up)
      document.body.classList.remove('dragging')
      saveWidth(last)
    }
    document.body.classList.add('dragging')
    window.addEventListener('mousemove', move)
    window.addEventListener('mouseup', up)
  }

  const resetWidth = () => {
    if (!onResizeSidebar) return
    onResizeSidebar(DEFAULT_WIDTH)
    saveWidth(DEFAULT_WIDTH)
  }

  return (
    <aside className="sidebar">
      <div className="side-actions">
        <button className="side-item side-new" data-tour="new-session" onClick={onNewProject} disabled={!settings || disabled}>
          <Plus size={15} /> {t('sidebar.newProject')}
        </button>
      </div>
      <div className="side-projects" data-tour="sessions">
        {projects.length === 0 && <p className="side-empty muted">{t('sidebar.empty')}</p>}
        {projects.map((p) => {
          const isCollapsed = collapsed.has(p.key)
          const openCount = p.sessions.filter((w) => w.open).length
          const closed = p.sessions.filter((w) => !w.open)
          const showAll = expanded.has(p.key)
          const visible = [...p.sessions.filter((w) => w.open), ...(showAll ? closed : closed.slice(0, CLOSED_PREVIEW))]
          return (
            <section key={p.key} className="side-project">
              <header
                className="side-project-head"
                title={p.cwd}
                onContextMenu={(e) => openMenu(e, e.currentTarget, projectMenu(p))}
                onKeyDown={(e) => menuKey(e, projectMenu(p))}
              >
                <button className="side-project-name" onClick={() => toggleProject(p.key)}>
                  {isCollapsed ? <ChevronRight size={13} /> : <ChevronDown size={13} />}
                  <span className="ellipsis">{p.name}</span>
                  {isCollapsed && openCount > 0 && <span className="badge">{openCount}</span>}
                </button>
                <button
                  className="side-new-session"
                  onClick={() => onNewSession(p.cwd)}
                  title={disabled ? t('sidebar.newSessionDisabled') : t('sidebar.newSessionTitle', { cwd: p.cwd })}
                  aria-label={t('sidebar.newSessionAria', { name: p.name })}
                  disabled={!settings || disabled}
                >
                  <Plus size={13} /> {t('sidebar.newSession')}
                </button>
              </header>
              {!isCollapsed && (
                <ul className="side-sessions">
                  {visible.map((w, i) => {
                    const n = busy(w.id)
                    const status = w.open ? (n ? 'dot-running' : 'dot-idle') : 'dot-closed'
                    const state = w.open
                      ? n
                        ? t('sidebar.stateWorking')
                        : t('sidebar.stateIdle')
                      : t('sidebar.statePausedAgo', { ago: ago(w.closed_at ?? w.created_at) })
                    const items = sessionMenu(w)
                    const working = w.open ? pausing.has(w.id) : resuming.has(w.id)
                    const pauseHint = getPauseHint()
                    const orchAgent = w.orchestrator_id ? agents[w.orchestrator_id] : undefined
                    const orchProfile = settings?.orchestrators.find((o) => o.id === w.orchestrator_profile)
                    const orchModel =
                      orchAgent?.usage?.model?.trim() ||
                      orchAgent?.model?.trim() ||
                      w.orchestrator_model?.trim() ||
                      orchProfile?.model?.trim() ||
                      w.orchestrator_label?.trim() ||
                      orchProfile?.label?.trim() ||
                      w.orchestrator_profile
                    const hasCustomName = Boolean(w.name && w.name !== w.slug)
                    const liveActivity = orchAgent?.activity?.trim() || ''
                    const summaryText = liveActivity || w.summary?.trim() || ''
                    const displayPrimary = summaryText || (hasCustomName ? w.name : '')
                    const labelText = displayPrimary ? `${displayPrimary} (${orchModel}, ${w.slug})` : `${orchModel} (${w.slug})` // só para aria-label; o texto visível não mostra o slug
                    const tipTitle = [
                      summaryText,
                      hasCustomName ? `${w.name} (${w.slug})` : w.slug,
                      orchModel,
                      w.cwd,
                      `${state}${w.open ? '' : disabled ? t('sidebar.tipPausedDisabled') : t('sidebar.tipPausedResume')}`,
                    ]
                      .filter(Boolean)
                      .join('\n')
                    return (
                      <li key={w.id}>
                        {!w.open && (i === 0 || visible[i - 1].open) && (
                          <div className="side-group" role="presentation">
                            {t('sidebar.pausedGroup')}
                          </div>
                        )}
                        <div
                          className={`side-session ${w.id === active && w.open ? 'active' : ''} ${w.open ? '' : 'closed'}`}
                          onContextMenu={(e) => openMenu(e, e.currentTarget, items)}
                          onKeyDown={(e) => menuKey(e, items)}
                        >
                          <button
                            className="side-session-main"
                            onClick={() => void select(w)}
                            aria-current={w.id === active && w.open ? 'true' : undefined}
                            aria-label={`${labelText}, ${state}${w.open ? '' : t('sidebar.clickToResume')}`}
                            title={tipTitle}
                            disabled={!w.open && disabled}
                          >
                            <span className={`dot ${status}`} />
                            <span className="ellipsis grow">
                              {displayPrimary ? (
                                <>
                                  {displayPrimary}
                                  <span className="muted"> · {orchModel}</span>
                                </>
                              ) : (
                                orchModel
                              )}
                            </span>
                            {w.orchestrator_id && agents[w.orchestrator_id]?.remote_control && (
                              <span className="rc-tag" title={t('sidebar.rcActive')}>
                                RC
                              </span>
                            )}
                          </button>
                          {n > 0 && (
                            <span className="badge" title={t(n === 1 ? 'sidebar.agentsWorking.one' : 'sidebar.agentsWorking.other', { count: n })}>
                              {n}
                            </span>
                          )}
                          {waiting(w.id) && (
                            <span className="badge badge-attention" title={t('sidebar.cliWaiting')}>
                              !
                            </span>
                          )}
                          <span className="side-trail">
                            {working ? (
                              <span className="side-age" role="status">
                                {w.open ? t('sidebar.pausing') : t('sidebar.resuming')}
                              </span>
                            ) : (
                              !w.open && (
                                <span className="side-age" aria-hidden="true">
                                  {ago(w.closed_at ?? w.created_at)}
                                </span>
                              )
                            )}
                            <button
                              type="button"
                              className={`icon-btn side-act ${working ? 'busy' : ''}`}
                              onClick={(e) => {
                                e.stopPropagation()
                                void (w.open ? pause(w) : select(w))
                              }}
                              onContextMenu={(e) => e.stopPropagation()}
                              disabled={working || (!w.open && disabled)}
                              title={
                                w.open
                                  ? t('sidebar.pauseTitle', { hint: pauseHint })
                                  : disabled
                                    ? t('sidebar.resumeDisabledTitle')
                                    : t('sidebar.resumeTitle')
                              }
                              aria-label={w.open ? t('sidebar.pauseAria', { slug: w.slug }) : t('sidebar.resumeAria', { slug: w.slug })}
                            >
                              {working ? <Loader2 size={14} className="spin" /> : w.open ? <Pause size={14} /> : <Play size={14} />}
                            </button>
                          </span>
                        </div>
                      </li>
                    )
                  })}
                  {closed.length > CLOSED_PREVIEW && (
                    <li>
                      <button className="side-more" onClick={() => setExpanded(toggle(expanded, p.key))}>
                        {showAll ? t('sidebar.showLess') : t('sidebar.showMore')}
                      </button>
                    </li>
                  )}
                </ul>
              )}
            </section>
          )
        })}
      </div>
      {settings?.general.agent_stage && <Stage onNavigate={onNavigate} />}
      {menu && <ContextMenu x={menu.x} y={menu.y} items={menu.items} onClose={() => setMenu(null)} />}
      <div
        className="sidebar-resizer"
        role="separator"
        aria-orientation="vertical"
        title="Arraste para redimensionar (duplo clique restaura)"
        onMouseDown={startResize}
        onDoubleClick={resetWidth}
      />
    </aside>
  )
}
