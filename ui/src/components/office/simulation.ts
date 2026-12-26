/**
 * Deterministic lifecycle, driven by elapsed visible time. Comum a todos os temas: o tema só diz ONDE
 * ficam a porta, as estações, o interruptor e as pausas e QUAL pose usar (`building.layout`).
 */
import { isPresent, type Building, type Point, type Resident } from './world'
import type { Pose, HeldItem, Dir } from '../../vendor/habblaud/client/src/art/api'
import type { PoseSpec, ThemeLayout } from './themes/types'
export interface Actor extends Point {
  resident: Resident
  phase: 'arrive' | 'settle' | 'deliver' | 'lights' | 'leave'
  target: Point
  door: Point
  desk: Point
  delivery: Point
  /** Ponto de pausa (café/bebedouro) deste agente na sala. */
  rest: Point
  elapsed: number
  pose: Pose
  dir: Dir
  held: HeldItem
  route: Point[]
  delivered: boolean
}
/** Ponto de pausa estável por agente (`created_at` pode ser fracionário ou ausente). */
const restFor = (breaks: Point[], createdAt: number, fallback: Point): Point =>
  breaks.length ? breaks[Math.abs(Math.floor(createdAt || 0)) % breaks.length] : fallback
export class OfficeSimulation {
  actors = new Map<string, Actor>()
  private seen = new Map<string, string>()
  private roomY = new Map<string, number>()
  private layout: ThemeLayout | null = null
  private initialized = false
  /** Há alguém desta sala ainda em cena (chegando, trabalhando, apagando a luz ou saindo)? */
  hasRoom(roomId: string): boolean {
    for (const a of this.actors.values()) if (a.resident.roomId === roomId) return true
    return false
  }
  sync(building: Building, reduced: boolean) {
    this.layout = building.layout
    const { deliveryOffset } = building.layout
    /** Onde o executor para ao entregar: ao lado da estação do orquestrador. */
    const spot = (a: Actor): Point => ({ x: a.delivery.x + deliveryOffset.x, y: a.delivery.y + deliveryOffset.y })
    const found = new Set<string>(), rooms = new Set<string>()
    for (const floor of building.floors) {
      rooms.add(floor.room.id)
      // Uma sala acima fechou: o prédio encolheu e esta sala subiu. Quem está nela sobe junto.
      const dy = floor.y - (this.roomY.get(floor.room.id) ?? floor.y)
      this.roomY.set(floor.room.id, floor.y)
      if (dy) this.shift(floor.room.id, dy)
      for (const r of floor.room.residents) {
        found.add(r.id)
        const key = `${floor.room.open}:${r.activity}`
        const old = this.seen.get(r.id)
        this.seen.set(r.id, key)
        const live = floor.room.open && isPresent(r)
        let a = this.actors.get(r.id)
        if (!a && live) {
          const desk = floor.stations.get(r.id)!
          const door = { ...floor.door }
          a = { ...door, resident: r, phase: this.initialized && !reduced ? 'arrive' : 'settle',
            target: desk, desk, door, delivery: desk, rest: restFor(floor.breaks, r.agent.created_at, door),
            elapsed: 0, pose: 'stand', dir: 'down', held: 'none', route: [], delivered: false }
          this.actors.set(r.id, a)
          if (a.phase === 'arrive') this.route(a, desk)
          else Object.assign(a, desk)
        }
        if (!a) continue // Historical exits must never replay on mount/reconnect.
        a.resident = r
        a.door = { ...floor.door }
        a.desk = floor.stations.get(r.id) ?? a.desk
        a.rest = restFor(floor.breaks, r.agent.created_at, a.door)
        a.delivery = floor.stations.get(floor.room.principalId ?? '') ?? floor.home
        if (!live && old !== key) {
          a.phase = !floor.room.open && r.principal ? 'lights' : r.activity === 'rain' || r.principal || !floor.room.open || a.delivered ? 'leave' : 'deliver'
          a.elapsed = 0
          this.route(a, a.phase === 'lights' ? floor.lights : a.phase === 'deliver' ? spot(a) : a.door)
        } else if (live && old !== key && old !== undefined) {
          if (r.activity === 'type') a.delivered = false
          a.phase = r.activity === 'coffee' && !r.principal ? 'deliver' : 'settle'
          a.elapsed = 0
          if (a.phase === 'deliver') this.route(a, spot(a))
          else this.route(a, a.desk)
        }
        if (reduced) {
          if (!live) { this.actors.delete(r.id); continue }
          a.phase = 'settle'; a.route = []; Object.assign(a, a.desk)
        } else if (a.phase === 'settle' && a.resident.activity !== 'coffee' && (a.target.x !== a.desk.x || a.target.y !== a.desk.y)) this.route(a, a.desk)
      }
    }
    for (const id of this.actors.keys()) if (!found.has(id)) this.actors.delete(id)
    for (const id of this.seen.keys()) if (!found.has(id)) this.seen.delete(id)
    for (const id of this.roomY.keys()) if (!rooms.has(id)) this.roomY.delete(id)
    this.initialized = true
  }
  /** Move, em Y, quem está na sala (posição, destino e rota em andamento). */
  private shift(roomId: string, dy: number) {
    for (const a of this.actors.values()) {
      if (a.resident.roomId !== roomId) continue
      a.y += dy
      a.target = { x: a.target.x, y: a.target.y + dy }
      a.route = a.route.map(p => ({ x: p.x, y: p.y + dy }))
    }
  }
  private route(a: Actor, target: Point) {
    // Aisle below the stations and the corridor keep walks out of furniture.
    const aisle = Math.min(Math.max(a.y, target.y) + (this.layout?.aisleBelow ?? 20), a.door.y)
    a.target = target
    a.route = [{ x: a.x, y: aisle }, { x: target.x, y: aisle }, target]
  }
  private apply(a: Actor, spec: PoseSpec) {
    a.pose = spec.pose; a.dir = spec.dir
    if (spec.held) a.held = spec.held
  }
  step(dt: number, time: number, reduced: boolean) {
    const poses = this.layout?.poses
    if (!poses) return
    for (const [id, a] of this.actors) {
      a.elapsed += dt
      a.held = a.phase === 'deliver' ? 'box' : 'none'
      if (a.route.length && !reduced) {
        const p = a.route[0], dx = p.x - a.x, dy = p.y - a.y, distance = Math.hypot(dx, dy)
        const step = dt * 65
        if (distance <= step) { a.x = p.x; a.y = p.y; a.route.shift() }
        else { a.x += dx / distance * step; a.y += dy / distance * step }
        a.pose = 'walk'; a.dir = Math.abs(dx) > Math.abs(dy) ? dx > 0 ? 'right' : 'left' : dy > 0 ? 'down' : 'up'
        a.elapsed = 0
        continue
      }
      if (a.phase === 'lights') {
        this.apply(a, poses.lights)
        if (![...this.actors.values()].some(other => other !== a && other.resident.roomId === a.resident.roomId)) {
          a.phase = 'leave'; this.route(a, a.door)
        }
        continue
      }
      if (a.phase === 'leave') { this.actors.delete(id); continue }
      if (a.phase === 'arrive') a.phase = 'settle'
      if (a.phase === 'deliver') {
        a.pose = poses.deliver.pose; a.dir = poses.deliver.dir
        if (a.elapsed > 1.5) {
          a.delivered = true
          const live = isPresent(a.resident)
          a.phase = live ? 'settle' : 'leave'; a.elapsed = 0
          this.route(a, live ? a.rest : a.door)
        }
        continue
      }
      const activity = a.resident.activity
      const spec = activity === 'type' ? poses.work : activity === 'attention' ? poses.attention : activity === 'coffee' ? poses.rest : poses.idle
      this.apply(a, spec)
      if (activity === 'coffee' && !reduced && Math.floor(time / 6000 + a.resident.agent.created_at) % 2) a.pose = poses.restChat
    }
  }
}
