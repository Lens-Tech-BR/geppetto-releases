/**
 * Mascotes do Palco (`Stage.tsx`): bonequinhos em pixel art estilizada e futurista
 * (estilo Habbo / cyber-streetwear), mantendo a identidade de cada CLI vinda de `cli.ts`.
 *
 * Contrato de caixa (`mascotBox.ts`):
 * - Origem `(0, 0)` nos pés, centrado em `x = 0` (`1` unidade SVG = `1` pixel).
 * - Altura base: `MASCOT_HEIGHT = 28` (`y ∈ [-28, 0]`, largura aprox. `x ∈ [-10, 10]`).
 * - Altura com coroa flutuante: `MASCOT_CROWN_HEIGHT = 35` (`y ∈ [-35, 0]`).
 * - Classes CSS de animação preservadas: `mc-working`, `mc-arm-l`, `mc-arm-r`,
 *   `mc-eyes`, `mc-twinkle`, `mc-crown`, `mc-doc`, `mc-typing`.
 */
import { useId, type ReactNode } from 'react'
import type { CliKind, CliLook } from '../cli'

export interface MascotProps {
  look: CliLook
  /** Trabalhando: braços batendo e indicador pixelado acima da cabeça. */
  working?: boolean
  /** Orquestrador: sobretudo cyber e coroa holográfica dourada flutuante. */
  crown?: boolean
  /** Segurando um datapad holográfico com ✓ verde pixelado. */
  holdingDoc?: boolean
}

type Palette = Record<string, string | undefined>

interface PixelLayerProps {
  rows: readonly string[]
  palette: Palette
  /** Coordenada X da coluna 0 (padrão: centralizado em `x = 0`). */
  ox?: number
  /** Coordenada Y da linha 0. */
  oy: number
  className?: string
}

/** Converte matriz ASCII + paleta em `<rect>` agrupados por run-length horizontal (1px = 1u). */
function PixelLayer({ rows, palette, ox, oy, className }: PixelLayerProps) {
  const width = rows[0]?.length ?? 0
  const startX = ox ?? -Math.floor(width / 2)
  const rects: ReactNode[] = []

  for (let y = 0; y < rows.length; y++) {
    const row = rows[y]
    let x = 0
    while (x < row.length) {
      const ch = row[x]
      const color = ch === '.' || ch === ' ' ? undefined : palette[ch]
      if (!color) {
        x++
        continue
      }
      let run = 1
      while (x + run < row.length && row[x + run] === ch) {
        run++
      }
      rects.push(
        <rect
          key={`${x},${y}`}
          x={startX + x}
          y={oy + y}
          width={run}
          height={1}
          fill={color}
        />,
      )
      x += run
    }
  }

  return className ? <g className={className}>{rects}</g> : <>{rects}</>
}

const OUTLINE = '#0a0c12'

const BASE_PALETTE: Palette = {
  O: OUTLINE,
  S: '#f3c6a5',
  s: '#d99f7c',
  h: '#ffe0c4',
  P: '#232938',
  p: '#161a24',
  q: '#353e54',
  K: '#1c202b',
  k: '#2f3646',
  W: '#e2e8f0',
  D: '#131722',
}

/** Calça cargo/jogger + tênis chunky futuristas (y ∈ [-7, 0], 17 cols, ox = -8). */
const LEGS_ROWS = [
  '...OPPPPOPPPPO...',
  '...OpPPq.qPPpO...',
  '...OPPPp.pPPPO...',
  '...OpPPO.OPPpO...',
  '..OKKKKO.OKKKKO..',
  '..OKWWKO.OKWWKO..',
  '..ONNNNO.ONNNNO..',
]

/** Braço esquerdo (pivô no ombro em (-7, -14)). */
const ARM_L_ROWS = [
  '.OO',
  'OJO',
  'OJO',
  'OJO',
  'ONO',
  'OSO',
  '.O.',
]

/** Braço direito (pivô no ombro em (+7, -14)). */
const ARM_R_ROWS = [
  'OO.',
  'OJO',
  'OJO',
  'OJO',
  'ONO',
  'OSO',
  '.O.',
]

