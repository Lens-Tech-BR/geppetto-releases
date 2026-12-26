import { useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties } from 'react'
import { FolderOpen, LayoutGrid, List, PanelTop, Pause, Plus, RotateCcw, Rows3 } from 'lucide-react'
import type { Agent, Workspace } from '../types'
import { isClosed, money, statusLabel } from '../format'
import { onFocusAgent, run, useApp } from '../store'
import { cliLook } from '../cli'
import { Pane } from './Pane'
import { NewSessionDialog } from './dialogs'
import { BP, CARD_MIN, PANE_MIN } from '../breakpoints'
import { cssRect, viewport } from '../zoom'
import { getPauseHint, pauseWorkspace } from '../workspaceActions'
import { useT } from '../i18n'
import { bestGrid } from './gridLayout'

const LAYOUT_KEY = 'geppetto.ws.layout'
type SubLayout = 'grid' | 'stack' | 'tabs'

function loadLayout(): SubLayout {
  try {
    const v = localStorage.getItem(LAYOUT_KEY)
    return v === 'stack' || v === 'tabs' ? v : 'grid'
  } catch {
    return 'grid'
  }
}

/** Tamanho de um elemento que pode ser montado/desmontado (callback ref). */
function useSize(): [(el: HTMLElement | null) => void, { width: number; height: number }, HTMLElement | null] {
  const [el, setEl] = useState<HTMLElement | null>(null)
  const [size, setSize] = useState({ width: 1200, height: 800 })
  useLayoutEffect(() => {
    if (!el) return
    const observer = new ResizeObserver(([entry]) => {
      setSize({ width: entry.contentRect.width, height: entry.contentRect.height })
    })
    observer.observe(el)
    return () => observer.disconnect()
  }, [el])
  return [setEl, size, el]
}

/** Razão (0–1) persistida em localStorage, limitada a 0,2–0,75 como o arrasto. */
function useStoredRatio(key: string, fallback: number) {
  return useState(() => {
    try {
      const v = Number(localStorage.getItem(key))
      return v >= 0.2 && v <= 0.75 ? v : fallback
    } catch {
      return fallback
    }
  })
}

