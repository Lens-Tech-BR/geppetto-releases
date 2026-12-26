/**
 * Tema "Escritório": o prédio original (lobby de mármore, cozinha, lounge, banheiros; salas de carpete
 * com mesa + computador). `createOfficeTheme(look)` monta este desenho com a paleta/rótulos/luz do `look`;
 * `cyberpunk.ts` e `gym.ts` têm arte própria.
 * Contrato dos temas: ver `./types.ts`.
 */
import * as art from '../../../vendor/habblaud/client/src/art'
import type { Appearance, FloorKind, FurnitureKind, Sprite } from '../../../vendor/habblaud/client/src/art/api'
import type { ThemeId } from './ids'
import { OFFICE_LAYOUT } from './office-layout'
import type { OfficeTheme, ThemeLabels, ThemeLighting, ThemePalette } from './types'

export { OFFICE_LAYOUT }

function sprite(ctx: CanvasRenderingContext2D, s: Sprite, x: number, y: number) {
  ctx.drawImage(s.canvas, Math.round(x - s.ax), Math.round(y - s.ay))
}
function furniture(ctx: CanvasRenderingContext2D, kind: FurnitureKind, x: number, y: number, variant?: string, state = 0) {
  const s = art.furnitureSprites(kind, variant, state)
  sprite(ctx, s.base, x, y)
  if (s.front) sprite(ctx, s.front, x, y)
}

/** O que muda entre o escritório e as variações que reaproveitam o seu desenho. */
export interface OfficeLook {
  id: ThemeId
  name: string
  description: string
  labels: ThemeLabels
  palette: ThemePalette
  lighting: ThemeLighting
  /** Tinta dos rótulos das áreas comuns (sobre o piso). */
  areaInk: string
  /** Parede das áreas comuns. */
  commonWall: string
  floors: { lobby: FloorKind; breakRoom: FloorKind; lounge: FloorKind; restrooms: FloorKind; corridor: FloorKind }
  /** Sobrescreve a cor da parede e do carpete que `art.roomTheme(seed)` sortearia para a sala. */
  roomWall?: string
  carpet?: readonly [string, string]
  dress?: (base: Appearance, who: { id: string; principal: boolean }) => Appearance
}

export const OFFICE_LOOK: OfficeLook = {
  id: 'office',
  name: 'Escritório',
  description: 'Escritório claro com mesas e computadores.',
  labels: {
    title: 'GEPPETTO · ESCRITÓRIO',
    aria: 'Prédio com uma sala por sessão, lobby, cozinha, lounge e banheiros',
    empty: 'Nenhuma sessão em andamento',
    areas: { lobby: 'Lobby', breakRoom: 'Cozinha', lounge: 'Lounge', restrooms: 'Banheiros' },
    activity: { type: 'Digitando', attention: 'Precisa de você', coffee: 'Café / conversa', wait: 'Aguardando', leave: 'Saindo', rain: 'Falhou' },
  },
  palette: { backdrop: '#334752', ink: '#263343', caption: '#9fb4c2', bubble: '#283344', bubbleText: '#e8c35a', rainCloud: '#7e8caa', rainDrop: '#79b9ed' },
  lighting: { mode: 'clock' },
  areaInk: '#273446',
  commonWall: '#e1e6ed',
  floors: { lobby: 'marble', breakRoom: 'tile_check', lounge: 'wood', restrooms: 'tile_white', corridor: 'concrete' },
}

export function createOfficeTheme(look: OfficeLook): OfficeTheme {
  const L = OFFICE_LAYOUT
  const { palette, labels } = look
  const roomStyle = (seed: number) => {
    const style = art.roomTheme(seed)
    return look.roomWall ? { ...style, wall: { ...style.wall, base: look.roomWall } } : style
  }
  return {
    id: look.id,
    name: look.name,
    description: look.description,
    labels,
    palette,
    lighting: look.lighting,
    layout: L,
    dress: look.dress,
    drawCommon(c) {
      const f = look.floors
      art.drawFloor(c, f.lobby, 8, 30, 464, 120, { seed: 1 })
      art.drawWallFace(c, 8, 8, 464, { base: look.commonWall })
      art.drawFloor(c, f.breakRoom, 110, 40, 112, 100, { seed: 2 })
      art.drawFloor(c, f.lounge, 230, 40, 130, 100, { seed: 3 })
      art.drawFloor(c, f.restrooms, 368, 40, 104, 100, { seed: 4 })
      furniture(c, 'elevator', 48, 72, undefined, 4)
      furniture(c, 'counter_sink', 130, 74)
      furniture(c, 'coffee_machine', 158, 74)
      furniture(c, 'fridge', 200, 78)
      furniture(c, 'sofa', 288, 85, 'down')
      furniture(c, 'coffee_table', 288, 114)
      furniture(c, 'plant_tall', 342, 112)
      furniture(c, 'toilet_stall', 400, 93)
      furniture(c, 'sink', 448, 76)
      c.fillStyle = look.areaInk; c.font = '10px sans-serif'; c.textAlign = 'center'
      const a = labels.areas
      for (const [label, x] of [[a.lobby, 48], [a.breakRoom, 163], [a.lounge, 290], [a.restrooms, 418]] as const) c.fillText(label, x, 133)
    },
    drawRoom(c, room) {
      const { y, h, seed } = room, style = roomStyle(seed)
      art.drawFloor(c, look.floors.corridor, 8, y, 80, h, { seed: 8 })
      art.drawFloor(c, 'carpet', 96, y + 30, 376, h - 30, { seed, tint: look.carpet?.[0] ?? style.carpet, tint2: look.carpet?.[1] ?? style.carpet2 })
      art.drawWallFace(c, 96, y, 376, style.wall)
      art.drawWallTop(c, 92, y, 4, h - 30, style.wall)
      art.drawSouthWall(c, 96, y + h - 8, 376, style.wall)
      furniture(c, 'elevator', 48, y + 45, undefined, 4)
      furniture(c, 'coffee_machine', 48, y + 86)
      furniture(c, 'light_switch', room.lights.x, room.lights.y, 'on')
      furniture(c, 'plant_tall', 452, y + 44)
      c.textAlign = 'left'; c.fillStyle = palette.ink; c.font = 'bold 11px sans-serif'
      c.fillText(room.room.name.slice(0, 46), 110, y + 16)
    },
    drawStation(c, { x, y, room, resident }) {
      const style = roomStyle(room.seed)
      furniture(c, 'desk', x, y - 10, style.deskVariant)
      furniture(c, 'office_chair', x, y + 3, style.chairVariant)
      if (resident.principal) { c.fillStyle = style.accent; c.fillRect(x - 16, y - 34, 32, 2) }
    },
    drawCommonLive(ctx, { ambient, date }) {
      ctx.textAlign = 'left'; ctx.fillStyle = palette.ink; ctx.font = 'bold 11px sans-serif'
      ctx.fillText(labels.title, 20, 28)
      ctx.font = '10px sans-serif'
      ctx.fillText(`${ambient.phase} · ${date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`, 350, 28)
    },
    drawRoomLive(ctx, room, lit) {
      furniture(ctx, 'light_switch', room.lights.x, room.lights.y, lit ? 'on' : 'off')
    },
  }
}

export const officeTheme: OfficeTheme = createOfficeTheme(OFFICE_LOOK)
