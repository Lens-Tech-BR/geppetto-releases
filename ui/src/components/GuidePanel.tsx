import { useState } from 'react'
import { Check, ChevronDown, ChevronRight, Copy, ExternalLink, Sparkles } from 'lucide-react'
import { Modal } from './dialogs'
import { GUIDE } from '../guide/content'
import { copyText, openExternal } from '../format'
import { isOpenMode, notify, useApp } from '../store'
import { reportProblem } from '../bugreport'
import { getLang, useLang, useT } from '../i18n'

/** Botão que copia e mostra "Copiado!" por um instante. */
function CopyButton({ text, label, compact }: { text: string; label: string; compact?: boolean }) {
  const t = useT()
  const [done, setDone] = useState(false)
  const click = async () => {
    if (!(await copyText(text))) return notify(t('guide.copyFailed'), 'error')
    setDone(true)
    window.setTimeout(() => setDone(false), 1800)
  }
  return (
    <button className={`btn ${compact ? 'small' : ''}`} onClick={click} title={label} aria-label={label}>
      {done ? <Check size={13} /> : <Copy size={13} />} {done ? t('guide.copied') : compact ? null : label}
    </button>
  )
}

export function GuidePanel({ onClose, onReplayTour }: { onClose: () => void; onReplayTour: () => void }) {
  const t = useT()
  useLang()
  const canReport = !useApp(isOpenMode)
  const content = GUIDE[getLang()]
  const [tab, setTab] = useState<'prompts' | 'skills'>('prompts')
  const [shown, setShown] = useState<Set<string>>(new Set())
  const toggle = (id: string) =>
    setShown((prev) => {
      const next = new Set(prev)
      if (!next.delete(id)) next.add(id)
      return next
    })

  return (
    <Modal title={t('guide.title')} onClose={onClose} wide>
      <div className="guide">
        <div className="guide-bar">
          <div className="guide-tabs" role="tablist">
            {(['prompts', 'skills'] as const).map((id) => (
              <button
                key={id}
                role="tab"
                aria-selected={tab === id}
                className={`guide-tab ${tab === id ? 'active' : ''}`}
                onClick={() => setTab(id)}
              >
                {t(id === 'prompts' ? 'guide.tab.prompts' : 'guide.tab.skills')}
              </button>
            ))}
          </div>
          <span className="grow" />
          <button className="btn" onClick={onReplayTour}>
            {t('tour.replay')}
          </button>
        </div>
        {tab === 'prompts' ? (
          <div className="guide-list">
            <p className="hint guide-tip">{t('guide.orderTip')}</p>
            {content.prompts.map((p) => {
              const open = shown.has(p.id)
              return (
                <article key={p.id} className="guide-card">
                  <h3>{p.title}</h3>
                  <p className="hint">{p.description}</p>
                  <div className="guide-card-actions">
                    <button className="btn" aria-expanded={open} onClick={() => toggle(p.id)}>
                      {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />} {open ? t('guide.hidePrompt') : t('guide.showPrompt')}
                    </button>
                    <CopyButton text={p.prompt} label={t('guide.copyPrompt')} />
                  </div>
                  {open && <pre className="guide-pre">{p.prompt}</pre>}
                </article>
              )
            })}
          </div>
        ) : (
          <div className="guide-list">
            {content.skills.map((s) => (
              <article key={s.id} className={`guide-card ${s.id === 'graphify' ? 'highlight' : ''}`}>
                <h3>
                  {s.name}
                  <span className={`guide-badge scope-${s.scope}`}>{t(s.scope === 'global' ? 'guide.scope.global' : 'guide.scope.project')}</span>
                  {s.id === 'graphify' && (
                    <span className="guide-badge hot">
                      <Sparkles size={11} /> {t('guide.highlight')}
                    </span>
                  )}
                </h3>
                <p>{s.summary}</p>
                <b className="guide-sub">{t('guide.benefits')}</b>
                <ul className="guide-benefits">
                  {s.benefits.map((b) => (
                    <li key={b}>{b}</li>
                  ))}
                </ul>
                <b className="guide-sub">{t('guide.install')}</b>
                {s.install.map((i) => (
                  <div key={i.label + i.command} className="guide-install">
                    <span className="guide-install-label">{i.label}</span>
                    <code>{i.command}</code>
                    <CopyButton text={i.command} label={t('guide.copyCommand')} compact />
                  </div>
                ))}
                {s.note && <p className="hint">{s.note}</p>}
                <div className="guide-repo">
                  <span>{t('guide.repo')}:</span>
                  <button className="link-btn" onClick={() => openExternal(s.repoUrl)} title={t('guide.openRepo')}>
                    {s.repoUrl} <ExternalLink size={12} />
                  </button>
                </div>
              </article>
            ))}
          </div>
        )}
        {canReport && (
          <p className="guide-report">
            <button
              type="button"
              className="link-btn"
              onClick={() => {
                onClose()
                void reportProblem('manual')
              }}
            >
              {t('bugreport.guideLink')}
            </button>
          </p>
        )}
      </div>
    </Modal>
  )
}
