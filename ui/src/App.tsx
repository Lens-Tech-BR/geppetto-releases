import { useEffect, useRef, useState, type CSSProperties } from 'react'
import { Bug, History, Plus, Settings as SettingsIcon } from 'lucide-react'
import { isOpenMode, refreshLocalized, useApp } from './store'
import { TopBar } from './components/TopBar'
import { BrandMark } from './components/BrandMark'
import { Sidebar } from './components/Sidebar'
import { ConfirmHost } from './components/ConfirmHost'
import { WorkspaceView } from './components/WorkspaceView'
import { LicenseGate, LicenseLoading, LicenseOfflineNotice } from './components/LicensePanel'
import { MandatoryUpdateGate, UpdateBanner } from './components/UpdateBanner'
import { NewWorkspaceDialog, SessionsDialog, SettingsDialog } from './components/dialogs'
import { money } from './format'
import { BP } from './breakpoints'
import { useViewportMax } from './zoom'
import { ZoomToast } from './components/ZoomToast'
import { useLang, useT } from './i18n'
import { Tour } from './components/Tour'
import { shouldAutoOpenTour, type SettingsTab } from './components/tourSteps'
import { GuidePanel } from './components/GuidePanel'
import { BugReportDialog } from './components/BugReportDialog'
import { reportProblem } from './bugreport'

function StatusBar({ minimal = false }: { minimal?: boolean }) {
  const t = useT()
  const connected = useApp((s) => s.connected)
  const usage = useApp((s) => s.usage)
  const notices = useApp((s) => s.notices)
  const agents = useApp((s) => s.agents)
  const workspaces = useApp((s) => s.workspaces)
  const canReport = !useApp(isOpenMode)
  const list = Object.values(agents).filter((a) => workspaces[a.workspace_id]?.open)
  const working = list.filter((a) => a.status === 'running' || a.status === 'starting').length
  const open = list.filter((a) => ['starting', 'running', 'idle'].includes(a.status)).length
  const workingText = t(working === 1 ? 'app.working.one' : 'app.working.other', { count: working })
  const openText = t(open === 1 ? 'app.openClis.one' : 'app.openClis.other', { count: open })
  return (
    <footer className="statusbar">
      <span className={connected ? 'conn ok' : 'conn off'} title={connected ? t('app.connected') : t('app.reconnecting')}>
        ● <span className="sb-label">{connected ? t('app.connected') : t('app.reconnecting')}</span>
      </span>
      {!minimal && (
        <>
          <span className="sb-working" title={workingText}>
            <span className="sb-label">{workingText}</span>
            <span className="sb-short">
              {working} {t('app.workingShort')}
            </span>
          </span>
          <span className="sb-open">{openText}</span>
          <span className="sb-cost">{t('app.todayCost', { cost: money(usage?.today_cost_usd) })}</span>
        </>
      )}
      <span className="grow" />
      <div className="notices">
        {notices.map((n) => (
          <span key={n.id} className={`notice notice-${n.level}`} title={n.text}>
            <span className="notice-text">{n.text}</span>
            {canReport && n.level === 'error' && (
              <button
                type="button"
                className="notice-action"
                onClick={() => void reportProblem('error', n.report ?? { message: n.text, source: 'notice' })}
              >
                {t('bugreport.action')}
              </button>
            )}
          </span>
        ))}
      </div>
      {canReport && (
        <button
          type="button"
          className="sb-report"
          onClick={() => void reportProblem('manual')}
          title={t('bugreport.open')}
          aria-label={t('bugreport.open')}
        >
          <Bug size={13} />
          <span className="sb-label">{t('bugreport.open')}</span>
        </button>
      )}
    </footer>
  )
}

const SIDEBAR_WIDTH_KEY = 'geppetto.sidebar.width'
const SIDEBAR_DEFAULT = 250
const SIDEBAR_MIN = 180
const SIDEBAR_MAX = 520
const clampSidebarWidth = (w: number) => Math.min(SIDEBAR_MAX, Math.max(SIDEBAR_MIN, Math.round(w)))

function loadSidebarWidth(): number {
  try {
    const raw = localStorage.getItem(SIDEBAR_WIDTH_KEY)
    if (raw === null) return SIDEBAR_DEFAULT
    const n = Number(raw)
    return Number.isFinite(n) ? clampSidebarWidth(n) : SIDEBAR_DEFAULT
  } catch {
    return SIDEBAR_DEFAULT
  }
}

