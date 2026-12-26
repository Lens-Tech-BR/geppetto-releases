// Lógica pura do relatório para os devs (sem React nem DOM): testável em Node.

export type ReportKind = 'error' | 'manual'
export type ReportSource = 'notice' | 'agent' | 'ui' | 'backend' | 'manual'
export interface ReportError {
  message: string
  source: ReportSource
  code?: string
}

export const MESSAGE_MAX = 2000
export const DESCRIPTION_MAX = 4000

/** Ruídos do navegador que não são defeitos do app (não merecem aviso nem relatório). */
const IGNORED = [/ResizeObserver loop/i, /^Script error\.?$/i, /AbortError/i, /The operation was aborted/i]

export function shouldIgnoreError(message: string): boolean {
  const text = (message ?? '').trim()
  return !text || IGNORED.some((rx) => rx.test(text))
}

export function makeError(source: ReportSource, message: unknown, code?: string): ReportError {
  const text = typeof message === 'string' ? message : message instanceof Error ? message.message : String(message ?? '')
  const out: ReportError = { message: text.slice(0, MESSAGE_MAX), source }
  if (code) out.code = code.slice(0, 64)
  return out
}

/** Texto de um `unhandledrejection`/`onerror` (Error, string ou objeto qualquer). */
export function reasonText(reason: unknown): string {
  if (reason instanceof Error) return `${reason.name}: ${reason.message}`
  if (typeof reason === 'string') return reason
  try {
    return JSON.stringify(reason) ?? String(reason)
  } catch {
    return String(reason)
  }
}

/** Evita enxurrada de avisos: no máximo um por mensagem a cada `windowMs`. */
export function makeThrottle(windowMs = 10_000, now: () => number = Date.now) {
  const seen = new Map<string, number>()
  return (key: string): boolean => {
    const t = now()
    const last = seen.get(key)
    if (last !== undefined && t - last < windowMs) return false
    seen.set(key, t)
    if (seen.size > 50) seen.delete(seen.keys().next().value as string)
    return true
  }
}

export const DESCRIPTION_MIN = 10
export const ATTACH_MAX_COUNT = 3
export const ATTACH_MAX_BYTES = 5 * 1024 * 1024
export const ATTACH_TYPES = ['image/png', 'image/jpeg'] as const
export type AttachReject = 'type' | 'size' | 'empty' | 'limit'

/** Valida um anexo (tipo PNG/JPEG, 1 B..5 MB, no máximo 3 já anexados). `null` = pode anexar. */
export function validateAttachment(file: { type: string; size: number }, currentCount: number): AttachReject | null {
  if (!(ATTACH_TYPES as readonly string[]).includes((file.type ?? '').toLowerCase())) return 'type'
  if (!file.size) return 'empty'
  if (file.size > ATTACH_MAX_BYTES) return 'size'
  if (currentCount >= ATTACH_MAX_COUNT) return 'limit'
  return null
}

/** "O que aconteceu?" é obrigatório (≥ 10 caracteres) no relato manual e opcional quando há erro. */
export function descriptionValid(kind: ReportKind, text: string): boolean {
  return kind !== 'manual' || (text ?? '').trim().length >= DESCRIPTION_MIN
}
