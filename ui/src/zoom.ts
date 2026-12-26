import { useSyncExternalStore } from 'react'

/**
 * Escala da aplicação inteira (Ctrl/Cmd + `+`/`-`/`0`). Implementada com CSS `zoom` no <html>.
 *
 * Verificado no WKWebView (macOS) e no Chromium (base do WebView2) — os dois seguem o `zoom`
 * padronizado: `getBoundingClientRect()`, `clientX/Y` e `position: fixed` ficam em px FÍSICOS da
 * janela, enquanto `clientWidth/offsetWidth` e o CSS ficam em px do elemento; `vw/vh` são
 * multiplicados pelo zoom; `@media` e `innerWidth` ignoram o zoom. Por isso:
 *  - `--zoom` (variável CSS no <html>) corrige `vw/vh` nas regras;
 *  - coordenadas lidas do DOM e usadas em `left/top/width` passam por `cssRect`/`viewport`/`cssPx`;
 *  - os breakpoints de viewport viram classes `bp-md/bp-sm/bp-xs` no <html> (largura efetiva =
 *    innerWidth / zoom), em vez de `@media`;
 *  - o xterm fica num elemento com `zoom: 1/z` (zoom efetivo 1 → o mouse do xterm continua alinhado)
 *    e escala a própria fonte (ver TerminalView).
 */

export const ZOOM_STEPS = [50, 67, 75, 80, 90, 100, 110, 125, 150, 175, 200] as const
const KEY = 'geppetto.zoom'
const IS_MAC = /Mac/i.test(navigator.platform || navigator.userAgent)

function snap(percent: number): number {
  if (!Number.isFinite(percent)) return 100
  return ZOOM_STEPS.reduce((best, s) => (Math.abs(s - percent) < Math.abs(best - percent) ? s : best), 100)
}

function load(): number {
  try {
    const raw = localStorage.getItem(KEY)
    return raw === null ? 100 : snap(Number(raw))
  } catch {
    return 100
  }
}

let percent = load()
const listeners = new Set<() => void>()
const toastListeners = new Set<() => void>()
let toast: { percent: number; seq: number } | null = null

const subscribe = (fn: () => void) => {
  listeners.add(fn)
  return () => void listeners.delete(fn)
}

/** Fator atual (1 = 100%). */
export const getZoom = () => percent / 100

/** Viewport em px CSS (já descontando o zoom): use no lugar de `window.innerWidth/innerHeight`. */
export const viewport = () => ({ width: window.innerWidth / getZoom(), height: window.innerHeight / getZoom() })

/** Retângulo do DOM (px físicos) convertido para px CSS do documento zoomado. */
export function cssRect(r: DOMRect) {
  const z = getZoom()
  return { left: r.left / z, top: r.top / z, right: r.right / z, bottom: r.bottom / z, width: r.width / z, height: r.height / z }
}

/** Ponto físico (clientX/Y) → px CSS para `left/top` de elementos `position: fixed`. */
export const cssPx = (n: number) => n / getZoom()

/** Breakpoints de viewport (px CSS efetivos). Espelham a tabela no topo de `styles.css`. */
function applyBreakpoints() {
  const w = viewport().width
  const cl = document.documentElement.classList
  cl.toggle('bp-md', w <= 1099)
  cl.toggle('bp-sm', w <= 799)
  cl.toggle('bp-xs', w <= 639)
}

function apply() {
  const root = document.documentElement
  const z = getZoom()
  root.style.setProperty('zoom', String(z))
  root.style.setProperty('--zoom', String(z))
  applyBreakpoints()
  listeners.forEach((fn) => fn())
}

export function setZoomPercent(next: number, announce = true) {
  const value = snap(next)
  if (value === percent && !announce) return
  percent = value
  try {
    localStorage.setItem(KEY, String(value))
  } catch {
    /* armazenamento indisponível: só não lembra */
  }
  apply()
  if (announce) {
    toast = { percent: value, seq: (toast?.seq ?? 0) + 1 }
    toastListeners.forEach((fn) => fn())
  }
}

function step(dir: 1 | -1) {
  const i = ZOOM_STEPS.indexOf(percent as (typeof ZOOM_STEPS)[number])
  const next = ZOOM_STEPS[Math.min(ZOOM_STEPS.length - 1, Math.max(0, i + dir))]
  setZoomPercent(next)
}

/** Qual ação de zoom o atalho representa (Cmd no macOS, Ctrl no resto), ou null. */
export function zoomAction(ev: KeyboardEvent): 'in' | 'out' | 'reset' | null {
  if (ev.altKey) return null
  if (IS_MAC ? !ev.metaKey || ev.ctrlKey : !ev.ctrlKey || ev.metaKey) return null
  if (ev.key === '=' || ev.key === '+' || ev.code === 'Equal' || ev.code === 'NumpadAdd') return 'in'
  if (ev.key === '-' || ev.key === '_' || ev.code === 'Minus' || ev.code === 'NumpadSubtract') return 'out'
  if (ev.key === '0' || ev.code === 'Digit0' || ev.code === 'Numpad0') return 'reset'
  return null
}

/** Trata o atalho; devolve true se era de zoom (o chamador não deve repassar a tecla ao PTY). */
export function handleZoomKey(ev: KeyboardEvent): boolean {
  const action = zoomAction(ev)
  if (!action) return false
  ev.preventDefault() // evita o zoom nativo do WebView2 (zoom duplo)
  if (ev.type === 'keydown') {
    if (action === 'reset') setZoomPercent(100)
    else step(action === 'in' ? 1 : -1)
  }
  return true
}

/** Aplica o nível salvo e liga os atalhos. Chamar uma vez, antes de renderizar. */
export function installZoom() {
  apply()
  const onKey = (ev: KeyboardEvent) => {
    if (handleZoomKey(ev)) ev.stopPropagation() // captura: nem o xterm nem outros handlers veem a tecla
  }
  window.addEventListener('keydown', onKey, true)
  window.addEventListener('keyup', onKey, true)
  // Ctrl+roda é zoom nativo no WebView2/Chromium: bloqueia para não somar com o nosso.
  window.addEventListener('wheel', (ev) => ev.ctrlKey && ev.preventDefault(), { passive: false, capture: true })
  window.addEventListener('resize', applyBreakpoints)
}

/** Fator de zoom reativo. */
export const useZoom = () => useSyncExternalStore(subscribe, getZoom)

/** True quando a largura efetiva do viewport (px CSS) é ≤ `max`. */
export function useViewportMax(max: number): boolean {
  return useSyncExternalStore(
    (notify) => {
      listeners.add(notify)
      window.addEventListener('resize', notify)
      return () => {
        listeners.delete(notify)
        window.removeEventListener('resize', notify)
      }
    },
    () => viewport().width <= max,
  )
}

export const subscribeZoomToast = (fn: () => void) => {
  toastListeners.add(fn)
  return () => void toastListeners.delete(fn)
}
export const getZoomToast = () => toast
