import { useEffect, useMemo, useRef, useState } from 'react'
import type { KeyboardEvent as ReactKeyboardEvent, ReactNode } from 'react'
import { CheckCircle2, ChevronDown, ChevronRight, CircleAlert, Cpu, FolderOpen, KeyRound, FolderSearch, Plus, RotateCcw, Search, SlidersHorizontal, Trash2, Users, X } from 'lucide-react'
import type { CatalogCard, Detected, Detection, Profile, Provider, Settings, Workspace } from '../types'
import {
  DEFAULT_CLI_EFFORTS,
  REASONING_LEVELS,
  assignProfileIds,
  costLabel,
  detectionOf,
  formatBenchmarkDetail,
  formatTokenPrice,
  formatTokenPriceDetail,
  groupModelsByBase,
  joinModelLevel,
  modelOptions,
  money,
  resolveCliKey,
  slugify,
  speedLabel,
  splitModelLevel,
  when,
} from '../format'
import { LicensePanel } from './LicensePanel'
import { AgentsExport } from './AgentsExport'
import { ExecutorSuggestions, OrchestratorSuggestions } from './ExecutorSuggestions'
import { publishNewSessionProbe, publishScanResult, publishSettingsProbe } from './tourProbe'
import { THEME_LIST, normalizeThemeId, type ThemeId } from './office/themes'
import { forgetWorkspace } from '../workspaceActions'
import { api, hasNativeDialogs, isOpenMode, notify, pickFolder, run, setActiveWorkspace, useApp } from '../store'
import { cliEffortNote } from '../format'
import { getLang, resolveLang, setLang, translate, useLang, useT, type Lang, type MessageKey } from '../i18n'

const themeName = (id: ThemeId) => translate(`office.theme.${id}.name` as MessageKey)
const themeDesc = (id: ThemeId) => translate(`office.theme.${id}.description` as MessageKey)

export function Modal({ title, onClose, children, wide }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  const t = useT()
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])
  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className={`modal ${wide ? 'modal-wide' : ''}`} role="dialog" aria-label={title}>
        <header className="modal-head">
          <h2>{title}</h2>
          <button className="icon-btn" onClick={onClose} aria-label={t('common.close')}>
            <X size={16} />
          </button>
        </header>
        {children}
      </div>
    </div>
  )
}

