import { useEffect, useRef, useState } from 'react'
import {
  AlertCircle,
  AlertTriangle,
  Check,
  Copy,
  ExternalLink,
  KeyRound,
  RefreshCw,
  Settings as SettingsIcon,
  Trash2,
  Upload,
} from 'lucide-react'
import { confirmDialog } from '../confirm'
import { PORTAL_URL, copyText, openExternal, when } from '../format'
import { ApiError, api, notify, refreshLicense, setLicense, useApp } from '../store'
import type { License, LicenseStatus } from '../types'
import { BrandMark } from './BrandMark'
import { getLang, translate, useT, type MessageKey } from '../i18n'

const ERROR_KEYS: Record<string, MessageKey> = {
  bad_format: 'license.error.bad_format',
  bad_signature: 'license.error.bad_signature',
  unknown_kid: 'license.error.unknown_kid',
  expired: 'license.error.expired',
  not_yet_valid: 'license.error.not_yet_valid',
  wrong_machine: 'license.error.wrong_machine',
  revoked: 'license.error.revoked',
  released: 'license.error.released',
  too_large: 'license.error.too_large',
  clock_rollback: 'license.error.clock_rollback',
  revalidation_required: 'license.error.revalidation_required',
  unsupported_version: 'license.error.unsupported_version',
  machine_id_unavailable: 'license.error.machine_id_unavailable',
}

const errorText = (e: { code: string; message: string }) => {
  const key = ERROR_KEYS[e.code]
  return key ? translate(key) : e.message ?? e.code
}

const STATUS_KEYS: Record<LicenseStatus, MessageKey> = {
  none: 'license.status.none',
  active: 'license.status.active',
  expired: 'license.status.expired',
  revoked: 'license.status.revoked',
  released: 'license.status.released',
  revalidation_required: 'license.status.revalidation_required',
  invalid: 'license.status.invalid',
}

function badgeOf(l: License | null): { label: string; tone: '' | 'ok' | 'warn' | 'crit' } {
  if (!l) return { label: translate('license.checking'), tone: '' }
  if (l.status === 'active') return l.plan === 'trial' ? { label: translate('license.plan.trial'), tone: 'warn' } : { label: translate(STATUS_KEYS.active), tone: 'ok' }
  if (l.status === 'expired') return { label: translate(STATUS_KEYS.expired), tone: 'crit' }
  if (l.status === 'revoked') return { label: translate(STATUS_KEYS.revoked), tone: 'crit' }
  if (l.status === 'released') return { label: translate(STATUS_KEYS.released), tone: 'crit' }
  if (l.status === 'revalidation_required') return { label: translate(STATUS_KEYS.revalidation_required), tone: 'crit' }
  if (l.status === 'invalid') return { label: translate(STATUS_KEYS.invalid), tone: 'crit' }
  return { label: translate(STATUS_KEYS.none), tone: 'warn' }
}

const planLabel = (plan: string) => {
  if (plan === 'trial') return translate('license.plan.trial')
  if (plan === 'pro') return translate('license.plan.pro')
  return plan
}

function expiry(exp: number): { date: string; rel: string; days: number } {
  const days = Math.ceil((exp * 1000 - Date.now()) / 86_400_000)
  const date = new Date(exp * 1000).toLocaleDateString(getLang(), { dateStyle: 'medium' })
  const rel =
    days > 1
      ? translate('license.expiry.inDays', { days })
      : days === 1
        ? translate('license.expiry.tomorrow')
        : days === 0
          ? translate('license.expiry.today')
          : days === -1
            ? translate('license.expiry.yesterday')
            : translate('license.expiry.agoDays', { days: -days })
  return { date, rel, days }
}

/** Dias offline restantes a partir do qual o aviso (não bloqueante) aparece. */
const OFFLINE_WARN_DAYS = 2

/** Aviso não bloqueante: licença ativa, mas o último contato online está perto de vencer (7 dias). */
export function LicenseOfflineNotice() {
  const t = useT()
  const license = useApp((s) => s.license)
  const left = license?.offline_days_left
  if (!license || license.status !== 'active' || typeof left !== 'number' || left > OFFLINE_WARN_DAYS) return null
  return (
    <div className="update-banner unsupported" role="status">
      <span className="update-text">
        {left <= 0 ? t('license.offlineWarning.today') : t('license.offlineWarning.days', { days: left })}
      </span>
    </div>
  )
}

