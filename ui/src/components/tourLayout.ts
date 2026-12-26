/** Geometria pura do tutorial (px CSS do documento zoomado). Testada em ui/tests/tour.test.mjs. */

export interface Box {
  left: number
  top: number
  width: number
  height: number
}
export interface Size {
  width: number
  height: number
}
export type Placement = 'right' | 'left' | 'bottom' | 'top' | 'center'
export interface CardPlacement {
  left: number
  top: number
  placement: Placement
}

const clamp = (n: number, min: number, max: number) => Math.min(Math.max(n, min), Math.max(min, max))

/** O alvo só vale se tem tamanho e aparece ao menos em parte dentro da janela. */
export function isTargetVisible(target: Box | null | undefined, viewport: Size): target is Box {
  if (!target || target.width < 1 || target.height < 1) return false
  return (
    target.left < viewport.width &&
    target.top < viewport.height &&
    target.left + target.width > 0 &&
    target.top + target.height > 0
  )
}

/** Recorte do spotlight: alvo com folga, limitado à janela. */
export function spotlightBox(target: Box, viewport: Size, pad = 6): Box {
  const left = clamp(target.left - pad, 0, viewport.width)
  const top = clamp(target.top - pad, 0, viewport.height)
  const right = clamp(target.left + target.width + pad, 0, viewport.width)
  const bottom = clamp(target.top + target.height + pad, 0, viewport.height)
  return { left, top, width: right - left, height: bottom - top }
}

/**
 * Posição do card: ao lado do alvo (direita, esquerda, abaixo, acima, nessa ordem) no primeiro lado
 * em que cabe inteiro; sem alvo visível (ou sem lado com espaço) fica centralizado. Sempre dentro da janela.
 */
export function placeCard(
  target: Box | null | undefined,
  card: Size,
  viewport: Size,
  gap = 14,
  margin = 12,
): CardPlacement {
  const maxLeft = viewport.width - card.width - margin
  const maxTop = viewport.height - card.height - margin
  const center = (): CardPlacement => ({
    left: clamp((viewport.width - card.width) / 2, margin, maxLeft),
    top: clamp((viewport.height - card.height) / 2, margin, maxTop),
    placement: 'center',
  })
  if (!isTargetVisible(target, viewport)) return center()
  const midX = target.left + target.width / 2 - card.width / 2
  const midY = target.top + target.height / 2 - card.height / 2
  const candidates: { placement: Placement; left: number; top: number; fits: boolean }[] = [
    {
      placement: 'right',
      left: target.left + target.width + gap,
      top: midY,
      fits: target.left + target.width + gap + card.width <= viewport.width - margin,
    },
    { placement: 'left', left: target.left - gap - card.width, top: midY, fits: target.left - gap - card.width >= margin },
    {
      placement: 'bottom',
      left: midX,
      top: target.top + target.height + gap,
      fits: target.top + target.height + gap + card.height <= viewport.height - margin,
    },
    { placement: 'top', left: midX, top: target.top - gap - card.height, fits: target.top - gap - card.height >= margin },
  ]
  const hit = candidates.find((c) => c.fits)
  if (!hit) return center()
  return {
    placement: hit.placement,
    left: clamp(hit.left, margin, maxLeft),
    top: clamp(hit.top, margin, maxTop),
  }
}

/** O alvo existe e está renderizado (tem tamanho), esteja ou não dentro da janela. */
export function isRendered(target: Box | null | undefined): target is Box {
  return !!target && target.width >= 1 && target.height >= 1
}

/** Interseção de duas caixas; null se não se tocam. */
export function intersectBox(a: Box, b: Box): Box | null {
  const left = Math.max(a.left, b.left)
  const top = Math.max(a.top, b.top)
  const right = Math.min(a.left + a.width, b.left + b.width)
  const bottom = Math.min(a.top + a.height, b.top + b.height)
  return right - left < 1 || bottom - top < 1 ? null : { left, top, width: right - left, height: bottom - top }
}

/** O alvo cabe inteiro dentro da área visível (contêiner rolável ∩ janela). */
export function isFullyVisible(target: Box, bounds: Box): boolean {
  return (
    target.left >= bounds.left &&
    target.top >= bounds.top &&
    target.left + target.width <= bounds.left + bounds.width &&
    target.top + target.height <= bounds.top + bounds.height
  )
}

/** Alvo mais alto que a área visível rola para o topo; os demais, para o centro. */
export function scrollBlockFor(target: Box, bounds: Box): 'start' | 'center' {
  return target.height > bounds.height ? 'start' : 'center'
}

/** Spotlight recortado à área visível do contêiner; null se o alvo está todo fora dela. */
export function clipToBounds(target: Box, bounds: Box): Box | null {
  return intersectBox(target, bounds)
}
