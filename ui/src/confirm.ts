import { useSyncExternalStore } from 'react'

/** Pedido de confirmação mostrado pelo `ConfirmHost` (diálogo próprio; `window.confirm` não é confiável no pywebview). */
export interface ConfirmRequest {
  title: string
  message: string
  confirmLabel?: string
  cancelLabel?: string
  danger?: boolean
}

interface Pending extends ConfirmRequest {
  resolve: (ok: boolean) => void
}

let pending: Pending | null = null
const listeners = new Set<() => void>()
const emit = () => listeners.forEach((l) => l())

/** Pergunta ao usuário e resolve `true` (confirmou) ou `false` (cancelou, Esc ou clicou fora). */
export function confirmDialog(req: ConfirmRequest): Promise<boolean> {
  pending?.resolve(false) // um pedido novo cancela o anterior
  return new Promise<boolean>((resolve) => {
    pending = { ...req, resolve }
    emit()
  })
}

export function answerConfirm(ok: boolean) {
  const p = pending
  pending = null
  emit()
  p?.resolve(ok)
}

export function usePendingConfirm(): ConfirmRequest | null {
  return useSyncExternalStore(
    (cb) => {
      listeners.add(cb)
      return () => listeners.delete(cb)
    },
    () => pending,
  )
}