export function CopyButton({ text, label }: { text: string; label: string }) {
  const t = useT()
  const [done, setDone] = useState(false)
  return (
    <button
      type="button"
      className="btn"
      title={label}
      aria-label={label}
      onClick={async () => {
        if (await copyText(text)) {
          setDone(true)
          window.setTimeout(() => setDone(false), 1500)
        } else notify(t('common.copyError'), 'error')
      }}
    >
      {done ? <Check size={14} /> : <Copy size={14} />}{' '}
      <span className="license-btn-label">{done ? t('common.copied') : t('common.copy')}</span>
    </button>
  )
}

function useLicenseActions() {
  const [token, setToken] = useState('')
  const [busy, setBusy] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState('')
  const fileInputRef = useRef<HTMLInputElement>(null)

  const activate = async () => {
    const value = token.trim()
    if (!value) return
    setBusy(true)
    setError('')
    try {
      const next = await api<License>('PUT', '/api/license', { token: value })
      setLicense(next)
      setToken('')
      notify(translate('license.activated'))
    } catch (err) {
      const detail = err instanceof ApiError ? (err.detail as { code?: string; message?: string } | null) : null
      if (detail && typeof detail === 'object' && detail.code) {
        setError(errorText({ code: detail.code, message: detail.message ?? '' }))
      } else {
        setError(err instanceof Error ? err.message : translate('license.activateError'))
      }
    } finally {
      setBusy(false)
    }
  }

  const handleRefreshOnline = async () => {
    setRefreshing(true)
    setError('')
    try {
      const next = await api<License>('POST', '/api/license/refresh')
      setLicense(next)
      notify(translate('license.refreshSuccess'))
    } catch (err) {
      const detail = err instanceof ApiError ? (err.detail as { code?: string; message?: string } | null) : null
      if (detail && typeof detail === 'object' && detail.code) {
        setError(errorText({ code: detail.code, message: detail.message ?? '' }))
      } else {
        notify(err instanceof Error ? err.message : translate('license.refreshError'), 'error')
      }
    } finally {
      setRefreshing(false)
    }
  }

  const handleFileImport = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (fileInputRef.current) fileInputRef.current.value = ''
    if (!file) return
    if (file.size > 4096) {
      setError(translate('license.fileTooLarge'))
      return
    }
    try {
      const text = await file.text()
      setToken(text.trim())
      setError('')
    } catch {
      setError(translate('license.fileReadError'))
    }
  }

  const remove = async () => {
    const ok = await confirmDialog({
      title: translate('license.removeTitle'),
      message: translate('license.removeMessage'),
      confirmLabel: translate('common.remove'),
      danger: true,
    })
    if (!ok) return
    try {
      await api('DELETE', '/api/license')
      setError('')
      await refreshLicense()
      notify(translate('license.removed'))
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), 'error')
    }
  }

  return {
    token,
    setToken,
    busy,
    refreshing,
    error,
    setError,
    fileInputRef,
    activate,
    handleRefreshOnline,
    handleFileImport,
    remove,
  }
}

/** Estado inicial separado da ativação: desconhecida não significa sem licença. */
export function LicenseLoading() {
  const t = useT()
  const error = useApp((s) => s.licenseLoadError)
  return (
    <main className="license-gate-main">
      <div className="license-gate-card">
        <div className="license-gate-brand">
          <BrandMark size={28} />
          <h1 className="license-gate-title">Geppetto</h1>
        </div>
        {error ? (
          <>
            <p className="error" role="alert">{error}</p>
            <button type="button" className="btn primary" onClick={() => void refreshLicense()}>
              {t('common.retry')}
            </button>
          </>
        ) : (
          <p className="license-gate-subtitle" role="status">{t('license.checking')}</p>
        )}
      </div>
    </main>
  )
}

/**
 * Tela de Abertura / Ativação de Licença (Gate) quando o usuário ainda não possui licença ativa.
 * Apresenta a identidade visual completa do Geppetto, isola projetos/sessões ao fundo
 * e guia o usuário em 2 passos claros para ativação nesta máquina.
 */
