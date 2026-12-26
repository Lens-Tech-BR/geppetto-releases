import { useState } from 'react'
import { Check, Copy, Download, ExternalLink, RefreshCw, RotateCw, ShieldAlert, ShieldCheck, X } from 'lucide-react'
import { copyText, openExternal, when } from '../format'
import { cancelUpdate, downloadUpdate, installUpdate, notify, useApp } from '../store'
import { confirmDialog } from '../confirm'
import { useT } from '../i18n'
import { isBetaVersion, resolveUpdateView, type UpdateProgressView } from '../updateFlow'
import type { UpdateInfo } from '../types'

/** Só links http(s) viram âncoras: a URL vem de uma API remota. */
const safeHref = (url: string | undefined) => (url && /^https?:\/\//i.test(url) ? url : undefined)

function UpdateProgressBar({ progress, label }: { progress: UpdateProgressView; label: string }) {
  return (
    <div
      className="update-progress-track"
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={progress.indeterminate ? undefined : progress.percent ?? 0}
    >
      <div
        className={`update-progress-fill ${progress.indeterminate ? 'indeterminate' : ''}`}
        style={progress.indeterminate ? undefined : { width: `${progress.percent ?? 0}%` }}
      />
    </div>
  )
}

async function confirmAndInstall(
  t: ReturnType<typeof useT>,
  version: string,
  runningAgents: number,
) {
  const message =
    runningAgents === 1
      ? t('update.confirmInstallAgents.one', { version })
      : runningAgents > 1
        ? t('update.confirmInstallAgents.other', { count: runningAgents, version })
        : t('update.confirmInstallMsg')
  const ok = await confirmDialog({
    title: t('update.confirmInstallTitle', { version }),
    message,
    confirmLabel: t('update.restartAndUpdate'),
    cancelLabel: t('common.cancel'),
    danger: runningAgents > 0,
  })
  if (ok) await installUpdate()
}

export function MandatoryUpdateGate({ info }: { info: UpdateInfo }) {
  const t = useT()
  const install = useApp((s) => s.updateInstall)
  const [copied, setCopied] = useState(false)
  const notes = safeHref(info.notes_url) ?? safeHref(info.url)
  const download = safeHref(info.download_url)
  const released = typeof info.released_at === 'number' ? when(info.released_at) : info.released_at
  const unverifiedTip = t('update.unverifiedTip')
  const view = resolveUpdateView(info, install)

  const copy = async () => {
    if (!info.sha256) return
    if (await copyText(info.sha256)) {
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1500)
    } else notify(t('update.shaCopyError'), 'error')
  }

  return (
    <div className="mandatory-update-gate" role="alert">
      <div className="mandatory-update-card">
        <div className="mandatory-update-badge">
          <ShieldAlert size={36} />
        </div>
        <h2>{t('update.unsupportedTitle')}</h2>
        <p className="mandatory-update-desc">{t('update.unsupportedDesc')}</p>

        <div className="mandatory-update-versions">
          {info.min_supported && (
            <div className="version-pill">
              <span className="version-label">{t('update.minRequired')}</span>
              <span className="version-val">v{info.min_supported}</span>
            </div>
          )}
          <div className="version-pill highlight">
            <span className="version-label">{t('update.newVersion')}</span>
            <span className="version-val">v{info.version}</span>
          </div>
        </div>
        {isBetaVersion(info.version) && <p className="mandatory-update-reason">{t('update.betaNotice')}</p>}

        {released && <p className="mandatory-update-date">{t('update.publishedAt', { date: released })}</p>}

        {view.progress && (
          <div className="mandatory-update-progress">
            {view.statusKey && <span className="update-progress-status">{t(view.statusKey)}</span>}
            <UpdateProgressBar progress={view.progress} label={t('update.progressAria')} />
            {view.progress.label && <span className="update-progress-bytes">{view.progress.label}</span>}
          </div>
        )}

        {!view.progress && view.statusKey && (
          <p className="mandatory-update-status">{t(view.statusKey)}</p>
        )}

        {view.errorKey && (
          <p className="mandatory-update-error" role="status">
            {t(view.errorKey)}
          </p>
        )}

        {view.reasonKey && (
          <p className="mandatory-update-reason">{t(view.reasonKey)}</p>
        )}

        <div className="mandatory-update-actions">
          {view.primaryAction === 'download' && (
            <button
              type="button"
              className="btn primary big"
              onClick={() => void downloadUpdate()}
              aria-label={t('update.downloadAndInstall')}
            >
              <Download size={16} /> {t('update.downloadAndInstall')}
            </button>
          )}
          {view.primaryAction === 'retry' && (
            <button
              type="button"
              className="btn primary big"
              onClick={() => void downloadUpdate()}
              aria-label={t('update.retry')}
            >
              <RefreshCw size={16} /> {t('update.retry')}
            </button>
          )}
          {view.primaryAction === 'install' && (
            <button
              type="button"
              className="btn primary big"
              onClick={() => void confirmAndInstall(t, info.version, view.runningAgents)}
              aria-label={t('update.restartAndUpdate')}
            >
              <RotateCw size={16} /> {t('update.restartAndUpdate')}
            </button>
          )}
          {view.showCancel && (
            <button
              type="button"
              className="btn big"
              onClick={() => void cancelUpdate()}
              aria-label={t('common.cancel')}
            >
              <X size={16} /> {t('common.cancel')}
            </button>
          )}
          {view.showManualLink && download && (
            <a
              href={download}
              onClick={(e) => {
                e.preventDefault()
                openExternal(download)
              }}
              target="_blank"
              rel="noreferrer noopener"
              className={view.primaryAction ? 'btn big' : 'btn primary big'}
            >
              <Download size={16} /> {view.primaryAction ? t('update.manualDownload') : t('update.downloadUpdate')}
            </a>
          )}
          {notes && (
            <a
              href={notes}
              onClick={(e) => {
                e.preventDefault()
                openExternal(notes)
              }}
              target="_blank"
              rel="noreferrer noopener"
              className="btn big"
            >
              <ExternalLink size={16} /> {t('update.viewNotes')}
            </a>
          )}
        </div>

        {info.sha256 && (
          <div className="mandatory-update-sha">
            <span className="sha-label">{t('update.installerSha')}</span>
            <button
              type="button"
              className="btn"
              onClick={copy}
              title={t('update.shaCopyTitle', { sha: info.sha256 })}
            >
              <code className="sha-hash">{info.sha256}</code>
              {copied ? <Check size={14} /> : <Copy size={14} />}
              <span>{copied ? t('common.copied') : t('update.copySha')}</span>
            </button>
          </div>
        )}

        {info.verified ? (
          <div className="mandatory-update-seal ok" title={t('update.verifiedTitle')}>
            <ShieldCheck size={14} /> {t('update.verifiedGate')}
          </div>
        ) : (
          <div className="mandatory-update-seal warn" title={unverifiedTip}>
            <ShieldAlert size={14} /> {unverifiedTip}
          </div>
        )}
      </div>
    </div>
  )
}

