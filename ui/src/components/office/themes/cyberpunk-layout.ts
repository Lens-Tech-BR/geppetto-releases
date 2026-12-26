/**
 * Geometria do tema "Cyberpunk" (PURO: sem arte nem Canvas, testável em Node). É a FONTE ÚNICA dos números:
 * `cyberpunk.ts` desenha em cima destes retângulos e `tests/office.test.mjs` confere que as estações cabem
 * na sala, não se sobrepõem (1 a 12+ agentes) e que porta, interruptor e pausas ficam em chão livre.
 * Contrato dos temas: ver `./types.ts`.
 *
 * Anatomia de uma sala (480 px de largura; x 8..472 é o prédio, o resto é o "céu"/backdrop):
 *
 *   y+0   ┌──────────────┬─┬───────────────────────────────────────┐  parede norte (face de 32 px)
 *   y+32  │ ANTESSALA    │ │ GRADE METÁLICA                        │
 *         │ máq. bebidas │ │  terminais em fileiras ESCALONADAS     │
 *         │ + pausas     │ │  (cada fileira desloca meia coluna: as │
 *         │              │ │   raias de caminhada ficam livres)     │
 *   h-36  │              │ │  [painel de controle da luz]           │
 *         ▯ porta        │ ╵  ← passagem de 36 px até o corredor    │
 *   y+h   └──────────────┴────────────────────────────────────────┘
 *   (▯ = porta deslizante na parede OESTE: o agente nasce no vão e anda para leste, sem cruzar móvel algum)
 *
 * A simulação anda por um corredor horizontal logo abaixo da última fileira (`aisleBelow`, limitado ao `y` da
 * porta) e sobe pela raia do alvo; por isso nada fica no corredor `y+h-22` nem nas raias entre os terminais.
 */
import type { Point } from '../world'
import type { ThemeLayout } from './types'

export interface Box { x: number; y: number; w: number; h: number }

export const CYBER_WIDTH = 480
export const CYBER_COMMON_HEIGHT = 160
/** Parede norte da sala (face de 2 tiles). */
export const WALL_FACE = 32
/** Antessala (esquerda): x 8..BAY_RIGHT; divisória fina até DIVIDER_RIGHT; grade a partir daí. */
export const BAY_LEFT = 8
export const BAY_RIGHT = 90
export const DIVIDER_RIGHT = 96
export const ROOM_RIGHT = 472
/** Passagem aberta no pé da divisória (a antessala fala com a grade). */
export const GATE_HEIGHT = 36

/** Terminais: 5 por fileira, fileiras alternadas deslocadas meia coluna (raias livres para andar). */
export const COLS = 5
export const COL_PITCH = 66
export const STAGGER = COL_PITCH / 2
export const FIRST_X = 142
export const ROW_PITCH = 58
export const FIRST_ROW_Y = 76
/** Folga do corredor da porta (y+h-DOOR_UP), onde a simulação caminha. */
export const DOOR_UP = 22

/** Caixa que a arte de uma estação ocupa (monitores, mesa, cadeira) em torno do ponto dos pés. */
export const STATION_LEFT = 21
export const STATION_RIGHT = 21
export const STATION_UP = 44
export const STATION_DOWN = 8
/** Telas (relativas ao ponto dos pés): central e laterais. A arte estática as apaga e o `Live` as anima. */
export const STATION_SCREENS: readonly Box[] = [
  { x: -8, y: -40, w: 16, h: 14 },
  { x: -19, y: -36, w: 8, h: 11 },
  { x: 11, y: -36, w: 8, h: 11 },
]
export const stationBox = (p: Point): Box => ({ x: p.x - STATION_LEFT, y: p.y - STATION_UP, w: STATION_LEFT + STATION_RIGHT, h: STATION_UP + STATION_DOWN })

/** Linhas (fileiras) necessárias para `stations` terminais. */
export const rowsFor = (stations: number) => Math.max(1, Math.ceil(stations / COLS))
export const rowY = (row: number, roomY: number) => roomY + FIRST_ROW_Y + row * ROW_PITCH

/** Móveis fixos da antessala e do painel, em caixas (px do prédio). Arte e testes usam as mesmas. */
export interface RoomFixtures {
  /** Batentes da porta deslizante na parede OESTE da antessala (o vão fica entre os dois batentes). */
  portal: Box
  /** Máquinas de bebida/ramen encostadas na parede norte da antessala. */
  drinks: Box
  /** Painel de controle da luz, encostado à divisória. */
  console: Box
  /** Banqueta/mesinha de pausa. */
  stool: Box
}
export function fixtures(roomY: number, roomH: number): RoomFixtures {
  return {
    portal: { x: BAY_LEFT, y: roomY + roomH - 46, w: 9, h: 38 },
    drinks: { x: 12, y: roomY + 24, w: 72, h: 40 },
    // Alto: sobe acima da cabeça de quem fica de frente para ele (o personagem cobre só a base).
    console: { x: 100, y: roomY + roomH - 76, w: 16, h: 26 },
    stool: { x: 10, y: roomY + 84, w: 14, h: 14 },
  }
}

export const CYBER_LAYOUT: ThemeLayout = {
  width: CYBER_WIDTH,
  commonHeight: CYBER_COMMON_HEIGHT,
  roomGap: 8,
  bottomPad: 12,
  // A última fileira (ponto dos pés + cadeira) e o corredor da porta têm de caber; mínimo 150 px (antessala).
  roomHeight: stations => Math.max(150, FIRST_ROW_Y + (rowsFor(stations) - 1) * ROW_PITCH + 56),
  station: (index, roomY) => {
    const row = Math.floor(index / COLS)
    return { x: FIRST_X + (index % COLS) * COL_PITCH + (row % 2) * STAGGER, y: rowY(row, roomY) }
  },
  // Nasce no vão da porta (parede oeste) e anda para leste pelo corredor livre `y+h-22`.
  door: (roomY, roomH) => ({ x: 26, y: roomY + roomH - DOOR_UP }),
  lights: (roomY, roomH) => ({ x: 108, y: roomY + roomH - 32 }),
  // Em frente às máquinas, na antessala (altura mínima 150: sempre acima da porta).
  breaks: roomY => [{ x: 58, y: roomY + 86 }, { x: 34, y: roomY + 96 }, { x: 74, y: roomY + 98 }],
  // Na raia entre o terminal do orquestrador e o do vizinho (meia coluna à direita).
  deliveryOffset: { x: STAGGER, y: 0 },
  aisleBelow: 20,
  poses: {
    work: { pose: 'type', dir: 'up' },
    attention: { pose: 'raise_hand', dir: 'down' },
    rest: { pose: 'drink', dir: 'down', held: 'coffee' },
    restChat: 'talk',
    idle: { pose: 'stand', dir: 'down' },
    deliver: { pose: 'cheer', dir: 'left' },
    lights: { pose: 'use', dir: 'up' },
  },
}
