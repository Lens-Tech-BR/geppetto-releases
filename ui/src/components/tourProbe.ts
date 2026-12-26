/** Sonda de estado do tutorial: diálogos publicam o que o rascunho tem (ainda não salvo); o Tour só lê. */
import { useSyncExternalStore } from 'react'
import type { TourSnapshot } from './tourSteps'

export type Probe = Pick<
  TourSnapshot,
  'providersCount' | 'hasOrchestrator' | 'executorsCount' | 'detecting' | 'scanned' | 'scanFoundNone' | 'settingsDirty' | 'newSessionOpen' | 'newSessionHasFolder'
>

let settings: Partial<Probe> | null = null
let newSession: Partial<Probe> | null = null
let scan = { scanned: false, scanFoundNone: false }
const subs = new Set<() => void>()
let cache: Partial<Probe> = {}

function emit() {
  cache = { ...settings, ...newSession, ...scan }
  subs.forEach((f) => f())
}

/** Rascunho das Configurações (null ao fechar). */
export function publishSettingsProbe(p: Partial<Probe> | null) {
  settings = p
  emit()
}
export function publishNewSessionProbe(p: Partial<Probe> | null) {
  newSession = p
  emit()
}
/** Fim de uma detecção de IAs. */
export function publishScanResult(foundNone: boolean) {
  scan = { scanned: true, scanFoundNone: foundNone }
  emit()
}
export function resetScanProbe() {
  scan = { scanned: false, scanFoundNone: false }
  emit()
}
export const useTourProbe = (): Partial<Probe> =>
  useSyncExternalStore(
    (f) => (subs.add(f), () => void subs.delete(f)),
    () => cache,
  )
