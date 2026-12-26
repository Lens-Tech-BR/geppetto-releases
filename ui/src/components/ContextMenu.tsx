import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { cssPx, cssRect, viewport } from '../zoom'

export type MenuItem =
  | { separator: true }
  | {
      label: string
      icon?: ReactNode
      onSelect: () => void
      danger?: boolean
      disabled?: boolean
    }

const MARGIN = 8

/**
 * Menu de contexto no estilo do app. Abre em (x, y) de viewport e se ajusta para ficar dentro dela.
 * Fecha com Esc, clique fora, rolagem, resize e Tab; setas/Home/End navegam e Enter/Espaço ativam.
 * Ao fechar, devolve o foco ao elemento que o tinha antes de abrir.
 */
export function ContextMenu({ x, y, items, onClose }: { x: number; y: number; items: MenuItem[]; onClose: () => void }) {
  const ref = useRef<HTMLDivElement>(null)
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null)
  const [index, setIndex] = useState(-1)
  const onCloseRef = useRef(onClose)
  onCloseRef.current = onClose

  const enabled = items.flatMap((it, i) => ('separator' in it || it.disabled ? [] : [i]))

  // Posição: mede o menu e o encosta dentro da viewport (vira para cima/esquerda se não couber).
  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    // x/y chegam como clientX/Y (px físicos); posição e medidas em px CSS do documento zoomado.
    const { width, height } = cssRect(el.getBoundingClientRect())
    const vp = viewport()
    const left = Math.max(MARGIN, Math.min(cssPx(x), vp.width - width - MARGIN))
    const top = Math.max(MARGIN, Math.min(cssPx(y), vp.height - height - MARGIN))
    setPos({ left, top })
  }, [x, y, items.length])

  // Foco no menu (e de volta ao fechar) e primeiro item ativo para o teclado.
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null
    ref.current?.focus({ preventScroll: true })
    setIndex(enabled[0] ?? -1)
    return () => {
      if (previous && document.contains(previous)) previous.focus({ preventScroll: true })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    const close = () => onCloseRef.current()
    const onDown = (e: PointerEvent) => {
      if (!ref.current?.contains(e.target as Node)) close()
    }
    const onScroll = (e: Event) => {
      if (!ref.current?.contains(e.target as Node)) close()
    }
    window.addEventListener('pointerdown', onDown, true)
    window.addEventListener('scroll', onScroll, true)
    window.addEventListener('wheel', close, { passive: true })
    window.addEventListener('resize', close)
    window.addEventListener('blur', close)
    return () => {
      window.removeEventListener('pointerdown', onDown, true)
      window.removeEventListener('scroll', onScroll, true)
      window.removeEventListener('wheel', close)
      window.removeEventListener('resize', close)
      window.removeEventListener('blur', close)
    }
  }, [])

  const choose = (i: number) => {
    const it = items[i]
    if (!it || 'separator' in it || it.disabled) return
    onClose()
    it.onSelect()
  }

  const onKeyDown = (e: React.KeyboardEvent) => {
    const move = (dir: 1 | -1) => {
      if (!enabled.length) return
      const at = enabled.indexOf(index)
      setIndex(enabled[(at + dir + enabled.length) % enabled.length])
    }
    switch (e.key) {
      case 'Escape':
        e.preventDefault()
        e.stopPropagation()
        return onClose()
      case 'Tab':
        return onClose()
      case 'ArrowDown':
        e.preventDefault()
        return move(1)
      case 'ArrowUp':
        e.preventDefault()
        return move(-1)
      case 'Home':
        e.preventDefault()
        return setIndex(enabled[0] ?? -1)
      case 'End':
        e.preventDefault()
        return setIndex(enabled[enabled.length - 1] ?? -1)
      case 'Enter':
      case ' ':
        e.preventDefault()
        return choose(index)
    }
  }

  return createPortal(
    <div
      ref={ref}
      className="ctx-menu"
      role="menu"
      tabIndex={-1}
      style={pos ? { left: pos.left, top: pos.top } : { left: cssPx(x), top: cssPx(y), opacity: 0 }}
      onKeyDown={onKeyDown}
      onContextMenu={(e) => e.preventDefault()}
    >
      {items.map((it, i) =>
        'separator' in it ? (
          <div key={i} className="ctx-sep" role="separator" />
        ) : (
          <button
            key={i}
            role="menuitem"
            tabIndex={-1}
            disabled={it.disabled}
            className={`ctx-item ${it.danger ? 'danger' : ''} ${i === index ? 'active' : ''}`}
            onMouseEnter={() => !it.disabled && setIndex(i)}
            onClick={() => choose(i)}
          >
            <span className="ctx-icon">{it.icon}</span>
            <span className="ellipsis">{it.label}</span>
          </button>
        ),
      )}
    </div>,
    document.body,
  )
}