/** Sobretudo / capa cyber longa do orquestrador (abas sobre as pernas, y ∈ [-7, -4]). */
const CROWN_COAT_TAILS_ROWS = [
  '.OVG.........GVO.',
  '.OGV.........VGO.',
  '.OVD.........DVO.',
  '..OO.........OO..',
]

/** Coroa holográfica dourada flutuante (y ∈ [-35, -30], 19 cols, ox = -9). */
const CROWN_ROWS = [
  '....O...OOO...O....',
  '....OY..OYO..YO....',
  '....OGOYOGOYOGO....',
  '....OGGGVGGGGGO....',
  '....ODDDDDDDDDO....',
  '....OOOOOOOOOOO....',
]

const CROWN_SPARKLES_ROWS = [
  '..T.............T..',
  '...................',
  '.T...............T.',
]

/** Datapad holográfico com ✓ verde pixelado (holdingDoc, 9×11). */
const DATAPAD_ROWS = [
  '.OOOOOOO.',
  'OBBBBBBBO',
  'OBDDDDDBO',
  'OBDDDDGBO',
  'OBDDDGBBO',
  'OBGDGDDDO',
  'OBDGDDDDO',
  'OBDDDDDBO',
  'OBBBBBBB0'.replace('0', 'O'),
  'OBCCCCBBO',
  '.OOOOOOO.',
]

interface CharacterStyle {
  torsoRows: readonly string[]
  headRows: readonly string[]
  eyesRows: readonly string[]
  eyesOy: number
  twinkleRows?: readonly string[]
  twinkleOy?: number
  neckRows?: readonly string[]
  neckOy?: number
  palette: (fill: string, color: string) => Palette
}

const HOODIE_TORSO = [
  '...OOHHHHHHHOO...',
  '..OHJJJJZJJJJHO..',
  '..OJJjJJZJJjJJO..',
  '..OJJJCCZCCJJJO..',
  '..OJJJJJZJJJJJO..',
  '..OJjJJJZJJJjJO..',
  '..OJJJJJJJJJJJO..',
  '...OjjjjjjjjjO...',
]

const BOMBER_TORSO = [
  '...OOBBBBBBBBOO..',
  '..OJJJJDDDJJJJO..',
  '..OJJjJDDDJjJJO..',
  '..OJJJZDCDZJJJO..',
  '..OJJJJDDDJJJJO..',
  '..OJjJJDDDJJjJO..',
  '..OJJjjjjjjjJJO..',
  '...OjjjjjjjjjO...',
]

const PARKA_TORSO = [
  '...OOKKKKKKKOO...',
  '..OKKKKZZZKKKKO..',
  '..OKkKKZGZKKkKO..',
  '..OKKKKZGGKKKKO..',
  '..OKKKKZZZKKKKO..',
  '..OKkKKKKKKKkKO..',
  '..OKKKKkkkKKKKO..',
  '...OkkkkkkkkkO...',
]

const ASYM_COAT_TORSO = [
  '...OOCCCCCCCOO...',
  '..OCCCCNNCCCCCO..',
  '..OCcCCCNNCCcCO..',
  '..OCCCCcNNcCCCO..',
  '..OCCCCCNNCcCCO..',
  '..OCcCCCCNNCCCO..',
  '..OCCCCCcccCCCO..',
  '...OcccccccccO...',
]

const CROWN_TORSO = [
  '...OOGVVVVVGGO...',
  '..OTTTGVVVGTTTO..',
  '..OTtTGVVVGTtTO..',
  '..OTTTGVGVGTTTO..',
  '..OTTTGGGGTTTTO..',
  '..OTtTTVVVTTtTO..',
  '..OTTTGVVVGTTTO..',
  '...OtdVVVVVdtO...',
]

const STANDARD_HEAD_BASE = [
  '....OOHHHHHHHOO....',
  '...OHHhHHHHHhHHO...',
  '...OHHSSSSSSSHHO...',
  '...OSSSSSSSSSSSO...',
  '...OSSSSSSSSSSSO...',
  '...OSSSSSSSSSSSO...',
  '...OSsSSSSSSSsSO...',
  '....OSSsssssSSO....',
  '.....OSSSSSSSO.....',
  '......OOOOOOO......',
]

