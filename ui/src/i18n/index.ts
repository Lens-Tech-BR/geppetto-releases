import { useCallback, useSyncExternalStore } from 'react'
import { ptBR } from './pt-BR'
import { en } from './en'

export type Lang = 'pt-BR' | 'en'
export type MessageKey = keyof typeof ptBR

const DICTS: Record<Lang, Record<MessageKey, string>> = {
  'pt-BR': ptBR,
  en,
}

export function detectLang(): Lang {
  if (typeof navigator === 'undefined') return 'en'
  const lang = (navigator.language || '').toLowerCase()
  return lang.startsWith('pt') ? 'pt-BR' : 'en'
}

export function resolveLang(setting: string | undefined | null): Lang {
  const s = (setting ?? '').trim().toLowerCase()
  if (s === 'en' || s.startsWith('en-')) return 'en'
  if (s === 'pt-br' || s.startsWith('pt')) return 'pt-BR'
  return detectLang()
}

let currentLang: Lang = detectLang()
if (typeof document !== 'undefined') {
  document.documentElement.lang = currentLang
}

const listeners = new Set<() => void>()

export function getLang(): Lang {
  return currentLang
}

export function setLang(lang: Lang): void {
  const changed = currentLang !== lang
  currentLang = lang
  if (typeof document !== 'undefined') {
    document.documentElement.lang = lang
  }
  if (changed) {
    listeners.forEach((l) => l())
  }
}

export function translate(key: MessageKey, vars?: Record<string, string | number>): string {
  const dict = DICTS[currentLang] ?? ptBR
  let text = dict[key] ?? ptBR[key] ?? key
  if (vars) {
    for (const [k, v] of Object.entries(vars)) {
      text = text.replaceAll(`{${k}}`, String(v))
    }
  }
  return text
}

export function useLang(): Lang {
  return useSyncExternalStore(
    (cb) => {
      listeners.add(cb)
      return () => listeners.delete(cb)
    },
    () => currentLang,
  )
}

export function useT(): (key: MessageKey, vars?: Record<string, string | number>) => string {
  const lang = useLang()
  return useCallback(
    (key: MessageKey, vars?: Record<string, string | number>) => {
      void lang
      return translate(key, vars)
    },
    [lang],
  )
}