/** Todos os CLIs que esta sessão já usou (slug-1, slug-2…), inclusive os fechados, para reabrir. */
function CliList({ agents }: { agents: Agent[] }) {
  const t = useT()
  const taskTypes = useApp((s) => s.taskTypes)
  const [open, setOpen] = useState(false)
  const btnRef = useRef<HTMLButtonElement>(null)
  const [pos, setPos] = useState<CSSProperties | null>(null)
  // O tutorial abre/fecha este menu no passo Executors (sem painéis de executor na tela).
  useEffect(() => {
    const onTour = (e: Event) => setOpen(!!(e as CustomEvent<boolean>).detail)
    window.addEventListener('geppetto:tour-cli-menu', onTour)
    return () => window.removeEventListener('geppetto:tour-cli-menu', onTour)
  }, [])
  // Popover fixo dentro da viewport (a toolbar não pode cortá-lo); fecha ao clicar fora, Esc ou redimensionar.
  useLayoutEffect(() => {
    if (!open || !btnRef.current) return setPos(null)
    const r = cssRect(btnRef.current.getBoundingClientRect())
    const vp = viewport()
    const width = Math.min(520, vp.width - 24)
    const left = Math.max(12, Math.min(r.right - width, vp.width - width - 12))
    setPos({ top: r.bottom + 6, left, width, maxHeight: Math.min(vp.height * 0.6, vp.height - r.bottom - 18) })
    const close = () => setOpen(false)
    const onDown = (e: PointerEvent) => {
      const t = e.target as HTMLElement | null
      if (!t?.closest('.cli-list, .tour')) close()
    }
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && close()
    window.addEventListener('pointerdown', onDown, true)
    window.addEventListener('keydown', onKey)
    window.addEventListener('resize', close)
    return () => {
      window.removeEventListener('pointerdown', onDown, true)
      window.removeEventListener('keydown', onKey)
      window.removeEventListener('resize', close)
    }
  }, [open])
  const act = (path: string) => {
    setOpen(false)
    void run('POST', path)
  }
  return (
    <div className="cli-list">
      <button
        ref={btnRef}
        className="btn"
        data-tour="cli-menu"
        onClick={() => setOpen((v) => !v)}
        title={t('ws.cliListTitle')}
        aria-label={t('ws.cliListAria', { count: agents.length })}
      >
        <List size={14} /> <span className="btn-label">CLIs </span>({agents.length})
      </button>
      {open && pos && (
        <div className="usage-pop cli-pop" style={pos} data-tour="cli-pop">
          {agents.length === 0 && <p className="muted">{t('ws.cliListEmpty')}</p>}
          {agents.map((a) => (
            <div key={a.id} className="cli-item">
              <span className={`dot dot-${a.status}`} />
              <b>{a.name}</b>
              <span className="cli-title" title={a.prompt ?? a.title}>
                {a.title}
              </span>
              <span className="muted small" title={a.reason || undefined}>
                {a.provider_id} · {a.model}
                {a.task_type ? ` · ${taskTypes[a.task_type] ?? a.task_type}` : ''} · {statusLabel(a.status)}
              </span>
              {isClosed(a.status) ? (
                <button className="btn" onClick={() => act(`/api/agents/${a.id}/reopen`)} title={t('ws.reopenTitle')}>
                  <RotateCcw size={13} /> {t('ws.reopen')}
                </button>
              ) : a.hidden ? (
                <button className="btn" onClick={() => act(`/api/agents/${a.id}/show`)}>
                  {t('ws.show')}
                </button>
              ) : null}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

export function WorkspaceView({ workspace }: { workspace: Workspace }) {
  const t = useT()
  const allAgents = useApp((s) => s.agents)
  const usage = useApp((s) => s.usage)
  const settings = useApp((s) => s.settings)
  const [maximizedRaw, setMaximized] = useState<string | null>(null)
  const [orchWidth, setOrchWidth] = useStoredRatio('geppetto.orchWidth', 0.36)
  const [orchHeight, setOrchHeight] = useStoredRatio('geppetto.orchHeight', 0.4)
  const [layout, setLayout] = useState<SubLayout>(loadLayout)
  const [activeTabId, setActiveTabId] = useState<string | null>(null)
  const [showSession, setShowSession] = useState(false)

  const changeLayout = (next: SubLayout) => {
    setLayout(next)
    try {
      localStorage.setItem(LAYOUT_KEY, next)
    } catch {
      /* ignora */
    }
  }
  const [bodyRef, bodySize, bodyEl] = useSize()
  const [gridRef, gridSize] = useSize()

  // Clique num personagem do Palco: maximiza (ou restaura) o painel daquele agente.
  const agentsRef = useRef(allAgents)
  useEffect(() => {
    agentsRef.current = allAgents
  })
  useEffect(
    () =>
      onFocusAgent((id) => {
        const target = agentsRef.current[id]
        if (target && target.workspace_id === workspace.id && !target.hidden)
          setMaximized((m) => (m === target.id ? null : target.id))
      }, workspace.id),
    [workspace.id],
  )

  const orchestrator = workspace.orchestrator_id ? allAgents[workspace.orchestrator_id] : undefined
  const used = useMemo(
    () =>
      Object.values(allAgents)
        .filter((a) => a.workspace_id === workspace.id && a.role !== 'orchestrator')
        .sort((a, b) => a.created_at - b.created_at),
    [allAgents, workspace.id],
  )
  const others = useMemo(() => used.filter((a) => !a.hidden), [used])
  const counts = useMemo(() => {
    const c: Partial<Record<Agent['status'], number>> = {}
    others.forEach((a) => (c[a.status] = (c[a.status] ?? 0) + 1))
    return c
  }, [others])

  // Painel maximizado que foi fechado volta ao grid sozinho.
  const maximized = maximizedRaw && allAgents[maximizedRaw] && !allAgents[maximizedRaw].hidden ? maximizedRaw : null

  const grid = bestGrid(others.length, gridSize.width, gridSize.height, CARD_MIN)
  const toggle = (id: string) => setMaximized((m) => (m === id ? null : id))
  // Área estreita: orquestrador em cima e subagentes embaixo, com razão própria.
  const stacked = bodySize.width < BP.wsStack

  const startDrag = (e: React.MouseEvent) => {
    e.preventDefault()
    if (!bodyEl) return
    const rect = bodyEl.getBoundingClientRect()
    const vertical = stacked
    const key = vertical ? 'geppetto.orchHeight' : 'geppetto.orchWidth'
    let last = vertical ? orchHeight : orchWidth
    const move = (ev: MouseEvent) => {
      const raw = vertical ? (ev.clientY - rect.top) / rect.height : (ev.clientX - rect.left) / rect.width
      last = Math.min(0.75, Math.max(0.2, raw))
      if (vertical) setOrchHeight(last)
      else setOrchWidth(last)
    }
    const dragClass = vertical ? 'dragging-row' : 'dragging'
    const up = () => {
      window.removeEventListener('mousemove', move)
      window.removeEventListener('mouseup', up)
      document.body.classList.remove(dragClass)
      try {
        localStorage.setItem(key, String(last))
      } catch {
        /* ignora */
      }
    }
    document.body.classList.add(dragClass)
    window.addEventListener('mousemove', move)
    window.addEventListener('mouseup', up)
  }

  const restartOrchestrator = () =>
    run('POST', `/api/workspaces/${workspace.id}/orchestrator`, { resume: true })

  const closeWorkspace = () => void pauseWorkspace(workspace)

  const orchDead = !orchestrator || ['exited', 'failed', 'killed'].includes(orchestrator.status)
  const orchProfile = settings?.orchestrators.find((o) => o.id === workspace.orchestrator_profile)
  const orchLabel =
    orchestrator?.profile_label?.trim() ||
    workspace.orchestrator_label?.trim() ||
    orchProfile?.label?.trim() ||
    workspace.orchestrator_profile

  const orchPane = orchestrator ? (
    <div className="orch-col" data-tour="orchestrator">
      <Pane agent={orchestrator} maximized={maximized === orchestrator.id} onToggleMaximize={() => toggle(orchestrator.id)} />
    </div>
  ) : (
    <div className="orch-col empty-orch" data-tour="orchestrator">
      <p>{t('ws.noOrchestrator')}</p>
      <button className="btn primary" onClick={restartOrchestrator}>
        {t('ws.startOrchestrator')}
      </button>
    </div>
  )

  return (
    <div className="workspace">
      <div className="ws-toolbar">
        {(() => {
          const hasCustomName = Boolean(workspace.name && workspace.name !== workspace.slug)
          const headline =
            orchestrator?.activity?.trim() ||
            workspace.summary?.trim() ||
            (hasCustomName ? workspace.name : '') ||
            workspace.slug
          const tip = [headline !== workspace.slug ? headline : '', workspace.slug].filter(Boolean).join('\n')
          return (
            <span className="ws-name" title={tip}>
              {headline}
            </span>
          )
        })()}
        <span className="ws-cwd" title={workspace.cwd}>
          <FolderOpen size={13} /> <span className="ellipsis">{workspace.cwd}</span>
        </span>
        <span className="ws-orch" title={t('ws.orchestratorPrefix', { label: orchLabel })}>
          {t('ws.orchestratorPrefix', { label: orchLabel })}
        </span>
        <span className="ws-counts">
          {(['running', 'starting', 'queued', 'waiting', 'idle', 'failed', 'blocked'] as const)
            .filter((s) => counts[s])
            .map((s) => (
              <span key={s} className={`count s-${s}`} title={`${counts[s]} ${statusLabel(s)}`}>
                <span className={`dot dot-${s}`} /> {counts[s]} <span className="count-label">{statusLabel(s)}</span>
              </span>
            ))}
        </span>
        <span className="pane-spacer" />
        <span className="ws-cost" title={t('ws.sessionCostTitle')}>
          {money(usage?.by_workspace?.[workspace.id] ?? 0)}
        </span>
        {others.length > 0 && (
          <div className="ws-layout-switch" role="group" aria-label={t('ws.layoutSwitchAria')}>
            <button
              type="button"
              className={`btn ws-layout-btn ${layout === 'grid' ? 'active' : ''}`}
              onClick={() => changeLayout('grid')}
              title={t('ws.layoutGrid')}
              aria-label={t('ws.layoutGrid')}
              aria-pressed={layout === 'grid'}
            >
              <LayoutGrid size={14} />
            </button>
            <button
              type="button"
              className={`btn ws-layout-btn ${layout === 'stack' ? 'active' : ''}`}
              onClick={() => changeLayout('stack')}
              title={t('ws.layoutStack')}
              aria-label={t('ws.layoutStack')}
              aria-pressed={layout === 'stack'}
            >
              <Rows3 size={14} />
            </button>
            <button
              type="button"
              className={`btn ws-layout-btn ${layout === 'tabs' ? 'active' : ''}`}
              onClick={() => changeLayout('tabs')}
              title={t('ws.layoutTabs')}
              aria-label={t('ws.layoutTabs')}
              aria-pressed={layout === 'tabs'}
            >
              <PanelTop size={14} />
            </button>
          </div>
        )}
        <CliList agents={used} />
        <button className="btn" data-tour="add-cli" onClick={() => setShowSession(true)} title={t('ws.openCliTitle')} aria-label={t('ws.openCliAria')}>
          <Plus size={14} /> <span className="btn-label">CLI</span>
        </button>
        {orchDead && (
          <button
            className="btn"
            onClick={restartOrchestrator}
            title={t('ws.restartOrchTitle')}
            aria-label={t('ws.restartOrchAria')}
          >
            <RotateCcw size={14} /> <span className="btn-label">{t('ws.restartOrch')}</span>
          </button>
        )}
        <button
          className="btn danger-ghost"
          onClick={closeWorkspace}
          title={t('ws.pauseSessionTitle', { hint: getPauseHint() })}
          aria-label={t('ws.pauseSessionAria')}
        >
          <Pause size={14} /> <span className="btn-label">{t('ws.pause')}</span>
        </button>
      </div>

      <div className="ws-body" ref={bodyRef}>
        {maximized && allAgents[maximized] ? (
          <div className="maximized">
            <Pane agent={allAgents[maximized]} maximized onToggleMaximize={() => setMaximized(null)} />
          </div>
        ) : others.length === 0 ? (
          <div className="solo">{orchPane}</div>
        ) : (
          <div
            className={`split ${stacked ? 'stacked' : ''}`}
            style={
              stacked
                ? { gridTemplateRows: `minmax(${PANE_MIN.height}px, ${orchHeight * 100}%) 6px minmax(0, 1fr)` }
                : { gridTemplateColumns: `minmax(260px, ${orchWidth * 100}%) 6px minmax(${PANE_MIN.width}px, 1fr)` }
            }
          >
            {orchPane}
            <div
              className="splitter"
              onMouseDown={startDrag}
              role="separator"
              aria-orientation={stacked ? 'horizontal' : 'vertical'}
              title={t('ws.splitterTitle')}
            />
            {layout === 'tabs' ? (
              (() => {
                const selectedTab = others.find((a) => a.id === activeTabId) ?? others[0]
                return (
                  <div className="agents-tabs" data-tour="executors">
                    <div className="cli-tabs" role="tablist" aria-label={t('ws.openClisTablistAria')}>
                      {others.map((a) => {
                        const look = cliLook(a, settings)
                        const isSelected = a.id === selectedTab.id
                        return (
                          <button
                            key={a.id}
                            type="button"
                            role="tab"
                            aria-selected={isSelected}
                            className={`cli-tab ${isSelected ? 'active' : ''}`}
                            onClick={() => setActiveTabId(a.id)}
                            title={[a.activity, a.title, a.name].filter(Boolean).join('\n')}
                            style={{ '--cli': look.color } as CSSProperties}
                          >
                            <span
                              className={`cli-glyph ${look.gradient ? 'gradient' : ''}`}
                              style={look.gradient ? { backgroundImage: look.gradient } : undefined}
                            >
                              {look.glyph}
                            </span>
                            <span className="cli-tab-name">{a.activity?.trim() || a.title || a.name}</span>
                            <span className={`dot dot-${a.status}`} />
                            {a.attention && (
                              <span className="badge badge-attention" title={t('ws.cliWaitingTitle')}>
                                !
                              </span>
                            )}
                          </button>
                        )
                      })}
                    </div>
                    <div className="cli-tab-panel" role="tabpanel">
                      <Pane key={selectedTab.id} agent={selectedTab} maximized={false} onToggleMaximize={() => toggle(selectedTab.id)} />
                    </div>
                  </div>
                )
              })()
            ) : (
              <div
                className="agents-grid"
                data-tour="executors"
                ref={gridRef}
                style={
                  layout === 'stack'
                    ? {
                        gridTemplateColumns: 'minmax(0, 1fr)',
                        gridAutoRows: 'minmax(280px, 1fr)',
                      }
                    : {
                        gridTemplateColumns: `repeat(${grid.cols}, minmax(0, 1fr))`,
                        gridTemplateRows: `repeat(${grid.rows}, minmax(${CARD_MIN.height}px, 1fr))`,
                      }
                }
              >
                {others.map((a) => (
                  <Pane key={a.id} agent={a} maximized={false} onToggleMaximize={() => toggle(a.id)} />
                ))}
              </div>
            )}
          </div>
        )}
      </div>
      {showSession && <NewSessionDialog workspaceId={workspace.id} onClose={() => setShowSession(false)} />}
    </div>
  )
}
