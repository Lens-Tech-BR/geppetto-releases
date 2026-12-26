import { useEffect, useState, type CSSProperties } from 'react'
import { GitBranch, Maximize2, Minimize2, RefreshCw, RotateCcw, Square, X, Crown, Link2 } from 'lucide-react'
import type { Agent } from '../types'
import { difficultyLabel, elapsed, hasTerminal, isClosed, money, pct, statusLabel, tokens } from '../format'
import { isOpenMode, run, setRemoteControl, useApp } from '../store'
import { cliLook } from '../cli'
import { TerminalView } from './TerminalView'
import { useT } from '../i18n'
import { reportProblem } from '../bugreport'

interface Props {
  agent: Agent
  maximized: boolean
  onToggleMaximize: () => void
}

function useTick(active: boolean) {
  const [, setTick] = useState(0)
  useEffect(() => {
    if (!active) return
    const id = window.setInterval(() => setTick((t) => t + 1), 1000)
    return () => window.clearInterval(id)
  }, [active])
}

/** Por que o orquestrador escolheu este executor: tipo da tarefa, dificuldade e motivo. */
function ReasonStrip({ agent }: { agent: Agent }) {
  const t = useT()
  const taskTypes = useApp((s) => s.taskTypes)
  const agents = useApp((s) => s.agents)
  const type = agent.task_type ? (taskTypes[agent.task_type] ?? agent.task_type) : ''
  const difficulty = agent.difficulty ? difficultyLabel(agent.difficulty) : ''
  const retried = agent.retry_of ? (agents[agent.retry_of]?.name ?? agent.retry_of) : ''
  const full = [
    type && t('pane.reasonType', { type, difficulty: difficulty ? t('pane.reasonDifficulty', { difficulty }) : '' }),
    retried && t('pane.reasonRetry', { name: retried }),
    agent.reason && t('pane.reasonWhy', { reason: agent.reason }),
  ]
    .filter(Boolean)
    .join('\n')
  return (
    <div className="pane-reason" title={full}>
      {type && (
        <span className="chip chip-type">
          {type}
          {difficulty ? ` · ${difficulty}` : ''}
        </span>
      )}
      {retried && <span className="chip chip-retry">{t('pane.retryChip', { name: retried })}</span>}
      <span className="pane-reason-text">{agent.reason}</span>
    </div>
  )
}

