export const GRID_GAP = 6
export const DEFAULT_CARD_MIN = { width: 300, height: 200 } as const

export interface CardSize {
  width: number
  height: number
}

/**
 * Escolhe colunas × linhas para N painéis no modo grade de modo que cada célula fique
 * o mais perto possível da proporção de um terminal (~1,7:1), respeitando `min.width`.
 * Quando n >= 2 e cabem ao menos 2 colunas (`width >= 2 * min.width + gap`), força
 * `cols >= 2` para que o modo cards não degenere em lista. Se as linhas não couberem
 * na altura, o grid rola na vertical (`min.height`) em vez de encolher os terminais.
 */
export function bestGrid(
  n: number,
  width: number,
  height: number,
  min: CardSize = DEFAULT_CARD_MIN,
  gap: number = GRID_GAP,
): { cols: number; rows: number } {
  if (n <= 1) return { cols: 1, rows: 1 }
  const maxCols = Math.max(1, Math.min(n, Math.floor((width + gap) / (min.width + gap))))
  const minCols = maxCols >= 2 ? 2 : 1
  let best = { cols: minCols, rows: Math.ceil(n / minCols), score: -Infinity }
  for (let cols = minCols; cols <= maxCols; cols++) {
    const rows = Math.ceil(n / cols)
    const cw = width / cols
    const ch = height / rows
    const aspect = cw / ch
    let score = -Math.abs(Math.log(aspect / 1.7))
    if (cw < min.width) score -= 3
    if (ch < min.height) score -= 3 // não cabe: o grid rola e esconde painéis
    score -= (cols * rows - n) * 0.15 // células vazias
    if (score > best.score) best = { cols, rows, score }
  }
  return { cols: best.cols, rows: best.rows }
}
