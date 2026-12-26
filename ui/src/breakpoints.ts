/**
 * Breakpoints usados pelo JS. Espelham a tabela no topo de `styles.css` — mude os dois juntos.
 * (CSS não aceita variáveis em `@media`, por isso os números se repetem lá; a largura do viewport
 * é medida em px CSS efetivos, já com o zoom da app — ver `zoom.ts`.)
 */
export const BP = {
  /** Viewport até aqui: menu lateral vira gaveta sobreposta e começa fechado. */
  drawer: 1099,
  /** Área do workspace abaixo disto (ResizeObserver): orquestrador em cima, subagentes embaixo. */
  wsStack: 900,
} as const

/** Tamanho mínimo legível de um painel de subagente no grid (stack, split e maximizado). */
export const PANE_MIN = { width: 480, height: 240 } as const

/** Tamanho mínimo de um card no modo grade (permite >= 2 colunas na área de executores). */
export const CARD_MIN = { width: 300, height: 200 } as const

/** Largura e colunas mínimas do terminal dentro do painel (abaixo disto o painel rola na horizontal). */
export const TERM_MIN = { width: 660, cols: 80 } as const
