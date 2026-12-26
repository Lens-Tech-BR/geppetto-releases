import { useSyncExternalStore } from 'react'
import { BACKEND, TOKEN, api, getState, isOpenMode, notify } from './store'
import {
  makeError,
  makeThrottle,
  reasonText,
  shouldIgnoreError,
  type ReportError,
  type ReportKind,
  type AttachReject,
  validateAttachment,
} from './bugreportCore'

export type { ReportError, ReportKind } from './bugreportCore'

export interface ReportAttachment {
  id: string
  url: string
  name: string
}

export interface BugReportState {
  /** Diálogo aberto (capturando ou revisando). */
  open: boolean
  capturing: boolean
  id: string | null
  hasScreenshot: boolean
  kind: ReportKind
  error: ReportError | null
  /** Imagens anexadas (miniatura `blob:` local + id devolvido pelo backend). */
  attachments: ReportAttachment[]
  attachError: { code: AttachReject | 'failed'; name: string } | null
  /** `sent`/`queued` = resultado do envio; `failed` = captura/envio falhou de vez. */
  result: 'sent' | 'queued' | 'rejected' | 'failed' | null
}

const CLOSED: BugReportState = {
  open: false,
  capturing: false,
  id: null,
  hasScreenshot: false,
  kind: 'manual',
  error: null,
  attachments: [],
  attachError: null,
  result: null,
}

let state: BugReportState = CLOSED
const listeners = new Set<() => void>()

function set(next: Partial<BugReportState>) {
  state = { ...state, ...next }
  listeners.forEach((l) => l())
}

export function useBugReport(): BugReportState {
  return useSyncExternalStore(
    (cb) => {
      listeners.add(cb)
      return () => listeners.delete(cb)
    },
    () => state,
  )
}

/**
 * Captura a janela AGORA (antes de abrir o diálogo, para registrar o estado do erro) e abre o diálogo.
 * Se o backend não responde, o diálogo abre assim mesmo e o envio informa a falha.
 * Na base aberta não faz nada (o backend recusa o envio e os pontos de entrada ficam escondidos).
 */
export async function reportProblem(kind: ReportKind, error?: ReportError | null): Promise<void> {
  if (isOpenMode(getState())) return
  if (state.capturing) return
  if (state.open && state.id) {
    void api('DELETE', `/api/bugreport/${state.id}`).catch(() => undefined)
  }
  revokeAll(state.attachments)
  set({ ...CLOSED, open: true, capturing: true, kind, error: error ?? null })
  try {
    const draft = await api<{ id: string; has_screenshot: boolean }>('POST', '/api/bugreport/capture', {
      kind,
      error: error ?? null,
    })
    set({ capturing: false, id: draft.id, hasScreenshot: draft.has_screenshot })
  } catch {
    set({ capturing: false, result: 'failed' })
  }
}

export interface SendOptions {
  description: string
  includeLog: boolean
  includeScreenshot: boolean
}

export async function sendReport(opts: SendOptions): Promise<void> {
  if (!state.id) return
  try {
    const res = await api<{ status: 'sent' | 'queued' | 'rejected' }>('POST', `/api/bugreport/${state.id}/send`, {
      description: opts.description,
      include_log: opts.includeLog,
      include_screenshot: opts.includeScreenshot,
    })
    revokeAll(state.attachments)
    set({ result: res.status, id: null, attachments: [] })
  } catch {
    set({ result: 'failed' })
  }
}

/** Cancelar apaga o rascunho (captura inclusive) e fecha o diálogo. */
export function closeReport(): void {
  const id = state.id
  if (id && !state.result) void api('DELETE', `/api/bugreport/${id}`).catch(() => undefined)
  revokeAll(state.attachments)
  set(CLOSED)
}

function revokeAll(items: ReportAttachment[]): void {
  items.forEach((a) => URL.revokeObjectURL(a.url))
}

/** Anexa imagens (botão, arrastar ou colar): valida no cliente e envia o binário cru ao backend local. */
export async function addAttachments(files: File[]): Promise<void> {
  const id = state.id
  if (!id) return
  set({ attachError: null })
  for (const file of files) {
    const reject = validateAttachment(file, state.attachments.length)
    if (reject) {
      set({ attachError: { code: reject, name: file.name || '' } })
      continue
    }
    try {
      const res = await fetch(`${BACKEND}/api/bugreport/${id}/attachments`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${TOKEN}`, 'Content-Type': file.type },
        body: file,
      })
      if (!res.ok || state.id !== id) throw new Error(String(res.status))
      const body = (await res.json()) as { attachment_id: string }
      set({
        attachments: [
          ...state.attachments,
          { id: body.attachment_id, url: URL.createObjectURL(file), name: file.name || 'image' },
        ],
      })
    } catch {
      set({ attachError: { code: 'failed', name: file.name || '' } })
    }
  }
}

export function removeAttachment(attachmentId: string): void {
  const id = state.id
  const found = state.attachments.find((a) => a.id === attachmentId)
  if (!id || !found) return
  URL.revokeObjectURL(found.url)
  set({ attachments: state.attachments.filter((a) => a.id !== attachmentId), attachError: null })
  void api('DELETE', `/api/bugreport/${id}/attachments/${attachmentId}`).catch(() => undefined)
}

/** Miniatura: rota same-origin autenticada pelo token da UI → blob: (sem afrouxar a CSP nem usar data:). */
export async function fetchScreenshotUrl(id: string): Promise<string | null> {
  try {
    const res = await fetch(`${BACKEND}/api/bugreport/${id}/screenshot`, {
      headers: { Authorization: `Bearer ${TOKEN}` },
    })
    if (!res.ok) return null
    return URL.createObjectURL(await res.blob())
  } catch {
    return null
  }
}

let installed = false
const allow = makeThrottle()

/** Erros de UI não tratados viram um aviso de erro (com a ação "Enviar para os devs"). */
export function installErrorReporting(): void {
  if (installed || typeof window === 'undefined') return
  installed = true
  const surface = (message: string) => {
    if (shouldIgnoreError(message) || !allow(message)) return
    notify(message.slice(0, 200), 'error', makeError('ui', message))
  }
  window.addEventListener('error', (e) => surface(e.error ? reasonText(e.error) : e.message))
  window.addEventListener('unhandledrejection', (e) => surface(reasonText(e.reason)))
}
