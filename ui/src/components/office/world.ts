/**
 * Pure Geppetto store → office model. No current-tab filtering, clocks, DOM or network.
 *
 * Só existe sala para sessão EM ANDAMENTO: workspace aberto e CLI do orquestrador vivo
 * (não exited/killed/failed, painel não fechado). Sessão encerrada, do histórico ou com o orquestrador
 * fechado não aparece (nem como sala apagada, nem como jardim): `toWorld` simplesmente não a devolve.
 * A única exceção é a animação curta de saída de uma sessão que fecha com o escritório visível
 * (`RoomTracker`): a sala fica no prédio só até o último personagem sair e depois some de vez.
 */
import type { Agent, Workspace } from '../../types'
import type { ThemeLayout } from './themes/types'

export type Activity = 'type' | 'attention' | 'coffee' | 'wait' | 'leave' | 'rain'
export interface Resident {
  id: string
  roomId: string
  label: string
  agent: Agent
  activity: Activity
  principal: boolean
}
export interface Room {
  id: string
  name: string
  /** Workspace.created_at: ordem estável das salas (a sala em saída mantém o seu lugar). */
  createdAt: number
  /** Sempre true para sala viva; false só na sala "em saída" mantida pelo `RoomTracker`. */
  open: boolean
  principalId: string | null
  residents: Resident[]
}
export function activityOf(a: Agent): Activity {
  if (a.status === 'failed') return 'rain'
  if (a.hidden || ['exited', 'killed'].includes(a.status)) return 'leave'
  if (a.status === 'blocked') return 'leave'
  if (a.attention || a.needs_user) return 'attention'
  if (a.status === 'running' || a.status === 'starting') return 'type'
  if (a.status === 'idle') return 'coffee'
  return 'wait'
}
export function residentLabel(a: Agent): string {
  return a.profile_label?.trim() || (a.model || a.usage?.model || a.provider_id)
    .replace(/^(claude-|gemini-|models\/)/, '').replace(/-20\d{6}$/, '') || a.name
}
/** CLI do orquestrador de pé: papel certo, painel aberto e fora de exited/killed/failed. */
export function isLiveOrchestrator(a: Agent | undefined): a is Agent {
  return !!a && a.role === 'orchestrator' && !a.hidden && !['exited', 'killed', 'failed'].includes(a.status)
}
export function toWorld(workspaces: Record<string, Workspace>, agents: Record<string, Agent>): Room[] {
  const byRoom = new Map<string, Resident[]>()
  for (const agent of Object.values(agents)) {
    const resident: Resident = { id: agent.id, roomId: agent.workspace_id, agent,
      label: residentLabel(agent), activity: activityOf(agent), principal: agent.role === 'orchestrator' }
    const list = byRoom.get(agent.workspace_id) ?? []
    list.push(resident)
    byRoom.set(agent.workspace_id, list)
  }
  const rooms: Room[] = []
  for (const w of Object.values(workspaces)) {
    if (!w.open) continue
    const residents = byRoom.get(w.id) ?? []
    const orchestrator = (w.orchestrator_id ? agents[w.orchestrator_id] : undefined)
      ?? residents.find(r => r.principal)?.agent
    if (!isLiveOrchestrator(orchestrator) || orchestrator.workspace_id !== w.id) continue
    rooms.push({
      id: w.id, name: w.name || w.slug, createdAt: w.created_at, open: true, principalId: orchestrator.id,
      residents: residents.sort((a, b) => Number(b.principal) - Number(a.principal) || a.agent.created_at - b.agent.created_at || a.id.localeCompare(b.id)),
    })
  }
  return rooms.sort(byCreation)
}
const byCreation = (a: Room, b: Room) => a.createdAt - b.createdAt || a.id.localeCompare(b.id)
export const isPresent = (r: Resident) => r.activity !== 'leave' && r.activity !== 'rain'