export function UpdateBanner({ info }: { info: UpdateInfo }) {
  const t = useT()
  const install = useApp((s) => s.updateInstall)
  const [copied, setCopied] = useState(false)
  const notes = safeHref(info.notes_url) ?? safeHref(info.url)
  const download = safeHref(info.download_url)
  const unsupported = info.current_supported === false
  const released = typeof info.released_at === 'number' ? when(info.released_at) : info.released_at
  const unverifiedTip = t('update.unverifiedTip')
  const view = resolveUpdateView(info, install)

  const copy = async () => {
    if (!info.sha256) return
    if (await copyText(info.sha256)) {
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1500)
    } else notify(t('update.shaCopyError'), 'error')
  }

  return (
    <div className={`update-banner ${unsupported ? 'unsupported' : ''}`} role={unsupported ? 'alert' : 'status'}>
      <span className="update-text" title={released ? t('update.publishedAt', { date: released }) : undefined}>
        {unsupported
          ? t('update.bannerUnsupported', { version: info.version })
          : t('update.bannerAvailable', { version: info.version })}
        {isBetaVersion(info.version) ? t('update.betaTag') : ''}
        {unsupported && info.min_supported ? t('update.bannerMinSupported', { version: info.min_supported }) : ''}
      </span>
      {info.verified ? (
        <span className="update-seal ok" title={t('update.verifiedTitle')}>
          <ShieldCheck size={12} /> {t('update.verified')}
        </span>
      ) : (
        <span className="update-seal" title={unverifiedTip}>
          <ShieldAlert size={12} /> {t('update.unverified')}
        </span>
      )}

      {view.progress && (
        <span className="update-progress">
          {view.statusKey && <span className="update-progress-status">{t(view.statusKey)}</span>}
          <UpdateProgressBar progress={view.progress} label={t('update.progressAria')} />
          {view.progress.label && <span className="update-progress-bytes">{view.progress.label}</span>}
        </span>
      )}

      {!view.progress && view.statusKey && (
        <span className="update-progress-status">{t(view.statusKey)}</span>
      )}

      {view.errorKey && (
        <span className="update-error">{t(view.errorKey)}</span>
      )}

      {view.reasonKey && (
        <span className="update-reason">{t(view.reasonKey)}</span>
      )}

      <span className="update-links">
        {view.primaryAction === 'download' && (
          <button
            type="button"
            className="update-btn primary"
            onClick={() => void downloadUpdate()}
            aria-label={t('update.downloadAndInstall')}
          >
            <Download size={12} /> {t('update.downloadAndInstall')}
          </button>
        )}
        {view.primaryAction === 'retry' && (
          <button
            type="button"
            className="update-btn primary"
            onClick={() => void downloadUpdate()}
            aria-label={t('update.retry')}
          >
            <RefreshCw size={12} /> {t('update.retry')}
          </button>
        )}
        {view.primaryAction === 'install' && (
          <button
            type="button"
            className="update-btn primary"
            onClick={() => void confirmAndInstall(t, info.version, view.runningAgents)}
            aria-label={t('update.restartAndUpdate')}
          >
            <RotateCw size={12} /> {t('update.restartAndUpdate')}
          </button>
        )}
        {view.showCancel && (
          <button
            type="button"
            className="update-btn"
            onClick={() => void cancelUpdate()}
            aria-label={t('common.cancel')}
          >
            <X size={12} /> {t('common.cancel')}
          </button>
        )}
        {notes && (
          <a
            href={notes}
            onClick={(e) => {
              e.preventDefault()
              openExternal(notes)
            }}
            target="_blank"
            rel="noreferrer noopener"
          >
            {t('update.viewRelease')}
          </a>
        )}
        {view.showManualLink && download && (
          <a
            href={download}
            onClick={(e) => {
              e.preventDefault()
              openExternal(download)
            }}
            target="_blank"
            rel="noreferrer noopener"
          >
            {view.primaryAction ? t('update.manualDownload') : t('update.download')}
          </a>
        )}
      </span>

      {info.sha256 && (
        <button className="update-sha" onClick={copy} title={t('update.shaCopyTitle', { sha: info.sha256 })}>
          <span>SHA-256 {info.sha256.length > 20 ? `${info.sha256.slice(0, 10)}…${info.sha256.slice(-8)}` : info.sha256}</span>
          {copied ? <Check size={12} /> : <Copy size={12} />}
        </button>
      )}
    </div>
  )
}