/** Link para o portal do cliente (abre no navegador do sistema). */
function PortalLink() {
  const t = useT()
  return (
    <div className="license-portal">
      <button type="button" className="btn small" onClick={() => openExternal(PORTAL_URL)} title={PORTAL_URL}>
        <ExternalLink size={12} /> <span>{t('license.openPortal')}</span>
      </button>
      <code className="license-portal-url">{PORTAL_URL.replace(/^https:\/\//, '')}</code>
    </div>
  )
}

export function LicenseGate({
  license: propLicense,
  onSettings,
  settingsLoaded = true,
}: {
  license?: License | null
  onSettings?: () => void
  settingsLoaded?: boolean
}) {
  const t = useT()
  const storeLicense = useApp((s) => s.license)
  const license = propLicense !== undefined ? propLicense : storeLicense
  const isChecking = license === null

  const {
    token,
    setToken,
    busy,
    refreshing,
    error,
    fileInputRef,
    activate,
    handleRefreshOnline,
    handleFileImport,
    remove,
  } = useLicenseActions()

  useEffect(() => {
    void refreshLicense()
  }, [])

  const badge = badgeOf(license)
  const exp = license?.exp ? expiry(license.exp) : null
  const trial = license?.plan === 'trial' && license?.status === 'active'

  return (
    <div className="license-gate-wrapper">
      <header className="license-gate-topbar">
        <div className="license-gate-brand">
          <BrandMark size={28} />
          <div className="license-gate-brand-titles">
            <span className="license-gate-brand-name">Geppetto</span>
            <span className="license-gate-brand-tagline">{t('license.tagline')}</span>
          </div>
        </div>
        <div className="license-gate-topbar-actions">
          {onSettings && (
            <button
              type="button"
              className="btn license-gate-settings-btn"
              onClick={onSettings}
              disabled={!settingsLoaded}
              title={t('license.configureAiTitle')}
            >
              <SettingsIcon size={14} />
              <span>{t('license.configureAi')}</span>
            </button>
          )}
        </div>
      </header>

      <main className="license-gate-main">
        <div className="license-gate-card">
          <header className="license-gate-header">
            <div className={`license-gate-icon-badge ${badge.tone ? `tone-${badge.tone}` : ''}`}>
              <KeyRound size={26} />
            </div>
            <div className="license-gate-heading-group">
              <div className="license-gate-badge-row">
                <span className={`license-status-badge ${badge.tone ? `badge-${badge.tone}` : ''} ${isChecking ? 'checking' : ''}`}>
                  {isChecking && <RefreshCw size={11} className="spin" />}
                  {badge.label}
                </span>
              </div>
              <h1 className="license-gate-title">{t('license.gateTitle')}</h1>
              <p className="license-gate-subtitle">{t('license.gateSubtitle')}</p>
            </div>
          </header>

          {license?.status === 'revalidation_required' && (
            <div className="license-gate-alert" role="alert">
              <div className="license-gate-alert-body">
                <AlertCircle size={18} className="license-gate-alert-icon" />
                <div className="license-gate-alert-text">
                  <strong>{t('license.revalidate.title')}</strong>
                  <p>{t('license.revalidate.body')}</p>
                </div>
              </div>
              <button
                type="button"
                className="btn small license-gate-alert-btn"
                onClick={async () => {
                  await handleRefreshOnline()
                  await refreshLicense()
                }}
                disabled={refreshing || busy}
              >
                <RefreshCw size={12} className={refreshing ? 'spin' : ''} />
                <span>{refreshing ? t('license.checkingShort') : t('license.revalidate.retry')}</span>
              </button>
            </div>
          )}

          {/* Destaque de erro de validação (expirada, revogada, outra máquina, clock_rollback) */}
          {license?.error && license.status !== 'revalidation_required' && (
            <div className="license-gate-alert" role="alert">
              <div className="license-gate-alert-body">
                <AlertCircle size={18} className="license-gate-alert-icon" />
                <div className="license-gate-alert-text">
                  <strong>{t('license.alertTitle')}</strong>
                  <p>{errorText(license.error)}</p>
                </div>
              </div>
              {license.installed && (
                <button
                  type="button"
                  className="btn small license-gate-alert-btn"
                  onClick={handleRefreshOnline}
                  disabled={refreshing || busy}
                  title={t('license.checkOnlineTitle')}
                >
                  <RefreshCw size={12} className={refreshing ? 'spin' : ''} />
                  <span>{refreshing ? t('license.checkingShort') : t('license.checkOnline')}</span>
                </button>
              )}
            </div>
          )}

          {/* Passo 1: Identificador de Hardware desta Máquina */}
          <section className="license-gate-step">
            <div className="license-step-header">
              <div className="license-step-badge">1</div>
              <div className="license-step-titles">
                <h3>{t('license.step1Title')}</h3>
                <p>{t('license.step1Desc')}</p>
                <PortalLink />
              </div>
            </div>

            {license?.machine_id_error ? (
              <div className="license-warn" role="alert">
                <AlertTriangle size={15} />
                <span>{t('license.machineIdError', { message: license.machine_id_error.message })}</span>
              </div>
            ) : (
              <div className="license-machine-box">
                <code className="license-machine-code" aria-label={t('license.machineIdAria')}>
                  {license?.machine_id ?? (isChecking ? t('license.machineIdLoading') : t('license.machineIdUnavailable'))}
                </code>
                {license?.machine_id ? (
                  <CopyButton text={license.machine_id} label={t('license.copyMachineId')} />
                ) : (
                  <button type="button" className="btn" disabled>
                    <Copy size={14} /> <span className="license-btn-label">{t('common.copy')}</span>
                  </button>
                )}
              </div>
            )}
          </section>

          {/* Passo 2: Chave de Ativação (Token / Arquivo .lic) */}
          <section className="license-gate-step">
            <div className="license-step-header">
              <div className="license-step-badge">2</div>
              <div className="license-step-titles">
                <h3>{t('license.step2Title')}</h3>
                <p>
                  {t('license.step2DescPrefix')}
                  <code>GEP1.…</code>
                  {t('license.step2DescMiddle')}
                  <code>.lic</code>
                  {t('license.step2DescSuffix')}
                </p>
              </div>
              <div className="license-step-action">
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".lic,.txt,text/plain"
                  hidden
                  onChange={handleFileImport}
                />
                <button
                  type="button"
                  className="btn small"
                  onClick={() => fileInputRef.current?.click()}
                  disabled={busy}
                  title={t('license.importLicTitle')}
                >
                  <Upload size={13} />
                  <span>{t('license.importLic')}</span>
                </button>
              </div>
            </div>

            <div className="license-token-field">
              <textarea
                className="license-textarea"
                value={token}
                onChange={(e) => setToken(e.target.value)}
                rows={3}
                spellCheck={false}
                autoComplete="off"
                autoCapitalize="off"
                autoCorrect="off"
                placeholder={t('license.tokenPlaceholder')}
                disabled={busy}
              />
            </div>

            {error && (
              <div className="license-action-error" role="alert">
                <AlertCircle size={15} />
                <span>{error}</span>
              </div>
            )}

            <div className="license-gate-button-row">
              <button
                type="button"
                className="btn primary big license-primary-activate"
                onClick={activate}
                disabled={busy || !token.trim()}
              >
                <KeyRound size={16} />
                <span>{busy ? t('license.activating') : t('license.activate')}</span>
              </button>

              {license?.installed && (
                <>
                  <button
                    type="button"
                    className="btn big"
                    onClick={handleRefreshOnline}
                    disabled={busy || refreshing}
                    title={t('license.checkInstalledTitle')}
                  >
                    <RefreshCw size={14} className={refreshing ? 'spin' : ''} />
                    <span>{refreshing ? t('license.checkingShort') : t('license.checkOnline')}</span>
                  </button>
                  <button
                    type="button"
                    className="btn danger-ghost big"
                    onClick={remove}
                    disabled={busy || refreshing}
                    title={t('license.removeLicenseTitle')}
                  >
                    <Trash2 size={14} />
                    <span>{t('license.removeLicense')}</span>
                  </button>
                </>
              )}
            </div>
          </section>

          {/* Detalhes da licença instalada (quando houver licença instalada nesta máquina) */}
          {license?.installed && (
            <section className="license-installed-card">
              <div className="license-installed-header">
                <h4>{t('license.installedCardTitle')}</h4>
                <span className={`settings-badge ${badge.tone}`}>{badge.label}</span>
              </div>
              <dl className="license-facts">
                {license.plan && (
                  <>
                    <dt>{t('license.plan')}</dt>
                    <dd>{planLabel(license.plan)}</dd>
                  </>
                )}
                {license.email && (
                  <>
                    <dt>{t('license.email')}</dt>
                    <dd className="license-wrap">{license.email}</dd>
                  </>
                )}
                {exp && (
                  <>
                    <dt>{t('license.validity')}</dt>
                    <dd className={trial || license.status === 'expired' ? (license.status === 'expired' ? 'license-crit' : 'license-trial') : ''}>
                      {exp.date} <span className="license-rel">({exp.rel})</span>
                      {trial && <span className="license-trial-note">{t('license.trialNote')}</span>}
                    </dd>
                  </>
                )}
                {(license.checked_at || license.remote_status) && (
                  <>
                    <dt>{t('license.lastCheck')}</dt>
                    <dd>
                      {license.checked_at ? when(license.checked_at) : '—'}
                      {license.remote_status && <span className="license-rel"> · {license.remote_status}</span>}
                    </dd>
                  </>
                )}
              </dl>
            </section>
          )}
        </div>
      </main>
    </div>
  )
}

/** Painel de Licença usado dentro da aba Configurações → Licença. */
export function LicensePanel() {
  const t = useT()
  const license = useApp((s) => s.license)
  const {
    token,
    setToken,
    busy,
    refreshing,
    error,
    fileInputRef,
    activate,
    handleRefreshOnline,
    handleFileImport,
    remove,
  } = useLicenseActions()

  useEffect(() => {
    void refreshLicense()
  }, [])

  if (!license) return <p className="hint">{t('license.panelLoading')}</p>

  const badge = badgeOf(license)
  const exp = license.exp ? expiry(license.exp) : null
  const trial = license.plan === 'trial' && license.status === 'active'

  return (
    <div className="license">
      <div className="settings-group">
        <h4>{t('license.panelMachineTitle')}</h4>
        {license.machine_id_error && (
          <p className="license-warn">{t('license.machineIdError', { message: license.machine_id_error.message })}</p>
        )}
        {license.machine_id && (
          <div className="license-machine">
            <code className="license-id" aria-label={t('license.machineIdAria')}>
              {license.machine_id}
            </code>
            <CopyButton text={license.machine_id} label={t('license.copyMachineId')} />
          </div>
        )}
        <p className="hint">{t('license.panelMachineHint')}</p>
        <PortalLink />
      </div>

      <div className="settings-group">
        <div className="license-group-head">
          <h4>{t('license.panelStatusTitle')}</h4>
          {license.installed && (
            <button
              type="button"
              className="btn small"
              onClick={handleRefreshOnline}
              disabled={refreshing || busy}
              title={t('license.checkOnlineTitle')}
            >
              <RefreshCw size={12} className={refreshing ? 'spin' : ''} /> {refreshing ? t('license.checkingShort') : t('license.checkOnline')}
            </button>
          )}
        </div>
        <dl className="license-facts">
          <dt>{t('license.panelSituation')}</dt>
          <dd>
            <span className={`settings-badge ${badge.tone}`}>{badge.label}</span>
          </dd>
          {license.plan && (
            <>
              <dt>{t('license.plan')}</dt>
              <dd>{planLabel(license.plan)}</dd>
            </>
          )}
          {license.email && (
            <>
              <dt>{t('license.email')}</dt>
              <dd className="license-wrap">{license.email}</dd>
            </>
          )}
          {exp && (
            <>
              <dt>{t('license.validity')}</dt>
              <dd className={trial || license.status === 'expired' ? (license.status === 'expired' ? 'license-crit' : 'license-trial') : ''}>
                {exp.date} <span className="license-rel">({exp.rel})</span>
                {trial && <span className="license-trial-note">{t('license.trialNote')}</span>}
              </dd>
            </>
          )}
          {typeof license.revalidate_by === 'number' && (
            <>
              <dt>{t('license.revalidateBy')}</dt>
              <dd className={(license.offline_days_left ?? 99) <= OFFLINE_WARN_DAYS ? 'license-crit' : ''}>
                {when(license.revalidate_by)}
              </dd>
            </>
          )}
          {(license.checked_at || license.remote_status) && (
            <>
              <dt>{t('license.panelLastOnlineCheck')}</dt>
              <dd>
                {license.checked_at ? when(license.checked_at) : '—'}
                {license.remote_status && <span className="license-rel"> · {license.remote_status}</span>}
              </dd>
            </>
          )}
        </dl>
        {license.error && <p className="error">{errorText(license.error)}</p>}
      </div>

      <div className="settings-group">
        <div className="license-group-head">
          <h4>{t('license.panelActivateTitle')}</h4>
          <div className="license-import-action">
            <input
              ref={fileInputRef}
              type="file"
              accept=".lic,.txt,text/plain"
              hidden
              onChange={handleFileImport}
            />
            <button
              type="button"
              className="btn small"
              onClick={() => fileInputRef.current?.click()}
              disabled={busy}
              title={t('license.importLicTitle')}
            >
              <Upload size={12} /> {t('license.importLic')}
            </button>
          </div>
        </div>
        <label className="license-token">
          <span className="hint">{t('license.panelPasteToken')}</span>
          <textarea
            value={token}
            onChange={(e) => setToken(e.target.value)}
            rows={4}
            spellCheck={false}
            autoComplete="off"
            autoCapitalize="off"
            autoCorrect="off"
            placeholder="GEP1.…"
            disabled={busy}
          />
        </label>
        {error && <p className="error" role="alert">{error}</p>}
        <div className="license-actions">
          <button className="btn primary" onClick={activate} disabled={busy || !token.trim()}>
            <KeyRound size={14} /> {busy ? t('license.activatingShort') : t('license.activateShort')}
          </button>
          {license.installed && (
            <button className="btn danger-ghost" onClick={remove} disabled={busy || refreshing}>
              <Trash2 size={14} /> {t('license.removeLicense')}
            </button>
          )}
        </div>
      </div>
    </div>
  )
}