export function Pane({ agent, maximized, onToggleMaximize }: Props) {
  const t = useT()
  const agents = useApp((s) => s.agents)
  const canReport = !useApp(isOpenMode)
  const look = cliLook(agent, useApp((s) => s.settings))
  const [focusSignal, setFocusSignal] = useState(0)
  const [fresh, setFresh] = useState(() => Date.now() / 1000 - agent.created_at < 3)
  const live = agent.status === 'running' || agent.status === 'starting'
  useTick(live)

  useEffect(() => {
    if (!fresh) return
    const id = window.setTimeout(() => setFresh(false), 2400)
    return () => window.clearTimeout(id)
  }, [fresh])

  const showTerminal = hasTerminal(agent.status, agent.started_at)
  const canStop = ['running', 'starting', 'idle', 'waiting', 'queued'].includes(agent.status)
  const u = agent.usage ?? {}
  const rcAvailable = agent.role === 'orchestrator' && agent.adapter === 'claude' && look.kind === 'claude'
  const rcOn = !!agent.remote_control
  const rcLive = !isClosed(agent.status) && agent.status !== 'waiting' && agent.status !== 'queued'

  return (
    <section
      className={`pane status-${agent.status} ${agent.role === 'orchestrator' ? 'pane-orch' : ''} ${fresh ? 'pane-fresh' : ''} ${agent.attention ? 'pane-attention' : ''}`}
      style={{ '--cli': look.color } as CSSProperties}
      onMouseDown={() => setFocusSignal((n) => n + 1)}
    >
      {look.gradient && <div className="pane-line" style={{ background: look.gradient }} />}
      <header className="pane-head">
        <span className={`cli-glyph ${look.gradient ? 'gradient' : ''}`} style={look.gradient ? { backgroundImage: look.gradient } : undefined} title={look.label}>
          {look.glyph}
        </span>
        <span className="cli-label" title={look.label}>
          {look.label}
        </span>
        {agent.role === 'orchestrator' && <Crown size={13} className="crown" />}
        {(() => {
          const activity = agent.activity?.trim() || ''
          const primary = activity || agent.title
          const tip = [
            activity ? t('pane.activityTitle', { activity }) : '',
            agent.prompt ?? (activity && agent.title !== activity ? agent.title : ''),
            agent.name ? t('pane.slugTitle', { name: agent.name }) : '',
          ]
            .filter(Boolean)
            .join('\n')
          return (
            <span className="pane-title" title={tip || primary}>
              {primary}
            </span>
          )
        })()}
        <span className="pane-spacer" />
        {agent.attention && (
          <span className="attention" title={t('pane.attentionTitle')}>
            <span className="attention-text">{t('pane.attentionText')}</span>
            <span className="attention-short" aria-hidden="true">!</span>
          </span>
        )}
        {rcAvailable && (
          <button
            type="button"
            role="switch"
            aria-checked={rcOn}
            aria-label={t('pane.rcAria')}
            className={`rc-switch ${rcOn ? 'on' : ''}`}
            disabled={!rcLive}
            title={rcOn ? t('pane.rcTitleOn') : t('pane.rcTitleOff')}
            onClick={() => void setRemoteControl(agent.id, !rcOn)}
          >
            <span className="rc-track">
              <span className="rc-thumb" />
            </span>
            <span className="rc-label">RC</span>
          </button>
        )}
        <button className="icon-btn" title={maximized ? t('pane.restoreGrid') : t('pane.maximize')} onClick={onToggleMaximize}>
          {maximized ? <Minimize2 size={14} /> : <Maximize2 size={14} />}
        </button>
        {agent.role !== 'orchestrator' && isClosed(agent.status) && (
          <button className="icon-btn" title={t('pane.reopenTitle')} onClick={() => run('POST', `/api/agents/${agent.id}/reopen`)}>
            <RotateCcw size={13} />
          </button>
        )}
        {canStop && (
          <button className="icon-btn" title={t('pane.killTitle')} onClick={() => run('POST', `/api/agents/${agent.id}/kill`)}>
            <Square size={13} />
          </button>
        )}
        {agent.role !== 'orchestrator' && (
          <button className="icon-btn" title={t('pane.closePane')} onClick={() => run('DELETE', `/api/agents/${agent.id}`)}>
            <X size={15} />
          </button>
        )}
      </header>
      {agent.role === 'executor' && (agent.task_type || agent.reason) && <ReasonStrip agent={agent} />}
      <div className="pane-body">
        {showTerminal ? (
          <TerminalView agentId={agent.id} look={look} focusSignal={focusSignal} />
        ) : (
          <div className="pane-placeholder">
            <div className="placeholder-status">{statusLabel(agent.status)}</div>
            {agent.error && <div className="placeholder-error">{agent.error}</div>}
            {agent.reason && (
              <div className="placeholder-reason">
                <b>{t('pane.whyExecutor')}</b> {agent.reason}
              </div>
            )}
            {agent.depends_on.length > 0 && (
              <div className="placeholder-deps">
                {t('pane.dependsOn')}{' '}
                {agent.depends_on.map((d) => (
                  <span key={d} className={`chip s-${agents[d]?.status ?? 'failed'}`}>
                    {agents[d]?.title ?? d}
                  </span>
                ))}
              </div>
            )}
            {agent.prompt && <pre className="placeholder-prompt">{agent.prompt}</pre>}
          </div>
        )}
      </div>
      <footer className="pane-foot">
        <span className={`status-label s-${agent.status}`}>
          <span className={`dot dot-${agent.status}`} /> {statusLabel(agent.status)}
          {live && agent.started_at ? ` ${elapsed(agent.started_at)}` : ''}
        </span>
        {canReport && agent.status === 'failed' && (
          <button
            type="button"
            className="chip foot-chip foot-report"
            onClick={() =>
              void reportProblem('error', {
                message: `${agent.title}: ${agent.error || t('bugreport.agentFailed')}`,
                source: 'agent',
                code: agent.exit_code != null ? `exit_${agent.exit_code}` : undefined,
              })
            }
          >
            {t('bugreport.action')}
          </button>
        )}
        {agent.model && agent.model !== 'default' && (
          <span className="foot-model" title={`${u.model || agent.model}${agent.effort ? ` · ${agent.effort}` : ''}`}>
            {u.model || agent.model}
            {agent.effort ? ` · ${agent.effort}` : ''}
          </span>
        )}
        {u.context_pct != null && (
          <span
            className="foot-ctx"
            title={
              u.context_size != null
                ? t('pane.contextUsedSize', { pct: pct(u.context_pct), size: tokens(u.context_size) })
                : t('pane.contextUsed')
            }
          >
            ctx {pct(u.context_pct)}
          </span>
        )}
        {agent.adapter === 'claude' ? (
          <span title={t('pane.sessionCost')}>{money(u.cost_usd)}</span>
        ) : u.tokens_in != null ? (
          u.tokens_out != null ? (
            <span title={t('pane.tokensInOut')}>
              {tokens(u.tokens_in)}↓ {tokens(u.tokens_out)}↑
            </span>
          ) : (
            <span title={t('pane.tokensContext')}>{tokens(u.tokens_in)} tok</span>
          )
        ) : u.context_size != null && u.context_pct != null && u.context_pct > 0 ? (
          (() => {
            const estTokens = Math.round((u.context_size * u.context_pct) / 100)
            return (
              <span title={t('pane.tokensWindow', { est: tokens(estTokens), size: tokens(u.context_size) })}>
                ~{tokens(estTokens)} tok
              </span>
            )
          })()
        ) : null}
        <span className="pane-spacer" />
        {agent.branch && (
          <span className="chip foot-chip foot-branch" title={`${agent.branch} — ${agent.cwd}`}>
            <GitBranch size={11} /> {agent.branch.split('/').pop()}
          </span>
        )}
        {agent.depends_on.length > 0 && (
          <span className="chip foot-chip foot-deps" title={agent.depends_on.map((d) => agents[d]?.title ?? d).join('\n')}>
            <Link2 size={11} /> {agent.depends_on.length}
          </span>
        )}
        {agent.corrections > 0 && (
          <span className="chip foot-chip foot-fixes" title={t('pane.correctionsTitle')}>
            <RefreshCw size={11} /> {agent.corrections}
          </span>
        )}
      </footer>
    </section>
  )
}
