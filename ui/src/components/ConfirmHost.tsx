import { useEffect, useRef } from 'react'
import { answerConfirm, usePendingConfirm } from '../confirm'
import { useT } from '../i18n'
import { Modal } from './dialogs'

/** Renderiza o diálogo de confirmação pedido por `confirmDialog()` (montado uma vez no App). */
export function ConfirmHost() {
  const t = useT()
  const req = usePendingConfirm()
  const okRef = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    if (!req) return
    okRef.current?.focus()
    // Esc fecha só a confirmação (e não o diálogo por baixo, que também ouve a tecla).
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      e.stopPropagation()
      answerConfirm(false)
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [req])
  if (!req) return null
  return (
    <Modal title={req.title} onClose={() => answerConfirm(false)}>
      <div className="form confirm-body">
        <p className="confirm-msg">{req.message}</p>
      </div>
      <footer className="modal-foot">
        <button className="btn" onClick={() => answerConfirm(false)}>
          {req.cancelLabel ?? t('common.cancel')}
        </button>
        <button ref={okRef} className={`btn ${req.danger ? 'danger-solid' : 'primary'}`} onClick={() => answerConfirm(true)}>
          {req.confirmLabel ?? t('common.confirm')}
        </button>
      </footer>
    </Modal>
  )
}
