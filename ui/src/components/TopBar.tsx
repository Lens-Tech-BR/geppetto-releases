import { BookOpen, PanelLeftClose, PanelLeftOpen, Settings as SettingsIcon, Zap } from 'lucide-react'
import { run, useApp } from '../store'
import { UsageMenu } from './UsageMenu'
import { BrandMark } from './BrandMark'
import { useT } from '../i18n'

/** Liga/desliga o modo automático salvando a configuração (vale para os CLIs abertos depois). */
function AutoModeToggle() {
  const t = useT()
  const settings = useApp((s) => s.settings)
  if (!settings) return null
  const on = settings.general.auto_mode
  const toggle = () =>
    run('PUT', '/api/settings', {
      ...settings,
      general: { ...settings.general, auto_mode: !on },
    })
  return (
    <label
      className={`auto-toggle ${on ? 'on' : ''}`}
      data-tour="auto-mode"
      title={t('topbar.autoModeTitle')}
    >
      <input type="checkbox" checked={on} onChange={toggle} aria-label={t('topbar.autoModeAria')} />
      <Zap size={13} /> <span className="auto-label">auto-mode</span>
    </label>
  )
}

export function TopBar({
  onSettings,
  onGuide,
  sidebarHidden,
  onToggleSidebar,
}: {
  onSettings: () => void
  onGuide: () => void
  /** Menu lateral fora da tela (oculto em tela larga ou gaveta fechada em tela estreita). */
  sidebarHidden: boolean
  onToggleSidebar: () => void
}) {
  const t = useT()
  const workspaces = useApp((s) => s.workspaces)
  const agents = useApp((s) => s.agents)
  const hasAttention = Object.values(agents).some((a) => workspaces[a.workspace_id]?.open && a.attention)

  return (
    <header className="topbar">
      <button
        type="button"
        className="icon-btn sidebar-toggle"
        onClick={onToggleSidebar}
        title={sidebarHidden ? t('topbar.showSidebar') : t('topbar.hideSidebar')}
        aria-label={sidebarHidden ? t('topbar.showSidebar') : t('topbar.hideSidebar')}
      >
        {sidebarHidden ? <PanelLeftOpen size={16} /> : <PanelLeftClose size={16} />}
        {sidebarHidden && hasAttention && <span className="sidebar-attention-dot" />}
      </button>
      <div className="brand">
        <BrandMark size={22} /> <span className="brand-text">Geppetto</span>
      </div>
      {/* O auto-mode entra no mesmo espaço medido dos chips para eles saberem quanto cabe. */}
      <UsageMenu before={<AutoModeToggle />} />
      <button className="icon-btn big topbar-guide" data-tour="guide" onClick={onGuide} title={t('topbar.guide')} aria-label={t('topbar.guide')}>
        <BookOpen size={17} />
      </button>
      <button className="icon-btn big topbar-settings" data-tour="settings" onClick={onSettings} title={t('topbar.settings')} aria-label={t('topbar.settings')}>
        <SettingsIcon size={17} />
      </button>
    </header>
  )
}