export interface Point { x: number; y: number }
export interface Floor {
  room: Room
  y: number
  h: number
  /** Âncora do personagem em cada estação (só quem está presente), na ordem de `room.residents`. */
  stations: Map<string, Point>
  /** Entrada/saída da sala (elevador, catraca…): de onde chegam e para onde vão ao sair. */
  door: Point
  /** Interruptor: o orquestrador vai até ele para apagar a luz quando a sessão fecha. */
  lights: Point
  /** Destinos de pausa (café, bebedouro…); cada agente usa um, escolhido por `created_at`. */
  breaks: Point[]
  /** Posição da estação do orquestrador, usada quando ele não está presente. */
  home: Point
}
export interface Building { width: number; height: number; floors: Floor[]; layout: ThemeLayout }
/** Rooms grow with their population; no cap or invisible overflow agents. */
export function layoutBuilding(rooms: Room[], layout: ThemeLayout): Building {
  let y = layout.commonHeight
  const floors = rooms.map((room): Floor => {
    const occupants = room.residents.filter(isPresent)
    const h = layout.roomHeight(occupants.length)
    const floor: Floor = {
      room, y, h,
      stations: new Map(occupants.map((r, i) => [r.id, layout.station(i, y, h)])),
      door: layout.door(y, h), lights: layout.lights(y, h), breaks: layout.breaks(y, h), home: layout.station(0, y, h),
    }
    y += h + layout.roomGap
    return floor
  })
  return { width: layout.width, height: y + layout.bottomPad, floors, layout }
}
/** Chave da superfície estática: o fundo só é redesenhado quando muda o snapshot do prédio ou o tema. */
export function snapshotKey(building: Building, themeId: string): string {
  return JSON.stringify([themeId, building.width, building.height,
    building.floors.map(f => [f.room.id, f.room.name, f.room.open, f.y, f.h, [...f.stations]])])
}

/** Quanto tempo, no máximo, uma sala em saída fica no prédio (rede de segurança). */
export const CLOSING_MAX_MS = 20_000
const ghostOf = (room: Room): Room => ({ ...room, open: false,
  residents: room.residents.map(r => ({ ...r, activity: 'leave' as const })) })
/**
 * Mantém por pouco tempo a sala de uma sessão que acabou de fechar, só para tocar a saída curta
 * (todos ao elevador, o orquestrador apaga a luz). Sem animação possível (escritório oculto, pausado,
 * movimento reduzido ou ninguém na sala) a sala some na hora; ao fim da animação, some de vez.
 */
export class RoomTracker {
  private previous = new Map<string, Room>()
  private closing = new Map<string, { room: Room; since: number }>()
  private revision = 0
  private cache: { next: Room[]; revision: number; view: Room[] } | null = null
  /**
   * Salas a exibir para este snapshot (vivas + em saída). Idempotente para o mesmo `next` e com
   * resultado estável (mesma referência) enquanto nada muda, para não refazer o layout à toa.
   */
  update(next: Room[], animate: boolean, occupied: (roomId: string) => boolean, now = Date.now()): Room[] {
    const live = new Set(next.map(r => r.id))
    if (!animate) this.clear()
    else for (const [id, room] of this.previous) {
      if (!live.has(id) && !this.closing.has(id) && occupied(id)) { this.closing.set(id, { room: ghostOf(room), since: now }); this.revision++ }
    }
    for (const id of live) if (this.closing.delete(id)) this.revision++
    this.previous = new Map(next.map(r => [r.id, r]))
    return this.view(next)
  }
  private clear() {
    if (this.closing.size) this.revision++
    this.closing.clear()
  }
  private view(next: Room[]): Room[] {
    if (!this.closing.size) return next
    if (this.cache?.next === next && this.cache.revision === this.revision) return this.cache.view
    const view = [...next, ...[...this.closing.values()].map(c => c.room)].sort(byCreation)
    this.cache = { next, revision: this.revision, view }
    return view
  }
  /** Tira as salas cuja saída terminou. Devolve true se alguma saiu (o chamador recalcula o prédio). */
  prune(occupied: (roomId: string) => boolean, now = Date.now()): boolean {
    let changed = false
    for (const [id, c] of this.closing) {
      if (occupied(id) && now - c.since <= CLOSING_MAX_MS) continue
      this.closing.delete(id)
      changed = true
    }
    if (changed) this.revision++
    return changed
  }
  get size() { return this.closing.size }
}
