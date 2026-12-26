import { useEffect, useRef, useState, type ClipboardEvent, type DragEvent } from 'react'
import { Paperclip, X } from 'lucide-react'
import { addAttachments, closeReport, fetchScreenshotUrl, removeAttachment, sendReport, useBugReport } from '../bugreport'
import { useT } from '../i18n'
import { ATTACH_MAX_COUNT, DESCRIPTION_MAX, DESCRIPTION_MIN, descriptionValid } from '../bugreportCore'
import { Modal } from './dialogs'

/** Diálogo "Enviar para os devs": miniatura da captura, descrição, log técnico e aviso de privacidade. */
export function BugReportDialog() {
  const t = useT()
  const report = useBugReport()
  const [description, setDescription] = useState('')
  const [includeLog, setIncludeLog] = useState(true)
  const [includeShot, setIncludeShot] = useState(true)
  const [thumbState, setThumbState] = useState<{ id: string; url: string } | null>(null)
  const [prevOpen, setPrevOpen] = useState(report.open)
  const thumb = report.id && report.hasScreenshot && thumbState?.id === report.id ? thumbState.url : null
  const [sending, setSending] = useState(false)
  const [dragging, setDragging] = useState(false)
  const fileRef = useRef<HTMLInputElement>(null)

  if (prevOpen !== report.open) {  // ajuste durante o render (sem efeito): fechar zera o formulário
    setPrevOpen(report.open)
    if (!report.open) {
      setDescription('')
      setIncludeLog(true)
      setIncludeShot(true)
      setSending(false)
    }
  }

  useEffect(() => {
    if (!report.id || !report.hasScreenshot) return
    const id = report.id
    let url: string | null = null
    let alive = true
    void fetchScreenshotUrl(report.id).then((u) => {
      if (!alive) {
        if (u) URL.revokeObjectURL(u)
        return
      }
      url = u
      if (u) setThumbState({ id, url: u })
    })
    return () => {
      alive = false
      if (url) URL.revokeObjectURL(url)
    }
  }, [report.id, report.hasScreenshot])

  if (!report.open) return null

  const done = report.result !== null
  const valid = descriptionValid(report.kind, description)
  const manual = report.kind === 'manual'
  const canAttach = !!report.id && !report.capturing && report.attachments.length < ATTACH_MAX_COUNT
  const take = (files: FileList | File[] | null | undefined) => {
    const list = files ? Array.from(files) : []
    if (list.length) void addAttachments(list)
  }
  const onPaste = (e: ClipboardEvent) => {
    const files = Array.from(e.clipboardData?.files ?? []).filter((f) => f.type.startsWith('image/'))
    if (!files.length) return
    e.preventDefault()
    take(files)
  }
  const onDrop = (e: DragEvent) => {
    e.preventDefault()
    setDragging(false)
    take(e.dataTransfer?.files)
  }
  const errText = report.attachError
    ? t(`bugreport.err.${report.attachError.code}`, { name: report.attachError.name ? ` (${report.attachError.name})` : '' })
    : null
  const submit = async () => {
    setSending(true)
    await sendReport({ description, includeLog, includeScreenshot: includeShot && !!thumb })
    setSending(false)
  }

  return (
    <Modal title={t('bugreport.title')} onClose={closeReport}>
      <div
        className={`form bugreport${dragging ? ' dragging' : ''}`}
        onPaste={onPaste}
        onDragOver={(e) => {
          e.preventDefault()
          setDragging(true)
        }}
        onDragLeave={(e) => {
          if (e.currentTarget === e.target) setDragging(false)
        }}
        onDrop={onDrop}
      >
        {report.result === 'sent' && <p className="bugreport-result ok">{t('bugreport.sent')}</p>}
        {report.result === 'rejected' && <p className="bugreport-result warn">{t('bugreport.rejected')}</p>}
        {report.result === 'queued' && <p className="bugreport-result warn">{t('bugreport.queued')}</p>}
        {report.result === 'failed' && <p className="bugreport-result err">{t('bugreport.failed')}</p>}
        {!done && (
          <>
            {report.error && <p className="bugreport-error">{report.error.message}</p>}
            {report.capturing ? (
              <p className="muted">{t('bugreport.capturing')}</p>
            ) : thumb && includeShot ? (
              <div className="bugreport-shot">
                <b>{t('bugreport.shotTitle')}</b>
                <img src={thumb} alt={t('bugreport.screenshotAlt')} />
                <button type="button" className="btn" onClick={() => setIncludeShot(false)}>
                  {t('bugreport.removeShot')}
                </button>
              </div>
            ) : (
              <p className="muted">{report.hasScreenshot ? t('bugreport.shotRemoved') : t('bugreport.noShot')}</p>
            )}
            <label className="field">
              <span>{manual ? t('bugreport.whatHappenedRequired') : t('bugreport.whatHappened')}</span>
              <textarea
                rows={7}
                maxLength={DESCRIPTION_MAX}
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder={t('bugreport.placeholder')}
              />
              <span className={`bugreport-count${manual && !valid ? ' short' : ''}`}>
                {description.length}/{DESCRIPTION_MAX}
                {manual && !valid ? ` · min ${DESCRIPTION_MIN}` : ''}
              </span>
            </label>
            <div className="bugreport-attach">
              <input
                ref={fileRef}
                type="file"
                accept="image/png,image/jpeg"
                multiple
                hidden
                onChange={(e) => {
                  take(e.target.files)
                  e.target.value = ''
                }}
              />
              <button type="button" className="btn" disabled={!canAttach} onClick={() => fileRef.current?.click()}>
                <Paperclip size={14} /> {t('bugreport.attach')}
              </button>
              <span className="muted bugreport-count">
                {report.attachments.length}/{ATTACH_MAX_COUNT}
              </span>
              <span className="muted bugreport-hint">{t('bugreport.attachHint')}</span>
            </div>
            {errText && <p className="bugreport-error" role="alert">{errText}</p>}
            {report.attachments.length > 0 && (
              <div className="bugreport-thumbs">
                {report.attachments.map((a) => (
                  <div key={a.id} className="bugreport-thumb">
                    <img src={a.url} alt={t('bugreport.attachAlt')} />
                    <button
                      type="button"
                      className="bugreport-thumb-x"
                      title={t('bugreport.attachRemove')}
                      aria-label={t('bugreport.attachRemove')}
                      onClick={() => removeAttachment(a.id)}
                    >
                      <X size={12} />
                    </button>
                  </div>
                ))}
              </div>
            )}
            <label className="check">
              <input type="checkbox" checked={includeLog} onChange={(e) => setIncludeLog(e.target.checked)} />{' '}
              {t('bugreport.includeLog')}
            </label>
            {thumb && includeShot && <p className="muted bugreport-warn">{t('bugreport.privacy')}</p>}
          </>
        )}
      </div>
      <footer className="modal-foot">
        {done ? (
          <button className="btn primary" onClick={closeReport}>
            {t('common.close')}
          </button>
        ) : (
          <>
            <button className="btn" onClick={closeReport}>
              {t('common.cancel')}
            </button>
            <button className="btn primary" disabled={report.capturing || sending || !report.id || !valid} onClick={submit}>
              {sending ? t('bugreport.sending') : t('bugreport.send')}
            </button>
          </>
        )}
      </footer>
    </Modal>
  )
}