export default function App() {
  const t = useT()
  const active = useApp((s) => s.activeWorkspace)
  const workspace = useApp((s) => (s.activeWorkspace ? s.workspaces[s.activeWorkspace] : undefined))
  const settings = useApp((s) => s.settings)
  const hasHistory = useApp((s) => Object.values(s.workspaces).some((w) => !w.open))
  const updateAvailable = useApp((s) => s.updateAvailable)
  const license = useApp((s) => s.license)
  const openMode = useApp(isOpenMode)

  const isMandatoryUpdate = updateAvailable?.current_supported === false
  const isLicenseActive = openMode || (license !== null && license.status === 'active')
  const isLicenseBlocked = !isLicenseActive
  const isActionBlocked = isMandatoryUpdate || isLicenseBlocked

  const [dialog, setDialog] = useState<'workspace' | 'sessions' | 'settings' | 'guide' | null>(null)
  const [tour, setTour] = useState(false)
  const [settingsTab, setSettingsTab] = useState<SettingsTab | undefined>() // aba pedida pelo tutorial
  // Abre o tutorial uma única vez por execução: só com configurações carregadas, licença ativa
  // (nunca por cima do LicenseGate) e onboarding ainda não concluído.
  const tourAuto = useRef(false)
  // Idioma trocado (Configurações, prévia ou passo 1 do tutorial): busca de novo os textos do backend que vieram no snapshot.
  const lang = useLang()
  const langSeen = useRef(lang)
  useEffect(() => {
    if (langSeen.current === lang) return
    langSeen.current = lang
    void refreshLocalized(lang)
  }, [lang])
  // Primeiro uso: tutorial nunca concluído e nenhuma IA configurada ainda.
  const onboardingPending = shouldAutoOpenTour(settings?.general.onboarding_done, settings?.providers.length ?? 0)
  useEffect(() => {
    if (tourAuto.current || !onboardingPending || !isLicenseActive || isMandatoryUpdate) return
    tourAuto.current = true
    setTour(true)
  }, [onboardingPending, isLicenseActive, isMandatoryUpdate])
  const replayTour = () => {
    setDialog(null)
    setTour(true)
  }
  const [newCwd, setNewCwd] = useState<string | undefined>()
  const newSession = (cwd?: string) => {
    if (isActionBlocked) return
    setNewCwd(cwd)
    setDialog('workspace')
  }

  const [sidebarWidth, setSidebarWidth] = useState<number>(loadSidebarWidth)

  const [sidebarHidden, setSidebarHidden] = useState<boolean>(() => {
    try {
      return localStorage.getItem('geppetto.sidebar.hidden') === 'true'
    } catch {
      return false
    }
  })

  const toggleSidebar = () => {
    setSidebarHidden((prev) => {
      const next = !prev
      try {
        localStorage.setItem('geppetto.sidebar.hidden', String(next))
      } catch {
        /* armazenamento indisponível: só não lembra */
      }
      return next
    })
  }

  // Tela estreita: o menu lateral vira gaveta sobreposta (os terminais não encolhem) e começa
  // fechado; a preferência salva vale só para telas largas.
  const narrow = useViewportMax(BP.drawer)
  const [drawerOpen, setDrawerOpen] = useState(false)
  const drawer = narrow && drawerOpen
  useEffect(() => {
    if (!drawer) return
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setDrawerOpen(false)
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [drawer])
  const closeDrawer = () => setDrawerOpen(false)
  const bodyClass = narrow ? `sidebar-overlay ${drawerOpen ? 'drawer-open' : ''}` : sidebarHidden ? 'sidebar-hidden' : ''

  // Bloqueio por atualização obrigatória: isola a UI sem carregar sidebar nem projetos
  if (isMandatoryUpdate) {
    return (
      <div className="app app-gate">
        <header className="topbar topbar-gate">
          <div className="brand">
            <BrandMark size={22} /> <span className="brand-text">Geppetto</span>
          </div>
          <span className="grow" />
          <button className="icon-btn big topbar-settings" onClick={() => setDialog('settings')} title={t('topbar.settings')} aria-label={t('topbar.settings')}>
            <SettingsIcon size={17} />
          </button>
        </header>
        {updateAvailable && <UpdateBanner info={updateAvailable} />}
        <div className="body body-gate">
          <main className="main main-gate">
            <MandatoryUpdateGate info={updateAvailable} />
          </main>
        </div>
        <StatusBar minimal />
        {dialog === 'settings' && <SettingsDialog onClose={() => setDialog(null)} />}
        <ConfirmHost />
        <ZoomToast />
        <BugReportDialog />
      </div>
    )
  }

  // Enquanto desconhecida, mantém projetos isolados sem exibir a ativação.
  if (isLicenseBlocked) {
    return (
      <div className="app app-gate">
        {updateAvailable && <UpdateBanner info={updateAvailable} />}
        {license === null ? (
          <LicenseLoading />
        ) : (
          <LicenseGate
            license={license}
            onSettings={() => setDialog('settings')}
            settingsLoaded={Boolean(settings)}
          />
        )}
        <StatusBar minimal />
        {dialog === 'settings' && <SettingsDialog onClose={() => setDialog(null)} />}
        <ConfirmHost />
        <ZoomToast />
        <BugReportDialog />
      </div>
    )
  }

  return (
    <div className="app">
      <TopBar
        onSettings={() => setDialog('settings')}
        onGuide={() => setDialog('guide')}
        sidebarHidden={narrow ? !drawerOpen : sidebarHidden}
        onToggleSidebar={narrow ? () => setDrawerOpen((v) => !v) : toggleSidebar}
      />
      {updateAvailable && <UpdateBanner info={updateAvailable} />}
      {!openMode && <LicenseOfflineNotice />}
      <div className={`body ${bodyClass}`} style={{ '--sidebar-width': `${sidebarWidth}px` } as CSSProperties}>
        <Sidebar
          onNewProject={() => (closeDrawer(), newSession())}
          onNewSession={(cwd) => (closeDrawer(), newSession(cwd))}
          onNavigate={closeDrawer}
          onResizeSidebar={(w) => setSidebarWidth(clampSidebarWidth(w))}
          disabled={isActionBlocked}
        />
        {drawer && <div className="drawer-backdrop" onMouseDown={closeDrawer} aria-hidden="true" />}
        <main className="main">
          {workspace?.open ? (
            <WorkspaceView key={active} workspace={workspace} />
          ) : (
            <div className="welcome">
              <h1>Geppetto</h1>
              <p>{t('app.welcome.desc')}</p>
              <div className="row center">
                <button className="btn primary big" onClick={() => newSession()} disabled={!settings || isActionBlocked}>
                  <Plus size={16} /> {t('app.welcome.newProject')}
                </button>
                {hasHistory && (
                  <button className="btn big" onClick={() => setDialog('sessions')} disabled={isActionBlocked}>
                    <History size={16} /> {t('app.welcome.resumeSession')}
                  </button>
                )}
                <button className="btn big" onClick={() => setDialog('settings')} disabled={!settings}>
                  <SettingsIcon size={16} /> {t('app.welcome.configureAi')}
                </button>
              </div>
            </div>
          )}
        </main>
      </div>
      <StatusBar />
      {dialog === 'workspace' && <NewWorkspaceDialog cwd={newCwd} onClose={() => setDialog(null)} />}
      {dialog === 'sessions' && <SessionsDialog onClose={() => setDialog(null)} onNew={() => newSession()} />}
      {dialog === 'settings' && <SettingsDialog onClose={() => setDialog(null)} onReplayTour={replayTour} tourTab={settingsTab} />}
      {dialog === 'guide' && <GuidePanel onClose={() => setDialog(null)} onReplayTour={replayTour} />}
      {tour && (
        <Tour
          onClose={() => {
            setTour(false)
            setSettingsTab(undefined)
          }}
          onOpenGuide={() => setDialog('guide')}
          settingsOpen={dialog === 'settings'}
          openSettings={(tab) => {
            setSettingsTab(tab)
            setDialog('settings')
          }}
          closeSettings={() => setDialog((d) => (d === 'settings' ? null : d))}
        />
      )}
      <ConfirmHost />
      <ZoomToast />
      <BugReportDialog />
    </div>
  )
}