const STYLES: Record<CliKind, CharacterStyle> = {
  claude: {
    torsoRows: HOODIE_TORSO,
    headRows: [
      '.....OO..OO..OO....',
      '....OHHHOHHHOHO....',
      '...OHhHHHHHhHHHO...',
      '..OOHHHHHHHHHHHHOO.',
      '...OHHHSSSSSHHHO...',
      '.OOCOHSSSSSSSHOCOO.',
      '.OCNOSHSSSSSHSONCO.',
      '.OCNOSHSSSSSHSONCO.',
      '.OCNOSsssssssSONCO.',
      '.OOCOHSSSSSSSHOCOO.',
      '...OOHSShShSSHOO...',
      '....OOSsssssSOO....',
      '.....OOOOOOOOO.....',
    ],
    eyesRows: [
      '......EW...WE......',
      '......EE...EE......',
    ],
    eyesOy: -21,
    palette: (fill, color) => ({
      ...BASE_PALETTE,
      J: fill,
      j: '#a85136',
      H: '#4a2c23',
      h: '#6e4235',
      Z: '#ffd7c4',
      C: '#1e2330',
      N: color,
      E: OUTLINE,
    }),
  },

  agy: {
    torsoRows: BOMBER_TORSO,
    headRows: STANDARD_HEAD_BASE,
    eyesRows: [
      '..OOOOOOOOOOOOOOO..',
      '..OFFFFWWFFFFFFFO..',
      '..OOOOOOOOOOOOOOO..',
    ],
    eyesOy: -22,
    twinkleRows: [
      '.........F.........',
      '.......FFFFF.......',
      '.........F.........',
    ],
    twinkleOy: -28,
    palette: (fill, color) => ({
      ...BASE_PALETTE,
      J: fill,
      j: '#312e81',
      B: '#1e1b4b',
      H: '#6366f1',
      h: '#c7d2fe',
      Z: '#e0e7ff',
      C: '#38bdf8',
      N: fill,
      F: fill,
      W: '#e0f2fe',
      T: color,
    }),
  },

  gemini: {
    torsoRows: BOMBER_TORSO,
    headRows: STANDARD_HEAD_BASE,
    eyesRows: [
      '..OOOOOOOOOOOOOOO..',
      '..OFFFFWWFFFFFFFO..',
      '..OOOOOOOOOOOOOOO..',
    ],
    eyesOy: -22,
    twinkleRows: [
      '.........F.........',
      '.......FFFFF.......',
      '.........F.........',
    ],
    twinkleOy: -28,
    palette: (fill, color) => ({
      ...BASE_PALETTE,
      J: fill,
      j: '#312e81',
      B: '#1e1b4b',
      H: '#6366f1',
      h: '#c7d2fe',
      Z: '#e0e7ff',
      C: '#38bdf8',
      N: fill,
      F: fill,
      W: '#e0f2fe',
      T: color,
    }),
  },

  codex: {
    torsoRows: PARKA_TORSO,
    headRows: [
      '.....OOOOOOOOO.....',
      '....OCCcCcCCCCO....',
      '....OCCZZZZCCCO....',
      '.OOOOCCCCCCCCCcO...',
      '.OcccOSSSSSSSSSO...',
      '...OSSSSSSSSSSSO...',
      '...OSSSSSSSSSSSO...',
      '...OSSSSSSSSSSSO...',
      '...OSsSSSSSSSsSO...',
      '....OSSsssssSSO....',
      '.....OSSSSSSSO.....',
      '......OOOOOOO......',
      '...................'.replace(/./g, '.'),
    ],
    eyesRows: [
      '...OOOOOOOOOOOOO...',
      '...ODGGGDDDGGGDO...',
      '...OOOOOOOOOOOOO...',
    ],
    eyesOy: -22,
    palette: (_fill, color) => ({
      ...BASE_PALETTE,
      J: '#27272a',
      C: '#27272a',
      c: '#3f3f46',
      Z: color,
      G: '#4ade80',
      N: '#4ade80',
      D: '#052e16',
    }),
  },

  cursor: {
    torsoRows: ASYM_COAT_TORSO,
    headRows: [
      '.....OOOOOOOOO.....',
      '....OHHHHHhHHHO....',
      '...OHHhHHHHHHhHO...',
      '...OHHHHHHSSSSHO...',
      '...OHHHHSSSSSSSO...',
      '...OHHSSSSSSSSSO...',
      '...OSSSSSSSSSSSO...',
      '...OSSSSSSSSSSSO...',
      '...OSsSSSSSSSsSO...',
      '....OSSsssssSSO....',
      '.....OSSSSSSSO.....',
      '......OOOOOOO......',
      '...................',
    ],
    eyesRows: [
      '.........OOOOOO....',
      '......EW.OBWWBO....',
      '......EE.OBBBBO....',
      '.........OOOOOO....',
    ],
    eyesOy: -22,
    twinkleRows: [
      '.............W.....',
      '............WWW....',
      '.............W.....',
    ],
    twinkleOy: -23,
    palette: (_fill, color) => ({
      ...BASE_PALETTE,
      J: '#64748b',
      C: color,
      c: '#475569',
      H: '#334155',
      h: '#64748b',
      N: '#38bdf8',
      B: '#0ea5e9',
      E: OUTLINE,
    }),
  },

  generic: {
    torsoRows: HOODIE_TORSO,
    headRows: [
      '....OO..OOO..OO....',
      '...OHHHOHHHOHHHO...',
      '...OHhHHHHHHHhHO...',
      '...OHHSSSSSSSHHO...',
      '...OSSSSSSSSSSSO...',
      '...OSSSSSSSSSSSO...',
      '...OSSSSSSSSSSSO...',
      '...OSsSSSSSSSsSO...',
      '....OSSsssssSSO....',
      '.....OSSSSSSSO.....',
      '......OOOOOOO......',
      '...................',
      '...................',
    ],
    eyesRows: [
      '...OOOOOOOOOOOOO...',
      '...ODWDDODDWDDDO...',
      '....OOOOO.OOOOO....',
    ],
    eyesOy: -22,
    neckRows: [
      '....OO.......OO....',
      '...OCNOOOOOOONCO...',
    ],
    neckOy: -16,
    palette: (fill, color) => ({
      ...BASE_PALETTE,
      J: fill,
      j: '#2563eb',
      H: '#292524',
      h: '#57534e',
      Z: '#bae6fd',
      C: '#1e293b',
      N: color,
      D: '#0f172a',
      W: '#38bdf8',
    }),
  },
}