const csv = (list: string[]) => list.join(', ')
const fromCsv = (text: string) =>
  text
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean)
// Argumentos: separados por espaço, com aspas para agrupar.
const args = (list: string[]) => list.map((a) => (/\s/.test(a) ? `"${a}"` : a)).join(' ')
const fromArgs = (text: string) => (text.match(/"[^"]*"|\S+/g) ?? []).map((a) => a.replace(/^"|"$/g, ''))

/** Modelos listados pelo CLI instalado; o valor atual entra na lista mesmo que não venha dele. */
function ModelSelect({ value, options, onChange, className }: { value: string; options: string[]; onChange: (v: string) => void; className?: string }) {
  const t = useT()
  return (
    <select className={className} value={value} onChange={(e) => onChange(e.target.value)}>
      {[...new Set(['default', ...options, value])].map((m) => (
        <option key={m} value={m}>
          {m === 'default' ? t('dialogs.modelDefault') : m}
        </option>
      ))}
    </select>
  )
}

// ------------------------------------------------------------------------------ workspace
export function NewWorkspaceDialog({ onClose, cwd: initialCwd }: { onClose: () => void; cwd?: string }) {
  const t = useT()
  const settings = useApp((s) => s.settings)
  const workspaces = useApp((s) => s.workspaces)
  const [name, setName] = useState('')
  const [cwd, setCwd] = useState(initialCwd ?? '')
  const [slug, setSlug] = useState('')
  const [orchestrator, setOrchestrator] = useState(settings?.general.default_orchestrator ?? '')
  const [busy, setBusy] = useState(false)
  const [pickError, setPickError] = useState(false)
  const folderInput = useRef<HTMLInputElement>(null)
  const orchestrators = settings?.orchestrators ?? []
  const hasFolder = cwd.trim().length > 0
  useEffect(() => {
    publishNewSessionProbe({ newSessionOpen: true, newSessionHasFolder: hasFolder })
  }, [hasFolder])
  useEffect(() => () => publishNewSessionProbe(null), [])

  // Slug sugerido: nome (ou pasta) sem acento; se já existir, ganha um número no fim.
  const taken = new Set(Object.values(workspaces).map((w) => w.slug))
  const base = slugify(name || cwd.split(/[\\/]/).filter(Boolean).pop() || '') || 'sessao'
  let suggested = base
  for (let n = 2; taken.has(suggested); n++) suggested = `${base}${n}`
  const finalSlug = slugify(slug) || suggested

  const browse = async () => {
    setPickError(false)
    const { path, error } = await pickFolder()
    if (path) setCwd(path)
    else if (error) {
      setPickError(true) // falhou (não foi cancelamento): o usuário digita/cola o caminho
      folderInput.current?.focus()
    }
  }
  const create = async () => {
    setBusy(true)
    const ws = await run('POST', '/api/workspaces', { name, cwd, orchestrator, slug: finalSlug })
    setBusy(false)
    if (ws) {
      setActiveWorkspace(ws.id)
      onClose()
    }
  }

  return (
    <Modal title={initialCwd ? t('dialogs.newWorkspace.titleSession') : t('dialogs.newWorkspace.titleProject')} onClose={onClose}>
      <div className="form" data-tour="new-ws">
        <p className="hint">
          {t('dialogs.newWorkspace.hintBefore')}
          <code>{finalSlug}-1</code>, <code>{finalSlug}-2</code>
          {t('dialogs.newWorkspace.hintMiddle')}
          <b>{t('dialogs.newWorkspace.hintBold')}</b>
          {t('dialogs.newWorkspace.hintAfter')}
        </p>
        <label>
          {t('dialogs.newWorkspace.folder')}
          <div className="row" data-tour="new-ws-folder">
            <input ref={folderInput} value={cwd} onChange={(e) => setCwd(e.target.value)} placeholder={t('dialogs.newWorkspace.folderPlaceholder')} autoFocus />
            {hasNativeDialogs() && (
              <button className="btn" onClick={browse}>
                <FolderSearch size={14} /> {t('dialogs.newWorkspace.browse')}
              </button>
            )}
          </div>
          {pickError && <span className="error">{t('dialogs.newWorkspace.pickFailed')}</span>}
        </label>
        <div className="grid2">
          <label>
            {t('dialogs.newWorkspace.slug')}
            <input value={slug} onChange={(e) => setSlug(e.target.value)} placeholder={suggested} />
          </label>
          <label>
            {t('dialogs.newWorkspace.name')}
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder={t('dialogs.newWorkspace.namePlaceholder')} />
          </label>
        </div>
        {taken.has(finalSlug) && <p className="error">{t('dialogs.newWorkspace.slugTaken', { slug: finalSlug })}</p>}
        <label>
          {t('dialogs.newWorkspace.orchestrator')}
          <select value={orchestrator} onChange={(e) => setOrchestrator(e.target.value)}>
            {orchestrators.map((o) => (
              <option key={o.id} value={o.id}>
                {o.label || o.id} — {o.provider} · {o.model}
              </option>
            ))}
          </select>
        </label>
        {orchestrators.length === 0 && <p className="error">{t('dialogs.newWorkspace.noOrchestrator')}</p>}
      </div>
      <footer className="modal-foot">
        <button className="btn" onClick={onClose}>
          {t('common.cancel')}
        </button>
        <button
          className="btn primary"
          data-tour="new-ws-start"
          onClick={create}
          disabled={busy || !cwd.trim() || orchestrators.length === 0 || taken.has(finalSlug)}
        >
          {busy ? t('dialogs.newWorkspace.opening') : t('dialogs.newWorkspace.start')}
        </button>
      </footer>
    </Modal>
  )
}

// ------------------------------------------------------------------------------ histórico de sessões
export function SessionsDialog({ onClose, onNew }: { onClose: () => void; onNew: () => void }) {
  const t = useT()
  const workspaces = useApp((s) => s.workspaces)
  const agents = useApp((s) => s.agents)
  const usage = useApp((s) => s.usage)
  const settings = useApp((s) => s.settings)
  const [busy, setBusy] = useState<string | null>(null)
  // Nome do agente do orquestrador priorizando sessão/agente antes de recorrer às configurações.
  const orchestratorName = (w: Workspace) => {
    const orch = w.orchestrator_id ? agents[w.orchestrator_id] : undefined
    return (
      orch?.profile_label?.trim() ||
      w.orchestrator_label?.trim() ||
      settings?.orchestrators.find((o) => o.id === w.orchestrator_profile)?.label?.trim() ||
      w.orchestrator_profile
    )
  }
  const list = Object.values(workspaces).sort(
    (a, b) => Number(b.open) - Number(a.open) || (b.closed_at ?? b.created_at) - (a.closed_at ?? a.created_at),
  )
  const clis = (id: string) => Object.values(agents).filter((a) => a.workspace_id === id && a.role !== 'orchestrator')

  const go = (id: string) => {
    setActiveWorkspace(id)
    onClose()
  }
  const resume = async (id: string) => {
    setBusy(id)
    try {
      if (await run('POST', `/api/workspaces/${id}/resume`)) go(id)
    } finally {
      setBusy(null)
    }
  }
  const forget = (id: string) => void forgetWorkspace(workspaces[id])

  return (
    <Modal title={t('dialogs.sessions.title')} onClose={onClose} wide>
      <div className="modal-scroll">
        <div className="form">
          <div className="row">
            <p className="hint grow">
              {t('dialogs.sessions.hintBefore')}
              <b>{t('dialogs.sessions.hintBold')}</b>
              {t('dialogs.sessions.hintAfter')}
            </p>
            <button className="btn primary" onClick={onNew}>
              <Plus size={14} /> {t('dialogs.sessions.new')}
            </button>
          </div>
          {list.length === 0 && <p className="muted">{t('dialogs.sessions.empty')}</p>}
          {list.map((w) => {
            const used = clis(w.id)
            return (
              <div key={w.id} className={`card session-card ${w.open ? 'session-open' : ''}`}>
                <div className="card-head">
                  <span className={`dot ${w.open ? 'dot-running' : 'dot-idle'}`} />
                  <b>{w.slug}</b>
                  {w.name !== w.slug && <span className="muted">{w.name}</span>}
                  <span className="grow" />
                  <span className="muted small">
                    {w.open ? t('dialogs.sessions.open') : t('dialogs.sessions.closed', { when: when(w.closed_at) })} · {t('dialogs.sessions.created', { when: when(w.created_at) })}
                  </span>
                </div>
                <div className="session-meta muted small">
                  <span title={w.cwd}>
                    <FolderOpen size={12} /> {w.cwd}
                  </span>
                  <span>{t('dialogs.sessions.orchestrator', { name: orchestratorName(w) })}</span>
                  <span>{t(used.length === 1 ? 'dialogs.sessions.clis.one' : 'dialogs.sessions.clis.other', { count: used.length })}</span>
                  <span>{t('dialogs.sessions.cost', { cost: money(usage?.by_workspace?.[w.id] ?? 0) })}</span>
                </div>
                {used.length > 0 && (
                  <div className="session-clis">
                    {used.map((a) => (
                      <span key={a.id} className={`chip s-${a.status}`} title={`${a.title}\n${a.provider_id} · ${a.model}`}>
                        {a.name} · {a.provider_id}
                      </span>
                    ))}
                  </div>
                )}
                <div className="row">
                  <span className="grow" />
                  <button className="btn danger-ghost" onClick={() => forget(w.id)} title={t('dialogs.sessions.forgetTitle')}>
                    <Trash2 size={14} />
                  </button>
                  {w.open ? (
                    <button className="btn" onClick={() => go(w.id)}>
                      {t('dialogs.sessions.goTo')}
                    </button>
                  ) : (
                    <button className="btn primary" onClick={() => resume(w.id)} disabled={busy === w.id}>
                      <RotateCcw size={14} /> {busy === w.id ? t('dialogs.sessions.resuming') : t('dialogs.sessions.resume')}
                    </button>
                  )}
                </div>
              </div>
            )
          })}
        </div>
      </div>
    </Modal>
  )
}

// ------------------------------------------------------------------------------ sessão avulsa
export function NewSessionDialog({ workspaceId, onClose }: { workspaceId: string; onClose: () => void }) {
  const t = useT()
  const settings = useApp((s) => s.settings)
  const detected = useApp((s) => s.detected)
  const providers = (settings?.providers ?? []).filter((p) => p.enabled)
  const [provider, setProvider] = useState(providers[0]?.id ?? '')
  const [model, setModel] = useState('default')
  const [title, setTitle] = useState('')
  const current = providers.find((p) => p.id === provider)

  const open = async () => {
    const agent = await run('POST', `/api/workspaces/${workspaceId}/sessions`, { provider, model, title })
    if (agent) onClose()
  }

  return (
    <Modal title={t('dialogs.newSession.title')} onClose={onClose}>
      <div className="form">
        <p className="hint">{t('dialogs.newSession.hint')}</p>
        <label>
          {t('dialogs.newSession.provider')}
          <select value={provider} onChange={(e) => (setProvider(e.target.value), setModel('default'))}>
            {providers.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          {t('dialogs.newSession.model')}
          <ModelSelect value={model} options={modelOptions(current, detected)} onChange={setModel} />
        </label>
        <label>
          {t('dialogs.newSession.titleOptional')}
          <input value={title} onChange={(e) => setTitle(e.target.value)} />
        </label>
      </div>
      <footer className="modal-foot">
        <button className="btn" onClick={onClose}>
          {t('common.cancel')}
        </button>
        <button className="btn primary" onClick={open} disabled={!provider}>
          {t('dialogs.newSession.open')}
        </button>
      </footer>
    </Modal>
  )
}

// ------------------------------------------------------------------------------ configurações
type Tab = 'providers' | 'roles' | 'general' | 'license'

function pruneRolesForProvider(draft: Settings, providerId: string): Pick<Settings, 'orchestrators' | 'executors' | 'general'> {
  const orchestrators = draft.orchestrators.filter((p) => p.provider !== providerId)
  const executors = draft.executors.filter((p) => p.provider !== providerId)
  let default_orchestrator = draft.general.default_orchestrator
  if (!orchestrators.some((o) => o.id === default_orchestrator)) {
    default_orchestrator = orchestrators[0]?.id ?? ''
  }
  return {
    orchestrators,
    executors,
    general: { ...draft.general, default_orchestrator },
  }
}

function blankProvider(existing: Provider[]): Provider {
  let n = existing.length + 1
  while (existing.some((p) => p.id === `ia${n}`)) n++
  return {
    id: `ia${n}`,
    name: translate('dialogs.settings.providers.newName'),
    command: '',
    adapter: 'generic',
    models: [],
    args: [],
    model_args: ['--model', '{model}'],
    prompt_args: [],
    mcp_args: [],
    dir_args: [],
    models_cmd: [],
    auto_args: [],
    resume_args: [],
    env: {},
    enabled: true,
  }
}

function ProviderCard({
  provider,
  onChange,
  onRemove,
}: {
  provider: Provider
  onChange: (p: Provider) => void
  onRemove: () => void
}) {
  const t = useT()
  // Começa com a varredura do app (feita ao abrir e ao salvar); "Verificar" refaz só para esta IA.
  const scanned = useApp((s) => detectionOf(provider.id, s.detected))
  const [checked, setChecked] = useState<Detection | null>(null)
  const detection = checked ?? scanned ?? null
  const [checking, setChecking] = useState(false)
  const [advanced, setAdvanced] = useState(false)
  // Visual apenas: IA já configurada começa recolhida (resumo na linha); IA nova começa aberta.
  const [open, setOpen] = useState(() => !provider.command.trim())
  const set = (patch: Partial<Provider>) => onChange({ ...provider, ...patch })

  const check = async () => {
    if (!provider.command.trim()) return
    setChecking(true)
    try {
      setChecked(await api<Detection>('POST', '/api/detect', { command: provider.command, models_cmd: provider.models_cmd }))
    } catch (err) {
      notify(String(err), 'error')
    }
    setChecking(false)
  }

  return (
    <div className={`card settings-provider ${provider.enabled ? '' : 'card-off'}`}>
      <div className="card-head settings-provider-head">
        <button
          type="button"
          className="icon-btn"
          onClick={() => setOpen((v) => !v)}
          aria-expanded={open}
          title={open ? t('dialogs.settings.providers.collapse') : t('dialogs.settings.providers.expand')}
        >
          {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
        </button>
        <input className="card-title" value={provider.name} onChange={(e) => set({ name: e.target.value })} aria-label={t('dialogs.settings.providers.nameAria')} />
        <span className="settings-provider-status">
          {detection ? (
            <span className={`settings-badge ${detection.installed ? 'ok' : 'crit'}`}>
              {detection.installed ? <CheckCircle2 size={12} /> : <CircleAlert size={12} />}
              {detection.installed ? `v${detection.version || '?'}` : t('dialogs.settings.providers.notFound')}
            </span>
          ) : (
            <span className="settings-badge">{t('dialogs.settings.providers.notChecked')}</span>
          )}
          {detection?.installed && detection.models.length > 0 && (
            <span className="settings-badge">
              {t(detection.models.length === 1 ? 'dialogs.settings.providers.modelsCount.one' : 'dialogs.settings.providers.modelsCount.other', {
                count: detection.models.length,
              })}
            </span>
          )}
        </span>
        <label className="toggle">
          <input type="checkbox" checked={provider.enabled} onChange={(e) => set({ enabled: e.target.checked })} /> {t('dialogs.settings.providers.active')}
        </label>
        <button className="icon-btn" title={t('dialogs.settings.providers.removeTitle')} onClick={onRemove}>
          <Trash2 size={14} />
        </button>
      </div>
      {open && (
      <>
      <div className="grid2">
        <label>
          {t('dialogs.settings.providers.id')}
          <input value={provider.id} onChange={(e) => set({ id: e.target.value.trim() })} />
        </label>
        <label>
          {t('dialogs.settings.providers.adapter')}
          <select value={provider.adapter} onChange={(e) => set({ adapter: e.target.value as Provider['adapter'] })}>
            <option value="claude">{t('dialogs.settings.providers.adapterClaude')}</option>
            <option value="generic">{t('dialogs.settings.providers.adapterGeneric')}</option>
          </select>
        </label>
        <label className="span2">
          {t('dialogs.settings.providers.command')}
          <div className="row">
            <input value={provider.command} onChange={(e) => set({ command: e.target.value })} onBlur={check} placeholder={t('dialogs.settings.providers.commandPlaceholder')} />
            <button className="btn" onClick={check} disabled={checking}>
              <Search size={14} /> {checking ? t('dialogs.settings.providers.checking') : t('dialogs.settings.providers.check')}
            </button>
          </div>
          {detection && (
            <span className={detection.installed ? 'ok-line' : 'error'}>
              {detection.installed ? <CheckCircle2 size={13} /> : <CircleAlert size={13} />}{' '}
              {detection.installed
                ? t('dialogs.settings.providers.versionFound', { version: detection.version || '?', path: detection.path ?? '' })
                : t('dialogs.settings.providers.notInPath')}
            </span>
          )}
        </label>
        <div className="span2 model-list">
          <span className="muted small">
            {detection?.models.length
              ? isCodex(provider.command)
                ? t('dialogs.settings.providers.codexCatalog')
                : t('dialogs.settings.providers.modelsListed', { cmd: `${provider.command} ${provider.models_cmd.join(' ')}` })
              : provider.models_cmd.length
                ? t('dialogs.settings.providers.modelsNoneListed')
                : t('dialogs.settings.providers.modelsNoCmd')}
          </span>
          {detection?.models.map((m) => (
            <span key={m} className="chip">
              {m}
            </span>
          ))}
        </div>
        <label className="span2">
          {t('dialogs.settings.providers.extraModels')}
          <input value={csv(provider.models)} onChange={(e) => set({ models: fromCsv(e.target.value) })} placeholder="opus, sonnet" />
        </label>
        <label className="span2">
          {t('dialogs.settings.providers.extraArgs')}
          <input value={args(provider.args)} onChange={(e) => set({ args: fromArgs(e.target.value) })} placeholder="--verbose" />
        </label>
      </div>
      <button className="link" onClick={() => setAdvanced((v) => !v)}>
        {advanced ? '▾' : '▸'}{' '}
        {t('dialogs.settings.providers.advancedLabel', {
          extra: provider.adapter === 'generic' ? t('dialogs.settings.providers.advancedGenericExtra') : '',
        })}
      </button>
      {advanced && (
        <div className="grid2">
          <label className="span2">
            {t('dialogs.settings.providers.autoArgs')}
            <input value={args(provider.auto_args)} onChange={(e) => set({ auto_args: fromArgs(e.target.value) })} placeholder="--yolo" />
          </label>
          <label className="span2">
            {t('dialogs.settings.providers.modelsCmd')}
            <input value={args(provider.models_cmd)} onChange={(e) => set({ models_cmd: fromArgs(e.target.value) })} placeholder="models" />
          </label>
        </div>
      )}
      {provider.adapter === 'generic' && (
        <>
          {advanced && (
            <div className="grid2">
              <label className="span2">
                {t('dialogs.settings.providers.modelArgs')}
                <input value={args(provider.model_args)} onChange={(e) => set({ model_args: fromArgs(e.target.value) })} />
              </label>
              <label className="span2">
                {t('dialogs.settings.providers.promptArgs')}
                <input value={args(provider.prompt_args)} onChange={(e) => set({ prompt_args: fromArgs(e.target.value) })} placeholder='-i "{prompt}"' />
              </label>
              <label className="span2">
                {t('dialogs.settings.providers.dirArgs')}
                <input value={args(provider.dir_args)} onChange={(e) => set({ dir_args: fromArgs(e.target.value) })} placeholder="--add-dir {dir}" />
              </label>
              <label className="span2">
                {t('dialogs.settings.providers.mcpArgs')}
                <input value={args(provider.mcp_args)} onChange={(e) => set({ mcp_args: fromArgs(e.target.value) })} placeholder="--mcp-config {mcp_config}" />
              </label>
              <label className="span2">
                {t('dialogs.settings.providers.resumeArgs')}
                <input value={args(provider.resume_args)} onChange={(e) => set({ resume_args: fromArgs(e.target.value) })} placeholder="--resume {session_id}" />
              </label>
              <p className="hint span2">{t('dialogs.settings.providers.genericHint')}</p>
            </div>
          )}
        </>
      )}
      </>
      )}
    </div>
  )
}

// Espelha Provider.supports_mcp (settings.py): o agy recebe o MCP por uma entrada global que o app registra.
const isCodex = (command: string) => /^codex(\.(exe|cmd|bat))?$/i.test(command.trim().split(/[\\/]/).pop() ?? '')
// Fonte única: o backend decide (`can_orchestrate`); adaptador/MCP editados no rascunho ainda valem.
const supportsMcp = (p: Provider) => !!p.can_orchestrate || p.adapter === 'claude' || p.mcp_args.length > 0

// ------------------------------------------------------------------------------ catálogo de capacidades
/** Executor novo, sem id (o backend gera ao salvar) nem nome; strengths/avoid_for/cost_tier nulos = herda do catálogo. */
function newExecutor(provider: string, model: string): Profile {
  return { id: '', provider, model, label: '', description: '', strengths: null, avoid_for: null, cost_tier: null, effort: '' }
}

import { catalogCardKey } from '../catalogKey'

const cardCache = new Map<string, Promise<CatalogCard>>()

/** Ficha do catálogo para a IA + modelo de um perfil (vale também para IA ainda não salva). */
function useCatalogCard(provider: Provider | undefined, model: string): CatalogCard | null {
  const lang = useLang() // o idioma entra na chave: trocar o idioma refaz a ficha (observações no idioma da UI)
  const key = catalogCardKey(provider, model, lang)
  const [card, setCard] = useState<CatalogCard | null>(null)
  useEffect(() => {
    if (!key) return
    let pending = cardCache.get(key)
    if (!pending) {
      const [id, command, adapter, m, language] = JSON.parse(key) as string[]
      pending = api<CatalogCard>('POST', '/api/catalog/resolve', { provider: { id, command, adapter }, model: m, language })
      cardCache.set(key, pending)
      pending.catch(() => cardCache.delete(key))
    }
    let alive = true
    pending.then((c) => alive && setCard(c)).catch(() => undefined)
    return () => {
      alive = false
    }
  }, [key])
  return card
}

const ESTIMATED_KEYS: Record<string, MessageKey> = {
  cost: 'dialogs.settings.catalog.est.cost',
  speed: 'dialogs.settings.catalog.est.speed',
  context_k: 'dialogs.settings.catalog.est.context_k',
  power: 'dialogs.settings.catalog.est.power',
  weaknesses: 'dialogs.settings.catalog.est.weaknesses',
  mcp: 'dialogs.settings.catalog.est.mcp',
  shell: 'dialogs.settings.catalog.est.shell',
}
const yesNo = (v: boolean | null) =>
  v === null ? '?' : v ? translate('dialogs.settings.catalog.yes') : translate('dialogs.settings.catalog.no')
const contextLabel = (k: number | null) =>
  k === null ? '?' : k >= 1000 ? `${(k / 1000).toLocaleString(getLang(), { maximumFractionDigits: 2 })}M` : `${k}k`

type TypeState = 'neutral' | 'strong' | 'avoid'
const NEXT_STATE: Record<TypeState, TypeState> = { neutral: 'strong', strong: 'avoid', avoid: 'neutral' }
const STATE_KEYS: Record<TypeState, MessageKey> = {
  neutral: 'dialogs.settings.catalog.state.neutral',
  strong: 'dialogs.settings.catalog.state.strong',
  avoid: 'dialogs.settings.catalog.state.avoid',
}

/** Faixa informativa de aptidão, preço por 1M tokens e benchmarks de um orquestrador. */
function OrchestratorFields({ profile, provider }: { profile: Profile; provider: Provider | undefined }) {
  const t = useT()
  const card = useCatalogCard(provider, profile.model)
  if (!card) return null
  const fit = card.orchestrator_fit
  return (
    <div className="orch-fields">
      {fit === 'ideal' && <span className="meta-pill ok">{t('dialogs.settings.catalog.fitIdeal')}</span>}
      {fit === 'good' && <span className="meta-pill accent">{t('dialogs.settings.catalog.fitGood')}</span>}
      {fit === 'avoid' && <span className="meta-pill warn">{t('dialogs.settings.catalog.fitAvoid')}</span>}
      <span className="meta-pill price" title={formatTokenPriceDetail(card.price, card.blended_price, card.price_note)}>
        {formatTokenPrice(card.price, card.price_note)}
      </span>
      {card.benchmark_avg != null && (
        <span className="meta-pill accent" title={formatBenchmarkDetail(card.benchmark_avg, card.benchmarks)}>
          {t('dialogs.settings.catalog.benchChip', { score: Math.round(card.benchmark_avg) })}
        </span>
      )}
      <span className="catalog-line">
        {t('dialogs.settings.catalog.orchSummary', {
          name: card.match === 'generic' ? t('dialogs.settings.catalog.outOfCatalog') : card.model_name,
          level: card.level ? t('dialogs.settings.catalog.level', { level: card.level }) : '',
          power: Number(card.power.toFixed(1)),
          speed: speedLabel(card.speed),
          ctx: contextLabel(card.context_k),
        })}
      </span>
      {card.orchestrator_note && <span className="orch-note">{card.orchestrator_note}</span>}
    </div>
  )
}

/**
 * Campos de escolha de um executor: descrição, tipos de tarefa (neutro → forte → evitar), custo e a
 * ficha do catálogo. Tracejado = valor herdado do catálogo; o que o usuário marca vale sobre ele.
 */
function ExecutorFields({ profile, provider, onChange }: { profile: Profile; provider: Provider | undefined; onChange: (patch: Partial<Profile>) => void }) {
  const t = useT()
  const taskTypes = useApp((s) => s.taskTypes)
  const card = useCatalogCard(provider, profile.model)
  const strengths = profile.strengths ?? (card ? [...card.strengths, ...card.strengths_est] : [])
  const avoid = profile.avoid_for ?? card?.avoid_for ?? []
  const overridden = profile.strengths !== null || profile.avoid_for !== null || profile.cost_tier !== null
  const stateOf = (typeId: string): TypeState => (avoid.includes(typeId) ? 'avoid' : strengths.includes(typeId) ? 'strong' : 'neutral')
  const cycle = (typeId: string) => {
    const next = NEXT_STATE[stateOf(typeId)]
    onChange({
      strengths: next === 'strong' ? [...strengths.filter((x) => x !== typeId), typeId] : strengths.filter((x) => x !== typeId),
      avoid_for: next === 'avoid' ? [...avoid.filter((x) => x !== typeId), typeId] : avoid.filter((x) => x !== typeId),
    })
  }
  const details = card
    ? [
        card.summary,
        card.note,
        formatTokenPriceDetail(card.price, card.blended_price, card.price_note),
        formatBenchmarkDetail(card.benchmark_avg, card.benchmarks),
        t('dialogs.settings.catalog.sources'),
        ...card.sources,
      ]
        .filter(Boolean)
        .join('\n')
    : ''

  return (
    <div className="exec-fields">
      <input
        className="w-desc"
        value={profile.description}
        onChange={(e) => onChange({ description: e.target.value })}
        placeholder={card?.summary || t('dialogs.settings.catalog.descPlaceholder')}
      />
      <div className="type-chips">
        {Object.entries(taskTypes).map(([typeId, label]) => {
          const state = stateOf(typeId)
          const inherited = state !== 'neutral' && (state === 'avoid' ? profile.avoid_for : profile.strengths) === null
          const estimated = inherited && state === 'strong' && Boolean(card?.strengths_est.includes(typeId))
          const origin = inherited
            ? t('dialogs.settings.catalog.originInherited', { est: estimated ? t('dialogs.settings.catalog.originEstimated') : '' })
            : ''
          return (
            <button
              key={typeId}
              type="button"
              className={`type-chip ${state} ${inherited ? 'inherited' : ''}`}
              onClick={() => cycle(typeId)}
              title={t('dialogs.settings.catalog.chipTitle', { label, state: t(STATE_KEYS[state]), origin })}
            >
              {state === 'strong' ? '✓ ' : state === 'avoid' ? '✕ ' : ''}
              {label}
              {estimated ? '*' : ''}
            </button>
          )
        })}
      </div>
      <div className="exec-meta">
        <label className="cost-select">
          {t('dialogs.settings.catalog.cost')}
          <select value={profile.cost_tier ?? ''} onChange={(e) => onChange({ cost_tier: e.target.value ? Number(e.target.value) : null })}>
            <option value="">
              {card ? t('dialogs.settings.catalog.costCatalogWithNum', { cost: card.cost }) : t('dialogs.settings.catalog.costCatalog')}
            </option>
            {[1, 2, 3, 4, 5].map((n) => (
              <option key={n} value={n}>
                {costLabel(n)}
              </option>
            ))}
          </select>
        </label>
        {card && (
          <>
            <span className="meta-pill price" title={formatTokenPriceDetail(card.price, card.blended_price, card.price_note)}>
              {formatTokenPrice(card.price, card.price_note)}
            </span>
            {card.benchmark_avg != null && (
              <span className="meta-pill accent" title={formatBenchmarkDetail(card.benchmark_avg, card.benchmarks)}>
                {t('dialogs.settings.catalog.benchChip', { score: Math.round(card.benchmark_avg) })}
              </span>
            )}
            <span className="catalog-line" title={details}>
              {t('dialogs.settings.catalog.execSummary', {
                name: card.match === 'generic' ? t('dialogs.settings.catalog.outOfCatalog') : card.model_name,
                level: card.level ? t('dialogs.settings.catalog.level', { level: card.level }) : '',
                power: Number(card.power.toFixed(1)),
                speed: speedLabel(card.speed),
                ctx: contextLabel(card.context_k),
                mcp: yesNo(card.mcp),
                shell: yesNo(card.shell),
              })}
              {card.estimated.length > 0 &&
                t('dialogs.settings.catalog.estimatedSuffix', {
                  fields: card.estimated.map((e) => (ESTIMATED_KEYS[e] ? t(ESTIMATED_KEYS[e]) : e)).join(', '),
                })}
            </span>
          </>
        )}
        {overridden && (
          <button
            className="link"
            onClick={() => onChange({ strengths: null, avoid_for: null, cost_tier: null })}
            title={t('dialogs.settings.catalog.resetTitle')}
          >
            <RotateCcw size={12} /> {t('dialogs.settings.catalog.resetLabel')}
          </button>
        )}
      </div>
    </div>
  )
}

function ProfileModelEffort({
  provider,
  profile,
  onChange,
}: {
  provider: Provider | undefined
  profile: Profile
  onChange: (patch: Partial<Profile>) => void
}) {
  const t = useT()
  const detected = useApp((s) => s.detected)
  const cliEfforts = useApp((s) => s.cliEfforts)
  const card = useCatalogCard(provider, profile.model)
  const options = modelOptions(provider, detected)

  const cliKey = card?.cli ?? resolveCliKey(provider, cliEfforts)
  const spec =
    cliEfforts[cliKey] ??
    DEFAULT_CLI_EFFORTS[cliKey] ??
    DEFAULT_CLI_EFFORTS.generic
  const effortNote = cliEffortNote(cliKey, spec.note)

  if (!provider) {
    return (
      <div className="model-effort settings-pf-model">
        <label className="settings-pf">
          <span>{t('dialogs.settings.profile.model')}</span>
          <ModelSelect className="w-model" value={profile.model} options={[]} onChange={(model) => onChange({ model })} />
        </label>
      </div>
    )
  }

  if (spec.mode === 'model_suffix') {
    const grouped = groupModelsByBase(options)
    const { base: currentBase, level: currentLevel } = splitModelLevel(profile.model)
    const availableLevels = grouped.levelsByBase[currentBase] ?? []
    const hasUnsuffixed = Boolean(grouped.hasUnsuffixed[currentBase])
    const levelOrder = new Map<string, number>(REASONING_LEVELS.map((l, idx) => [l, idx]))
    const levelOptions = [...new Set([...availableLevels, ...(currentLevel ? [currentLevel] : [])])].sort(
      (a, b) => (levelOrder.get(a) ?? 99) - (levelOrder.get(b) ?? 99),
    )
    const defaultLabel = card?.base_level
      ? t('dialogs.settings.profile.defaultLevel', { level: card.base_level })
      : t('dialogs.settings.profile.modelDefault')

    const handleBaseChange = (newBase: string) => {
      if (newBase === 'default') {
        onChange({ model: 'default', effort: '' })
        return
      }
      const nextAvail = grouped.levelsByBase[newBase] ?? []
      if (nextAvail.length === 0) {
        onChange({ model: newBase, effort: '' })
      } else if (currentLevel && nextAvail.includes(currentLevel)) {
        onChange({ model: joinModelLevel(newBase, currentLevel), effort: '' })
      } else if (grouped.hasUnsuffixed[newBase]) {
        onChange({ model: newBase, effort: '' })
      } else {
        const picked = nextAvail.includes('medium') ? 'medium' : nextAvail[0]
        onChange({ model: joinModelLevel(newBase, picked), effort: '' })
      }
    }

    const handleLevelChange = (newLevel: string) => {
      onChange({ model: joinModelLevel(currentBase, newLevel || null), effort: '' })
    }

    const canSelectLevel = levelOptions.length > 0
    return (
      <div className="model-effort settings-pf-model">
        <label className="settings-pf">
          <span>{t('dialogs.settings.profile.model')}</span>
          <ModelSelect className="w-model" value={currentBase} options={grouped.bases} onChange={handleBaseChange} />
        </label>
        <label className="settings-pf">
          <span>{spec.label}</span>
          {canSelectLevel ? (
            <select className="w-effort" value={currentLevel ?? ''} onChange={(e) => handleLevelChange(e.target.value)} title={effortNote}>
              {(hasUnsuffixed || !currentLevel) && <option value="">{defaultLabel}</option>}
              {levelOptions.map((lvl) => (
                <option key={lvl} value={lvl}>
                  {lvl}
                </option>
              ))}
            </select>
          ) : (
            <select className="w-effort" disabled value="" title={t('dialogs.settings.profile.noReasoning')}>
              <option value="">{t('dialogs.settings.profile.modelDefault')}</option>
            </select>
          )}
        </label>
      </div>
    )
  }

  const defaultLevel = card?.default_effort ?? card?.base_level
  const flagLevels =
    profile.effort && !spec.levels.includes(profile.effort)
      ? [...spec.levels, profile.effort]
      : spec.levels

  return (
    <div className="model-effort settings-pf-model">
      <label className="settings-pf">
        <span>{t('dialogs.settings.profile.model')}</span>
        <ModelSelect className="w-model" value={profile.model} options={options} onChange={(model) => onChange({ model })} />
      </label>
      <label className="settings-pf">
        <span>{spec.label}</span>
        {spec.mode === 'flag' ? (
          <select className="w-effort" value={profile.effort ?? ''} onChange={(e) => onChange({ effort: e.target.value })} title={effortNote}>
            <option value="" title={t('dialogs.settings.profile.modelDefault')}>
              {t('dialogs.settings.profile.defaultShort')}
              {defaultLevel ? ` (${defaultLevel})` : ''}
            </option>
            {flagLevels.map((lvl) => (
              <option key={lvl} value={lvl}>
                {lvl}
              </option>
            ))}
          </select>
        ) : (
          <select className="w-effort" disabled value="" title={effortNote || t('dialogs.settings.profile.noCliReasoning')}>
            <option value="">{t('dialogs.settings.profile.modelDefault')}</option>
          </select>
        )}
      </label>
    </div>
  )
}

/** O id gerado (IA + modelo + effort), só leitura: é o que o orquestrador vê. O backend o recalcula ao salvar. */
function ProfileIdNote({ profile, liveId }: { profile: Profile; liveId: string }) {
  const t = useT()
  const pending = !profile.id || liveId !== profile.id
  const title = pending
    ? profile.id
      ? t('dialogs.settings.profile.idPendingReplace', { id: profile.id })
      : t('dialogs.settings.profile.idPending')
    : t('dialogs.settings.profile.idAuto')
  return (
    <small className={pending ? 'profile-id profile-id-pending' : 'profile-id'} title={title}>
      id: <code>{liveId}</code>
    </small>
  )
}

function ProfileTable({
  kind,
  profiles,
  providers,
  onChange,
}: {
  kind: 'orchestrators' | 'executors'
  profiles: Profile[]
  providers: Provider[]
  onChange: (list: Profile[]) => void
}) {
  const t = useT()
  const detected = useApp((s) => s.detected)
  const cliEfforts = useApp((s) => s.cliEfforts)
  const eligible = kind === 'orchestrators' ? providers.filter(supportsMcp) : providers
  const liveIds = assignProfileIds(profiles)
  const update = (i: number, patch: Partial<Profile>) => onChange(profiles.map((p, j) => (j === i ? { ...p, ...patch } : p)))
  const pickDefaultModel = (provider: Provider): string => {
    const options = modelOptions(provider, detected)
    if (kind === 'orchestrators') {
      const cliKey = resolveCliKey(provider, cliEfforts)
      if (provider.adapter === 'claude') {
        return (
          options.find((m) => m === 'opus') ??
          options.find((m) => m.includes('opus')) ??
          options.find((m) => m === 'sonnet') ??
          options.find((m) => m.includes('sonnet')) ??
          options[0] ??
          'opus'
        )
      }
      if (cliKey === 'agy') {
        return (
          options.find((m) => m.includes('carbon-medium')) ??
          options.find((m) => m.includes('argon-medium')) ??
          options[0] ??
          'default'
        )
      }
      if (cliKey === 'codex') {
        return (options.includes('gpt-6.1-sol') ? 'gpt-6.1-sol' : undefined) ?? options[0] ?? 'default'
      }
      return options[0] ?? 'default'
    }
    // Executor: o modelo que o catálogo recomenda para esta IA, quando a varredura o conhece.
    return detected?.presets.find((x) => x.id === provider.id)?.recommended_model ?? options[0] ?? 'default'
  }
  const add = () => {
    const provider = eligible[0]
    if (!provider) return notify(t('dialogs.settings.profile.noEligible'), 'error')
    onChange([
      ...profiles,
      {
        id: '', // gerado pelo backend ao salvar (IA + modelo + effort)
        provider: provider.id,
        model: pickDefaultModel(provider),
        label: '',
        description: '',
        strengths: null,
        avoid_for: null,
        cost_tier: null,
        effort: '',
      },
    ])
  }
  return (
    <div className="profiles settings-profiles" data-tour={`settings-${kind === 'orchestrators' ? 'orch' : 'exec'}-list`}>
      {profiles.map((p, i) => {
        const provider = providers.find((x) => x.id === p.provider)
        return (
          <div className="profile-row settings-profile" key={i} data-tour={kind === 'executors' && i === 0 ? 'settings-exec-fields' : undefined}>
            <label className="settings-pf settings-pf-label">
              <span>{t('dialogs.settings.profile.agentName')}</span>
              <input
                className="w-label"
                value={p.label}
                onChange={(e) => update(i, { label: e.target.value })}
                placeholder={t('dialogs.settings.profile.agentNamePlaceholder')}
                title={t('dialogs.settings.profile.agentNameTitle')}
              />
            </label>
            <label className="settings-pf settings-pf-prov">
              <span>{t('dialogs.settings.profile.provider')}</span>
              <select value={p.provider} onChange={(e) => update(i, { provider: e.target.value, model: 'default', effort: '' })}>
                {eligible.map((x) => {
                  const version = detected?.providers[x.id]?.version
                  return (
                    <option key={x.id} value={x.id}>
                      {x.name}
                      {version ? ` (v${version})` : ''}
                    </option>
                  )
                })}
              </select>
            </label>
            <ProfileModelEffort provider={provider} profile={p} onChange={(patch) => update(i, patch)} />
            <ProfileIdNote profile={p} liveId={liveIds[i]} />
            <button className="icon-btn settings-pf-del" title={t('common.remove')} aria-label={t('common.remove')} onClick={() => onChange(profiles.filter((_, j) => j !== i))}>
              <Trash2 size={14} />
            </button>
            {kind === 'orchestrators' && <OrchestratorFields profile={p} provider={provider} />}
            {kind === 'executors' && <ExecutorFields profile={p} provider={provider} onChange={(patch) => update(i, patch)} />}
          </div>
        )
      })}
      <button className="btn" onClick={add} data-tour={`settings-add-${kind}`}>
        <Plus size={14} /> {kind === 'orchestrators' ? t('dialogs.settings.profile.addOrch') : t('dialogs.settings.profile.addExec')}
      </button>
    </div>
  )
}

export function SettingsDialog({ onClose, onReplayTour, tourTab }: { onClose: () => void; onReplayTour?: () => void; tourTab?: Tab }) {
  const t = useT()
  const current = useApp((s) => s.settings)
  const settingsPath = useApp((s) => s.settingsPath)
  const openMode = useApp(isOpenMode) // base aberta: sem a aba Licença
  const [draft, setDraft] = useState<Settings | null>(current ? structuredClone(current) : null)
  const [tab, setTab] = useState<Tab>(tourTab ?? 'providers')
  const [seenTourTab, setSeenTourTab] = useState(tourTab)
  if (tourTab !== seenTourTab) {
    // o tutorial troca a aba (nos dois sentidos); ajuste durante o render, sem efeito
    setSeenTourTab(tourTab)
    if (tourTab) setTab(tourTab)
  }
  const [error, setError] = useState('')
  const [scanning, setScanning] = useState(false)
  // Referência do último estado salvo (ou inicial): `dirty` compara o rascunho com ela, não com `current`,
  // para que campos normalizados pelo backend (ex.: can_orchestrate) não deixem o rascunho "sujo".
  const [baseline, setBaseline] = useState(() => JSON.stringify(current))
  const [saving, setSaving] = useState(false)
  const savedLang = useRef(current?.general.language ?? '')
  // Prévia do idioma: ao fechar sem salvar, volta ao último idioma persistido.
  useEffect(() => () => setLang(resolveLang(savedLang.current)), [])
  const draftJson = useMemo(() => JSON.stringify(draft), [draft])
  const dirty = draftJson !== baseline
  useEffect(() => {
    publishSettingsProbe({
      providersCount: draft?.providers.length ?? 0,
      hasOrchestrator: (draft?.orchestrators.length ?? 0) > 0,
      executorsCount: draft?.executors.length ?? 0,
      detecting: scanning,
      settingsDirty: dirty,
    })
  }, [draft, scanning, dirty])
  useEffect(() => () => publishSettingsProbe(null), [])

  if (!draft) return null
  const set = (patch: Partial<Settings>) => setDraft({ ...draft, ...patch })
  const liveOrchIds = assignProfileIds(draft.orchestrators)

  const scan = async () => {
    setScanning(true)
    try {
      const found = (await api<Detected>('POST', '/api/scan')).presets
      const added: Provider[] = []
      const executors = [...draft.executors]
      for (const { detection, recommended_model, suggested_id: _suggested, ...preset } of found) {
        if (detection.installed && !draft.providers.some((p) => p.id === preset.id || p.command === preset.command)) {
          added.push(preset)
          // Cada IA nova ganha um executor com o modelo recomendado; os campos herdam do catálogo.
          if (!executors.some((e) => e.provider === preset.id))
            executors.push(newExecutor(preset.id, recommended_model ?? 'default'))
        }
      }
      if (added.length) {
        const created = executors.slice(draft.executors.length)
        set({ providers: [...draft.providers, ...added], executors })
        notify(
          t('dialogs.settings.scanAdded', {
            names: added.map((p) => p.name).join(', '),
            execPart: created.length
              ? t('dialogs.settings.scanExecPart', { models: created.map((e) => e.model).join(', ') })
              : '',
          }),
        )
      } else {
        const missing = found.filter((f) => !f.detection.installed).map((f) => f.command)
        notify(
          t('dialogs.settings.scanNone', {
            missing: missing.length ? t('dialogs.settings.scanMissing', { commands: missing.join(', ') }) : '',
          }),
        )
      }
      publishScanResult(draft.providers.length + added.length === 0)
    } catch (err) {
      notify(String(err), 'error')
    }
    setScanning(false)
  }

  const save = async () => {
    if (saving) return
    if (
      draft.general.orchestrator_extra_instructions.length > EXTRA_MAX ||
      draft.general.executor_extra_instructions.length > EXTRA_MAX
    ) {
      setError(t('dialogs.settings.error.extraTooLong'))
      return
    }
    setError('')
    setSaving(true)
    const sent = draftJson
    try {
      const saved = await api<Settings>('PUT', '/api/settings', draft)
      savedLang.current = (saved && typeof saved === 'object' ? saved.general.language : draft.general.language) ?? ''
      // Só troca o rascunho pela versão normalizada se ele não foi editado durante o PUT.
      if (saved && typeof saved === 'object') {
        setDraft((d) => (JSON.stringify(d) === sent ? structuredClone(saved) : d))
        setBaseline(JSON.stringify(saved))
      } else {
        setBaseline(sent)
      }
      notify(t('dialogs.settings.saved'))
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    }
    setSaving(false)
  }

  const sections: { id: Tab; label: string; hint: string; icon: ReactNode }[] = [
    {
      id: 'providers',
      label: t('dialogs.settings.tab.providers'),
      hint: t(draft.providers.length === 1 ? 'dialogs.settings.tab.providersHint.one' : 'dialogs.settings.tab.providersHint.other', {
        count: draft.providers.length,
      }),
      icon: <Cpu size={15} />,
    },
    {
      id: 'roles',
      label: t('dialogs.settings.tab.roles'),
      hint: t('dialogs.settings.tab.rolesHint', { orch: draft.orchestrators.length, exec: draft.executors.length }),
      icon: <Users size={15} />,
    },
    { id: 'general', label: t('dialogs.settings.tab.general'), hint: t('dialogs.settings.tab.generalHint'), icon: <SlidersHorizontal size={15} /> },
  ]
  if (!openMode)
    sections.push({ id: 'license', label: t('dialogs.settings.tab.license'), hint: t('dialogs.settings.tab.licenseHint'), icon: <KeyRound size={15} /> })

  return (
    <Modal title={t('dialogs.settings.title')} onClose={onClose} wide>
      <div className="settings">
        <nav className="settings-nav" role="tablist" aria-label={t('dialogs.settings.navAria')}>
          {sections.map((sec) => (
            <button
              key={sec.id}
              role="tab"
              aria-selected={tab === sec.id}
              className={`settings-nav-item ${tab === sec.id ? 'active' : ''}`}
              onClick={() => setTab(sec.id)}
            >
              {sec.icon}
              <span className="settings-nav-text">
                <b>{sec.label}</b>
                <small>{sec.hint}</small>
              </span>
            </button>
          ))}
        </nav>
        <div className="modal-scroll settings-scroll">
          {tab === 'providers' && (
            <div className="form settings-section" data-tour="settings-providers">
              <SectionHead
                title={t('dialogs.settings.tab.providers')}
                desc={t('dialogs.settings.providers.desc')}
              >
                <button className="btn" onClick={scan} disabled={scanning} data-tour="settings-detect">
                  <Search size={14} /> {scanning ? t('dialogs.settings.providers.scanning') : t('dialogs.settings.providers.detect')}
                </button>
                <button className="btn" onClick={() => set({ providers: [...draft.providers, blankProvider(draft.providers)] })}>
                  <Plus size={14} /> {t('dialogs.settings.providers.add')}
                </button>
              </SectionHead>
              {draft.providers.map((p, i) => (
                <ProviderCard
                  key={i}
                  provider={p}
                  onChange={(np) => {
                    const prev = draft.providers[i]
                    const providers = draft.providers.map((x, j) => (j === i ? np : x))
                    const rolePatch =
                      prev.enabled && !np.enabled ? pruneRolesForProvider(draft, prev.id) : {}
                    set({ providers, ...rolePatch })
                  }}
                  onRemove={() => {
                    const id = draft.providers[i].id
                    const providers = draft.providers.filter((_, j) => j !== i)
                    set({ providers, ...pruneRolesForProvider({ ...draft, providers }, id) })
                  }}
                />
              ))}
            </div>
          )}
          {tab === 'roles' && (
            <div className="form settings-section" data-tour="settings-roles">
              <SectionHead
                title={t('dialogs.settings.roles.orchestrators')}
                count={draft.orchestrators.length}
                desc={
                  <>
                    {t('dialogs.settings.roles.orchDescBefore')}
                    <code>agy</code>
                    {t('dialogs.settings.roles.orchDescMiddle')}
                    <code>geppetto</code>
                    {t('dialogs.settings.roles.orchDescAfter')}
                  </>
                }
              />
              <div data-tour="settings-orch-sug">
                <OrchestratorSuggestions draft={draft} onApply={set} />
              </div>
              <ProfileTable kind="orchestrators" profiles={draft.orchestrators} providers={draft.providers} onChange={(orchestrators) => set({ orchestrators })} />
              <SectionHead
                title={t('dialogs.settings.roles.executors')}
                count={draft.executors.length}
                desc={
                  <>
                    {t('dialogs.settings.roles.execDescBefore')}
                    <b>*</b>
                    {t('dialogs.settings.roles.execDescAfter')}
                  </>
                }
              />
              <div data-tour="settings-exec-sug">
                <ExecutorSuggestions draft={draft} onApply={set} />
              </div>
              <ProfileTable kind="executors" profiles={draft.executors} providers={draft.providers} onChange={(executors) => set({ executors })} />
              <AgentsExport dirty={dirty} />
            </div>
          )}
          {tab === 'license' && !openMode && (
            <div className="form settings-section">
              <SectionHead title={t('dialogs.settings.tab.license')} desc={t('dialogs.settings.license.desc')} />
              <LicensePanel />
            </div>
          )}
          {tab === 'general' && (
            <div className="form settings-section" data-tour="settings-general">
              <SectionHead title={t('dialogs.settings.general.title')} desc={t('dialogs.settings.general.desc')} />
              <div className="settings-group">
                <h4>{t('dialogs.settings.general.automationGroup')}</h4>
                <label className="toggle-line settings-toggle">
                  <input
                    type="checkbox"
                    checked={draft.general.auto_mode}
                    onChange={(e) => set({ general: { ...draft.general, auto_mode: e.target.checked } })}
                  />
                  <span>
                    <b>{t('dialogs.settings.general.autoModeBold')}</b>
                    {t('dialogs.settings.general.autoModeMiddle')}
                    <code>--permission-mode auto</code>
                    {t('dialogs.settings.general.autoModeMiddle2')}
                    <code>--dangerously-skip-permissions</code>
                    {t('dialogs.settings.general.autoModeMiddle3')}
                    <code>--yolo</code>
                    {t('dialogs.settings.general.autoModeMiddle4')}
                    <code>--force</code>
                    {t('dialogs.settings.general.autoModeMiddle5')}
                    <code>--dangerously-bypass-approvals-and-sandbox</code>
                    {t('dialogs.settings.general.autoModeAfter')}
                  </span>
                </label>
                <label className="toggle-line settings-toggle">
                  <input
                    type="checkbox"
                    checked={draft.general.notifications ?? true}
                    onChange={(e) => set({ general: { ...draft.general, notifications: e.target.checked } })}
                  />
                  <span>
                    <b>{t('dialogs.settings.general.notificationsBold')}</b>
                    {t('dialogs.settings.general.notificationsAfter')}
                  </span>
                </label>
                <label className="field settings-toggle">
                  <span>
                    <b>{t('dialogs.settings.general.trustWaitBold')}</b>
                    {t('dialogs.settings.general.trustWaitAfter')}
                  </span>
                  <input
                    type="number"
                    min={0}
                    value={draft.general.trust_wait_seconds ?? 180}
                    onChange={(e) =>
                      set({ general: { ...draft.general, trust_wait_seconds: Math.max(0, parseInt(e.target.value, 10) || 0) } })
                    }
                  />
                </label>
                <label className="field settings-toggle">
                  <span>
                    <b>{t('dialogs.settings.general.mcpTimeoutBold')}</b>
                    {t('dialogs.settings.general.mcpTimeoutAfter')}
                  </span>
                  <input
                    type="number"
                    min={0}
                    step={500}
                    value={draft.general.executor_mcp_timeout_ms ?? 8000}
                    onChange={(e) =>
                      set({ general: { ...draft.general, executor_mcp_timeout_ms: Math.max(0, parseInt(e.target.value, 10) || 0) } })
                    }
                  />
                </label>
                <label className="toggle-line settings-toggle">
                  <input
                    type="checkbox"
                    checked={draft.general.agent_stage ?? false}
                    onChange={(e) => set({ general: { ...draft.general, agent_stage: e.target.checked } })}
                  />
                  <span>
                    <b>{t('dialogs.settings.general.stageBold')}</b>
                    {t('dialogs.settings.general.stageAfter')}
                  </span>
                </label>
                <label className="settings-row">
                  <span className="settings-row-text">
                    <b>{t('dialogs.settings.general.officeTheme')}</b>
                    <small>{t('dialogs.settings.general.officeThemeHint')}</small>
                  </span>
                  <select
                    value={normalizeThemeId(draft.general.office_theme)}
                    onChange={(e) => set({ general: { ...draft.general, office_theme: normalizeThemeId(e.target.value) } })}
                  >
                    {THEME_LIST.map((th) => (
                      <option key={th.id} value={th.id} title={themeDesc(th.id)}>
                        {themeName(th.id)}
                      </option>
                    ))}
                  </select>
                </label>
                <CloseModeField general={draft.general} onChange={(patch) => set({ general: { ...draft.general, ...patch } })} />
              </div>
              <div className="settings-group" data-tour="settings-language">
                <h4>{t('dialogs.settings.general.language')}</h4>
                <div className="settings-row">
                  <span className="settings-row-text">
                    <small>{t('dialogs.settings.general.languageHint')}</small>
                  </span>
                  <Segmented<Lang>
                    ariaLabel={t('dialogs.settings.general.language')}
                    value={resolveLang(draft.general.language)}
                    options={[
                      { value: 'pt-BR', label: t('dialogs.settings.general.langPt') },
                      { value: 'en', label: t('dialogs.settings.general.langEn') },
                    ]}
                    onChange={(lang) => {
                      setLang(lang)
                      set({ general: { ...draft.general, language: lang } })
                    }}
                  />
                </div>
                {onReplayTour && (
                  <div className="settings-row">
                    <span className="settings-row-text">
                      <b>{t('dialogs.settings.general.replayTour')}</b>
                      <small>{t('dialogs.settings.general.replayTourHint')}</small>
                    </span>
                    <button className="btn" onClick={onReplayTour}>
                      {t('tour.replay')}
                    </button>
                  </div>
                )}
              </div>
              <div className="settings-group">
                <h4>{t('dialogs.settings.general.orchestrationGroup')}</h4>
                <label className="settings-row">
                  <span className="settings-row-text">
                    <b>{t('dialogs.settings.general.defaultOrch')}</b>
                    <small>{t('dialogs.settings.general.defaultOrchHint')}</small>
                  </span>
                  <select
                    value={draft.general.default_orchestrator}
                    onChange={(e) => set({ general: { ...draft.general, default_orchestrator: e.target.value } })}
                  >
                    {draft.orchestrators.map((o, idx) =>
                      o.id ? (
                        <option key={o.id} value={o.id}>
                          {o.label || liveOrchIds[idx]}
                        </option>
                      ) : null,
                    )}
                  </select>
                </label>
                <label className="settings-row">
                  <span className="settings-row-text">
                    <b>{t('dialogs.settings.general.permMode')}</b>
                    <small>{t('dialogs.settings.general.permModeHint')}</small>
                  </span>
                  <select
                    value={draft.general.permission_mode}
                    onChange={(e) => set({ general: { ...draft.general, permission_mode: e.target.value } })}
                  >
                    <option value="default">{t('dialogs.settings.general.permDefault')}</option>
                    <option value="acceptEdits">{t('dialogs.settings.general.permAcceptEdits')}</option>
                    <option value="plan">{t('dialogs.settings.general.permPlan')}</option>
                    <option value="bypassPermissions">{t('dialogs.settings.general.permBypass')}</option>
                  </select>
                </label>
                <label className="settings-row">
                  <span className="settings-row-text">
                    <b>{t('dialogs.settings.general.maxParallel')}</b>
                    <small>{t('dialogs.settings.general.maxParallelHint')}</small>
                  </span>
                  <input
                    type="number"
                    min={1}
                    max={16}
                    value={draft.general.max_parallel}
                    onChange={(e) => set({ general: { ...draft.general, max_parallel: Number(e.target.value) } })}
                  />
                </label>
                <label className="settings-row">
                  <span className="settings-row-text">
                    <b>{t('dialogs.settings.general.idleSeconds')}</b>
                    <small>{t('dialogs.settings.general.idleSecondsHint')}</small>
                  </span>
                  <input
                    type="number"
                    min={3}
                    max={600}
                    value={draft.general.idle_seconds}
                    onChange={(e) => set({ general: { ...draft.general, idle_seconds: Number(e.target.value) } })}
                  />
                </label>
              </div>
              <CustomInstructions
                general={draft.general}
                onChange={(patch) => set({ general: { ...draft.general, ...patch } })}
              />
            </div>
          )}
        </div>
      </div>
      <footer className="modal-foot settings-foot">
        {settingsPath && (
          <p className="hint grow" title={settingsPath}>
            {t('dialogs.settings.savedLocal', { path: settingsPath })}
          </p>
        )}
        {error && <span className="error grow">{error}</span>}
        {dirty && <span className="settings-dirty">{t('dialogs.settings.dirty')}</span>}
        <button className="btn" onClick={onClose}>
          {t('common.cancel')}
        </button>
        <button className="btn primary" data-tour="settings-save" onClick={save} disabled={!dirty || saving}>
          {saving ? t('common.saving') : t('common.save')}
        </button>
      </footer>
    </Modal>
  )
}

/** Cabeçalho de seção das Configurações: título (+ contagem), descrição curta e ações à direita. */
function SectionHead({ title, desc, count, children }: { title: string; desc: ReactNode; count?: number; children?: ReactNode }) {
  return (
    <header className="settings-head">
      <div className="settings-head-text">
        <h3>
          {title}
          {count !== undefined && <span className="settings-count">{count}</span>}
        </h3>
        <p className="hint">{desc}</p>
      </div>
      {children && <div className="settings-head-actions">{children}</div>}
    </header>
  )
}

const EXTRA_MAX = 4000

/** Switch segmentado (radiogroup) navegável por setas. */
export function Segmented<V extends string>({
  value,
  options,
  onChange,
  ariaLabel,
}: {
  value: V
  options: { value: V; label: string }[]
  onChange: (v: V) => void
  ariaLabel: string
}) {
  const move = (e: ReactKeyboardEvent, i: number) => {
    const delta = e.key === 'ArrowRight' || e.key === 'ArrowDown' ? 1 : e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? -1 : 0
    if (!delta) return
    e.preventDefault()
    const next = options[(i + delta + options.length) % options.length]
    onChange(next.value)
    const group = e.currentTarget.parentElement
    window.requestAnimationFrame(() => group?.querySelectorAll<HTMLElement>('[role="radio"]')[options.indexOf(next)]?.focus())
  }
  return (
    <div className="segmented" role="radiogroup" aria-label={ariaLabel}>
      {options.map((o, i) => (
        <button
          key={o.value}
          type="button"
          role="radio"
          aria-checked={value === o.value}
          tabIndex={value === o.value ? 0 : -1}
          className={`segmented-opt ${value === o.value ? 'active' : ''}`}
          onClick={() => onChange(o.value)}
          onKeyDown={(e) => move(e, i)}
        >
          {o.label}
        </button>
      ))}
    </div>
  )
}

type General = Settings['general']

function CloseModeField({ general, onChange }: { general: General; onChange: (patch: Partial<General>) => void }) {
  const t = useT()
  const mode = general.executor_close_mode ?? 'review'
  const seconds = general.executor_close_after_seconds ?? 120
  const help =
    mode === 'auto'
      ? t('dialogs.settings.general.closeAutoHelp')
      : mode === 'timer'
        ? t('dialogs.settings.general.closeTimerHelp', { seconds })
        : t('dialogs.settings.general.closeReviewHelp')
  return (
    <div className="settings-close-mode" data-tour="settings-close-mode">
      <div className="settings-row">
        <span className="settings-row-text">
          <b>{t('dialogs.settings.general.closeMode')}</b>
        </span>
        <Segmented<General['executor_close_mode']>
          ariaLabel={t('dialogs.settings.general.closeModeAria')}
          value={mode}
          options={[
            { value: 'auto', label: t('dialogs.settings.general.closeAuto') },
            { value: 'review', label: t('dialogs.settings.general.closeReview') },
            { value: 'timer', label: t('dialogs.settings.general.closeTimer') },
          ]}
          onChange={(v) => onChange({ executor_close_mode: v })}
        />
      </div>
      {mode === 'timer' && (
        <label className="settings-row">
          <span className="settings-row-text">
            <small>{t('dialogs.settings.general.closeSeconds')}</small>
          </span>
          <input
            type="number"
            min={10}
            max={3600}
            value={seconds}
            onChange={(e) =>
              onChange({ executor_close_after_seconds: Math.min(3600, Math.max(10, parseInt(e.target.value, 10) || 10)) })
            }
          />
        </label>
      )}
      <p className="hint settings-close-help">
        {help} {t('dialogs.settings.general.closeReopenNote')}
      </p>
    </div>
  )
}

interface PromptPreview {
  language: string
  orchestrator: string
  executor: string
  extra_max?: number
}

function ExtraField({
  label,
  placeholder,
  value,
  max,
  onChange,
}: {
  label: string
  placeholder: string
  value: string
  max: number
  onChange: (v: string) => void
}) {
  const t = useT()
  const over = value.length > max
  return (
    <div className="extra-field">
      <div className="extra-head">
        <b>{label}</b>
        <span className={`extra-count ${over ? 'over' : ''}`}>{t('dialogs.settings.general.extraCounter', { n: value.length, max })}</span>
        <button className="btn small" type="button" onClick={() => onChange('')} disabled={!value}>
          <RotateCcw size={12} /> {t('dialogs.settings.general.extraReset')}
        </button>
      </div>
      <textarea
        className={`extra-text ${over ? 'over' : ''}`}
        rows={4}
        value={value}
        placeholder={placeholder}
        aria-label={label}
        aria-invalid={over}
        onChange={(e) => onChange(e.target.value)}
      />
      {over && <span className="error">{t('dialogs.settings.general.extraTooLong', { max })}</span>}
    </div>
  )
}

function CustomInstructions({ general, onChange }: { general: General; onChange: (patch: Partial<General>) => void }) {
  const t = useT()
  const [open, setOpen] = useState(false)
  const [preview, setPreview] = useState<PromptPreview | null>(null)
  const [failed, setFailed] = useState(false)
  const lang = resolveLang(general.language)
  const max = preview?.extra_max ?? EXTRA_MAX
  useEffect(() => {
    if (!open) return
    let alive = true
    api<PromptPreview>('GET', `/api/prompts/preview?language=${encodeURIComponent(lang)}`)
      .then((p) => {
        if (!alive) return
        setPreview(p)
        setFailed(false)
      })
      .catch(() => alive && setFailed(true))
    return () => {
      alive = false
    }
  }, [open, lang])
  const loading = t('dialogs.settings.general.coreLoading')
  return (
    <div className="settings-group" data-tour="settings-custom">
      <h4>{t('dialogs.settings.general.customGroup')}</h4>
      <p className="hint">{t('dialogs.settings.general.customDesc')}</p>
      <ExtraField
        label={t('dialogs.settings.general.orchExtra')}
        placeholder={t('dialogs.settings.general.orchExtraPlaceholder')}
        value={general.orchestrator_extra_instructions ?? ''}
        max={max}
        onChange={(v) => onChange({ orchestrator_extra_instructions: v })}
      />
      <ExtraField
        label={t('dialogs.settings.general.execExtra')}
        placeholder={t('dialogs.settings.general.execExtraPlaceholder')}
        value={general.executor_extra_instructions ?? ''}
        max={max}
        onChange={(v) => onChange({ executor_extra_instructions: v })}
      />
      <button className="btn" type="button" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}{' '}
        {open ? t('dialogs.settings.general.coreHide') : t('dialogs.settings.general.coreShow')}
      </button>
      {open && (
        <div className="core-preview">
          {failed && <span className="error">{t('dialogs.settings.general.coreError')}</span>}
          <b>{t('dialogs.settings.general.coreOrch')}</b>
          <pre tabIndex={0}>{preview?.orchestrator ?? loading}</pre>
          <b>{t('dialogs.settings.general.coreExec')}</b>
          <pre tabIndex={0}>{preview?.executor ?? loading}</pre>
        </div>
      )}
    </div>
  )
}
