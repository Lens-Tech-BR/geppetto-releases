/**
 * Composição genérica do prédio em Canvas 2D. NADA aqui sabe como é um escritório, uma academia ou um
 * terminal neon: o cenário vem do tema (`themes/types.ts`). Este módulo só orquestra: fundo estático em
 * cache (uma vez por snapshot + tema), partes vivas do tema, luz, personagens e as marcas de estado.
 */
import * as art from '../../vendor/habblaud/client/src/art'
import { ambientAt, rgbCss, type Rgb } from '../../vendor/habblaud/client/src/world/render/daylight'
import type { Building, Floor } from './world'
import type { OfficeSimulation } from './simulation'
import type { LiveFrame, OfficeTheme, RoomScene, ThemeLighting } from './themes/types'

function sprite(ctx: CanvasRenderingContext2D, s: art.Sprite, x: number, y: number) {
  ctx.drawImage(s.canvas, Math.round(x - s.ax), Math.round(y - s.ay))
}
const scenes = new WeakMap<Floor, RoomScene>()
/** Cena de uma sala (o `Floor` + semente e largura), criada uma vez por layout. */
function roomScene(floor: Floor, width: number): RoomScene {
  let scene = scenes.get(floor)
  if (!scene) { scene = { ...floor, width, seed: art.hash32(floor.room.id) }; scenes.set(floor, scene) }
  return scene
}
/** Static surfaces are rendered once per snapshot and theme, never once per animation frame. */
export function buildingBackground(building: Building, theme: OfficeTheme): HTMLCanvasElement {
  const canvas = document.createElement('canvas')
  canvas.width = building.width; canvas.height = building.height
  const c = canvas.getContext('2d')!
  c.imageSmoothingEnabled = false
  c.fillStyle = theme.palette.backdrop; c.fillRect(0, 0, canvas.width, canvas.height)
  theme.drawCommon(c, { width: building.width, height: building.layout.commonHeight })
  for (const floor of building.floors) {
    const room = roomScene(floor, building.width)
    theme.drawRoom(c, room)
    let index = 0
    for (const [id, station] of floor.stations) {
      const resident = floor.room.residents.find(r => r.id === id)
      if (resident) theme.drawStation(c, { x: station.x, y: station.y, room, resident, index })
      index++
    }
  }
  return canvas
}
/** Hora e cor de luz do tema: relógio local ou fixa, com o tom multiplicativo opcional. */
function lightOf(lighting: ThemeLighting, date: Date) {
  const hour = lighting.mode === 'fixed' ? lighting.fixedHour ?? 22.5 : date.getHours() + date.getMinutes() / 60
  const ambient = ambientAt(hour), tint = lighting.tint
  const inside: Rgb = tint ? [ambient.inside[0] * tint[0] / 255, ambient.inside[1] * tint[1] / 255, ambient.inside[2] * tint[2] / 255] : ambient.inside
  return { ambient, inside }
}
const appearances = new Map<string, art.Appearance>()
export function renderBuilding(ctx: CanvasRenderingContext2D, background: HTMLCanvasElement, building: Building,
  sim: OfficeSimulation, theme: OfficeTheme, time: number, reduced: boolean) {
  ctx.imageSmoothingEnabled = false
  ctx.drawImage(background, 0, 0)
  const date = new Date(), { ambient, inside } = lightOf(theme.lighting, date)
  const frame: LiveFrame = { building, time, reduced, ambient, date }
  const actors = [...sim.actors.values()].sort((a, b) => a.y - b.y)
  // Cada parte viva do tema roda isolada (save/restore): estado de Canvas deixado pelo tema não vaza.
  if (theme.drawCommonLive) { ctx.save(); theme.drawCommonLive(ctx, frame); ctx.restore() }
  if (theme.drawRoomLive) {
    const occupied = new Set(actors.map(a => a.resident.roomId))
    for (const floor of building.floors) {
      ctx.save()
      theme.drawRoomLive(ctx, roomScene(floor, building.width), floor.room.open || occupied.has(floor.room.id), frame)
      ctx.restore()
    }
  }
  ctx.globalCompositeOperation = 'multiply'
  ctx.fillStyle = rgbCss(inside); ctx.fillRect(0, 0, building.width, building.height)
  ctx.globalCompositeOperation = 'source-over'
  const key = (id: string) => `${theme.id}:${id}`
  const ids = new Set(actors.map(a => key(a.resident.id)))
  for (const id of appearances.keys()) if (!ids.has(id)) appearances.delete(id)
  const { palette } = theme
  ctx.textAlign = 'left'
  for (const a of actors) {
    const r = a.resident
    let appearance = appearances.get(key(r.id))
    if (!appearance) {
      appearance = art.appearanceFromSeed(art.hash32(r.id), { sub: !r.principal })
      appearance = theme.dress?.(appearance, { id: r.id, principal: r.principal }) ?? appearance
      appearances.set(key(r.id), appearance)
    }
    sprite(ctx, art.characterSprite({ appearance, pose: a.pose, dir: a.dir, held: a.held,
      frame: reduced ? 0 : Math.floor(time / art.poseFrameDuration(a.pose)) }), a.x, a.y)
    if (r.activity === 'attention') {
      if (reduced || Math.floor(time / 450) % 2 === 0) sprite(ctx, art.iconSprite('alert'), a.x + 12, a.y - 36)
    } else if (r.activity === 'rain') {
      ctx.fillStyle = palette.rainCloud; ctx.fillRect(a.x - 13, a.y - 40, 26, 7)
      ctx.fillStyle = palette.rainDrop
      for (let i = 0; i < 4; i++) ctx.fillRect(a.x - 10 + i * 6, a.y - 31 + (reduced ? 0 : (time / 100 + i) % 6), 1, 4)
    } else if (a.phase === 'deliver') sprite(ctx, art.iconSprite('box'), a.x, a.y - 36)
    else if (r.agent.denied?.length) {
      ctx.fillStyle = palette.bubble; ctx.fillRect(a.x + 8, a.y - 36, 17, 11)
      ctx.fillStyle = palette.bubbleText; ctx.font = '9px sans-serif'; ctx.fillText('…', a.x + 12, a.y - 28)
    }
  }
}