const CROWN_PALETTE_EXTRA: Palette = {
  T: '#1a1426',
  t: '#2c2040',
  d: '#120d1c',
  G: '#fbbf24',
  Y: '#fef08a',
  D: '#d97706',
  V: '#a855f7',
}

const CROWN_SHADES_ROWS = [
  '...OOOOOOOOOOOOO...',
  '...ODYDDODDYDDDO...',
  '....OOOOO.OOOOO....',
]

/** Cores do degradê, lidas de `look.gradient` (CSS) para não duplicar a identidade fora de `cli.ts`. */
function gradientStops(gradient: string): string[] {
  return gradient.match(/#[0-9a-fA-F]{3,8}\b/g) ?? []
}

/** Mascote do CLI em pixel art (fragmento SVG; ver contrato em `mascotBox.ts`). */
export function Mascot({ look, working = false, crown = false, holdingDoc = false }: MascotProps) {
  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, '')
  const stops = look.gradient ? gradientStops(look.gradient) : []
  const gradId = stops.length > 1 ? `mc-grad-${uid}` : null
  const fill = gradId ? `url(#${gradId})` : look.color

  const style = STYLES[look.kind] ?? STYLES.generic
  const basePalette = style.palette(fill, look.color)
  const palette: Palette = crown
    ? { ...basePalette, ...CROWN_PALETTE_EXTRA, J: '#2c2040', N: '#fbbf24' }
    : basePalette

  return (
    <g
      className={`mascot mc-${look.kind} ${working ? 'mc-working' : ''}`}
      shapeRendering="crispEdges"
    >
      {gradId && (
        <defs>
          <linearGradient id={gradId} gradientUnits="userSpaceOnUse" x1={-9} y1={-26} x2={9} y2={-6}>
            {stops.map((c, i) => (
              <stop key={i} offset={`${(i / (stops.length - 1)) * 100}%`} stopColor={c} />
            ))}
          </linearGradient>
        </defs>
      )}

      {/* Pernas e tênis chunky futuristas */}
      <PixelLayer rows={LEGS_ROWS} palette={palette} ox={-8} oy={-7} />
      {crown && <PixelLayer rows={CROWN_COAT_TAILS_ROWS} palette={palette} ox={-8} oy={-7} />}

      {/* Braços (giram em volta do ombro quando trabalhando) */}
      <g transform="translate(-7 -14)">
        <g className="mc-arm mc-arm-l">
          <PixelLayer rows={ARM_L_ROWS} palette={palette} ox={-2} oy={-1} />
        </g>
      </g>
      <g transform="translate(7 -14)">
        <g className="mc-arm mc-arm-r">
          <PixelLayer rows={ARM_R_ROWS} palette={palette} ox={-1} oy={-1} />
        </g>
      </g>

      {/* Tronco: jaqueta/moletom/parka ou sobretudo cyber do orquestrador */}
      <g className="mc-body">
        <PixelLayer
          rows={crown ? CROWN_TORSO : style.torsoRows}
          palette={palette}
          ox={-8}
          oy={-15}
        />
        {!crown && style.neckRows && style.neckOy !== undefined && (
          <PixelLayer rows={style.neckRows} palette={palette} ox={-9} oy={style.neckOy} />
        )}
      </g>

      {/* Cabeça, olhos/viseira e detalhes neon */}
      <g className="mc-head">
        <PixelLayer rows={style.headRows} palette={palette} ox={-9} oy={-28} />
        {crown ? (
          <PixelLayer
            rows={CROWN_SHADES_ROWS}
            palette={{ O: OUTLINE, D: '#0f172a', Y: '#fef08a' }}
            ox={-9}
            oy={-22}
            className="mc-eyes"
          />
        ) : (
          <PixelLayer
            rows={style.eyesRows}
            palette={palette}
            ox={-9}
            oy={style.eyesOy}
            className="mc-eyes"
          />
        )}
        {style.twinkleRows && style.twinkleOy !== undefined && (
          <PixelLayer
            rows={style.twinkleRows}
            palette={palette}
            ox={-9}
            oy={style.twinkleOy}
            className="mc-twinkle"
          />
        )}
      </g>

      {/* Coroa holográfica dourada flutuante do orquestrador (y ∈ [-35, -30]) */}
      {crown && (
        <g className="mc-crown">
          <PixelLayer rows={CROWN_ROWS} palette={CROWN_PALETTE_EXTRA} ox={-9} oy={-35} />
          <PixelLayer
            rows={CROWN_SPARKLES_ROWS}
            palette={{ T: '#fef08a' }}
            ox={-9}
            oy={-34}
            className="mc-twinkle"
          />
        </g>
      )}

      {/* Datapad holográfico com ✓ verde pixelado */}
      {holdingDoc && (
        <g className="mc-doc" transform="translate(10 -12)">
          <PixelLayer
            rows={DATAPAD_ROWS}
            palette={{
              O: OUTLINE,
              B: '#38bdf8',
              C: '#bae6fd',
              D: '#0f172a',
              G: '#4ade80',
            }}
            ox={-4}
            oy={-5}
          />
        </g>
      )}

      {/* Indicador de digitação: 3 quadradinhos pixelados pulsando */}
      {working && (
        <g className="mc-typing" transform={`translate(0 ${crown ? -38 : -31})`}>
          <rect x={-5} y={-1} width={2} height={2} fill="#94a3b8" />
          <rect x={-1} y={-1} width={2} height={2} fill="#94a3b8" />
          <rect x={3} y={-1} width={2} height={2} fill="#94a3b8" />
        </g>
      )}
    </g>
  )
}
