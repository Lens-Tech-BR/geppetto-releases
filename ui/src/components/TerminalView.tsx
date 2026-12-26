import { useEffect, useRef } from 'react'
import { Terminal } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import { WebLinksAddon } from '@xterm/addon-web-links'
import { Unicode11Addon } from '@xterm/addon-unicode11'
import '@xterm/xterm/css/xterm.css'
import type { CliLook } from '../cli'
import { TERM_MIN } from '../breakpoints'
import { openExternal } from '../format'
import { getZoom, handleZoomKey, useZoom } from '../zoom'
import { onTerminalOutput, terminalAttach, terminalInput, terminalResize } from '../store'

/** Base neutra quase preta: as TUIs assumem fundo neutro. Por CLI só mudam cursor e seleção. */
const BASE_THEME = {
  background: '#0c0c0c',
  foreground: '#cccccc',
  black: '#1e1e1e',
  red: '#f4686b',
  green: '#5fd38d',
  yellow: '#e5c15a',
  blue: '#5b9df0',
  magenta: '#c586d9',
  cyan: '#4cc9d2',
  white: '#cccccc',
  brightBlack: '#6b6b6b',
  brightRed: '#ff8a8c',
  brightGreen: '#80e6a5',
  brightYellow: '#f2d87c',
  brightBlue: '#85b8fa',
  brightMagenta: '#dca6ec',
  brightCyan: '#74dde4',
  brightWhite: '#f5f5f5',
}

const IS_MAC = /Mac/i.test(navigator.platform || navigator.userAgent)
const BASE_FONT = 13

interface Props {
  agentId: string
  look: CliLook
  focusSignal: number
}

/** Um CLI real: xterm.js ligado ao ConPTY do agente pelo WebSocket do app. */
export function TerminalView({ agentId, look, focusSignal }: Props) {
  const host = useRef<HTMLDivElement>(null)
  const inner = useRef<HTMLDivElement>(null)
  const termRef = useRef<Terminal | null>(null)
  const refitRef = useRef<() => void>(() => {})
  const zoom = useZoom()

  useEffect(() => {
    const term = new Terminal({
      allowProposedApi: true,
      fontFamily: '"Cascadia Mono", "Cascadia Code", "SF Mono", Menlo, Monaco, Consolas, "Courier New", monospace',
      fontSize: BASE_FONT * getZoom(),
      lineHeight: 1.15,
      fontWeightBold: '600',
      drawBoldTextInBrightColors: false,
      minimumContrastRatio: 3,
      scrollback: 10000,
      linkHandler: {
        activate: (event, text) => {
          if (event.ctrlKey || event.metaKey) openExternal(text)
        },
        allowNonHttpProtocols: false,
      },
      cursorBlink: true,
      theme: { ...BASE_THEME, cursor: look.color, cursorAccent: BASE_THEME.background, selectionBackground: `${look.color}55` },
      ...(IS_MAC ? {} : { windowsPty: { backend: 'conpty' as const } }),
    })
    const fit = new FitAddon()
    term.loadAddon(fit)
    term.loadAddon(new WebLinksAddon((event, uri) => {
      if (event.ctrlKey || event.metaKey) openExternal(uri)
    }))
    const unicode = new Unicode11Addon()
    term.loadAddon(unicode)
    term.unicode.activeVersion = '11'
    term.open(inner.current!)
    termRef.current = term

    // Atalhos de zoom da app (Ctrl/Cmd + + − 0): nunca chegam ao PTY. O listener em captura de
    // `installZoom` já os trata; aqui é a garantia de que o xterm também os ignora.
    // Windows: Ctrl+C com seleção copia (sem seleção, vai para o CLI como interrupção); Ctrl+V cola.
    // macOS: nada a interceptar — Ctrl+C/Ctrl+V vão ao PTY e Cmd+C/Cmd+V seguem pelos eventos
    // nativos copy/paste, que o xterm já trata (sem navigator.clipboard.readText e seu balão "Colar").
    term.attachCustomKeyEventHandler((ev) => {
      if (handleZoomKey(ev)) return false
      if (IS_MAC || ev.type !== 'keydown') return true
      const key = ev.key.toLowerCase()
      if (ev.ctrlKey && key === 'c' && term.hasSelection()) {
        void navigator.clipboard.writeText(term.getSelection())
        term.clearSelection()
        return false
      }
      if (ev.ctrlKey && key === 'v') {
        ev.preventDefault()
        void navigator.clipboard.readText().then((text) => text && term.paste(text))
        return false
      }
      return true
    })

    // Painel mais estreito que o terminal: Shift+roda ou rolagem horizontal rolam o contêiner lateralmente.
    term.attachCustomWheelEventHandler((ev) => {
      const scroller = host.current?.parentElement
      if (!scroller || scroller.scrollWidth <= scroller.clientWidth) return true
      const dx = ev.deltaX !== 0 ? ev.deltaX : ev.shiftKey ? ev.deltaY : 0
      if (dx === 0 || (Math.abs(dx) < Math.abs(ev.deltaY) && !ev.shiftKey)) return true
      scroller.scrollLeft += dx
      ev.preventDefault()
      return false
    })

    let last = { rows: 0, cols: 0 }
    const refit = () => {
      if (!host.current || host.current.clientWidth < 20 || host.current.clientHeight < 20) return
      try {
        fit.fit()
        if (term.cols < TERM_MIN.cols) {
          term.resize(TERM_MIN.cols, term.rows)
        }
      } catch {
        return
      }
      if (term.rows !== last.rows || term.cols !== last.cols) {
        last = { rows: term.rows, cols: term.cols }
        terminalResize(agentId, term.rows, term.cols)
      }
    }
    refitRef.current = refit
    let frame = 0
    const observer = new ResizeObserver(() => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(refit)
    })
    observer.observe(host.current!)
    if (host.current!.parentElement) observer.observe(host.current!.parentElement)
    refit()

    // Durante o replay o xterm re-responde consultas antigas do histórico (ex.: ESC[c → ESC[?1;2c);
    // essas respostas não podem virar digitação no CLI.
    let replaying = 0
    const offOutput = onTerminalOutput(agentId, (data, replay) => {
      if (!replay) {
        term.write(data)
        return
      }
      term.reset()
      replaying++
      term.write(data, () => {
        replaying--
      })
    })
    const offInput = term.onData((data) => {
      if (!replaying) terminalInput(agentId, data)
    })
    terminalAttach(agentId)

    return () => {
      cancelAnimationFrame(frame)
      observer.disconnect()
      offOutput()
      offInput.dispose()
      term.dispose()
      termRef.current = null
    }
  }, [agentId]) // eslint-disable-line -- o tema segue em outro efeito

  useEffect(() => {
    const t = termRef.current
    if (t) t.options.theme = { ...BASE_THEME, cursor: look.color, cursorAccent: BASE_THEME.background, selectionBackground: `${look.color}55` }
  }, [look.color])

  // Zoom da app: a fonte acompanha (o contêiner interno tem zoom efetivo 1) e o terminal reajusta.
  useEffect(() => {
    const t = termRef.current
    if (!t) return
    t.options.fontSize = BASE_FONT * zoom
    refitRef.current()
  }, [zoom])

  useEffect(() => {
    if (focusSignal > 0) termRef.current?.focus()
  }, [focusSignal])

  return (
    <div className="terminal-host" ref={host} onMouseDown={() => termRef.current?.focus()}>
      <div className="terminal-inner" ref={inner} />
    </div>
  )
}
