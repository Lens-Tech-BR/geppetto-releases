/**
 * Geometria e poses do tema "Escritório" (PURO: sem arte nem Canvas, testável em Node). Também é o layout
 * dos stubs `cyberpunk`/`gym` enquanto reaproveitam o desenho do escritório. Contrato: `./types.ts`.
 */
import type { ThemeLayout } from './types'

/** Geometria do escritório: 5 estações por fileira, porta (elevador) e café na lateral esquerda da sala. */
export const OFFICE_LAYOUT: ThemeLayout = {
  width: 480,
  commonHeight: 160,
  roomGap: 8,
  bottomPad: 12,
  roomHeight: stations => Math.max(152, 64 + Math.ceil(stations / 5) * 64),
  station: (index, roomY) => ({ x: 140 + (index % 5) * 66, y: roomY + 78 + Math.floor(index / 5) * 64 }),
  door: (roomY, roomH) => ({ x: 48, y: roomY + roomH - 22 }),
  lights: (roomY, roomH) => ({ x: 106, y: roomY + roomH - 25 }),
  breaks: (roomY, roomH) => [0, 1, 2].map(k => ({ x: 74, y: roomY + roomH - 22 - k * 18 })),
  deliveryOffset: { x: 24, y: 0 },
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
