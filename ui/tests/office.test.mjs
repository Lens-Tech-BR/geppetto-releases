// Native Node runner; TypeScript is already a dev dependency. No Vitest/runtime dependency.
import { readFile } from 'node:fs/promises'
import assert from 'node:assert/strict'
import { test } from 'node:test'
import ts from 'typescript'
const moduleUrl = async (file, imports = {}) => {
  let js = ts.transpileModule(await readFile(new URL(file, import.meta.url), 'utf8'), { compilerOptions: { target: ts.ScriptTarget.ES2023, module: ts.ModuleKind.ESNext } }).outputText
  for (const [name, url] of Object.entries(imports)) js = js.replaceAll(`'${name}'`, `'${url}'`)
  return `data:text/javascript;base64,${Buffer.from(js).toString('base64')}`
}
const inlineUrl = source => `data:text/javascript;base64,${Buffer.from(source).toString('base64')}`
const worldUrl = await moduleUrl('../src/components/office/world.ts')
const { activityOf, residentLabel, toWorld, layoutBuilding, snapshotKey, RoomTracker, CLOSING_MAX_MS, isLiveOrchestrator } = await import(worldUrl)
const { OfficeSimulation } = await import(await moduleUrl('../src/components/office/simulation.ts', { './world': worldUrl }))
const { OFFICE_LAYOUT } = await import(await moduleUrl('../src/components/office/themes/office-layout.ts'))
const idsUrl = await moduleUrl('../src/components/office/themes/ids.ts')
const { THEME_IDS, DEFAULT_THEME_ID, isThemeId, normalizeThemeId } = await import(idsUrl)

const agent = (id, patch = {}) => ({ id, workspace_id: 'a', role: 'executor', status: 'running', model: 'claude-sonnet-4', provider_id: 'claude', created_at: 1, hidden: false, usage: {}, ...patch })
const orchestrator = (patch = {}) => agent('o', { role: 'orchestrator', ...patch })
const workspaces = { a: { id: 'a', name: 'A', open: true, orchestrator_id: 'o', created_at: 1 }, b: { id: 'b', name: 'B', open: true, orchestrator_id: 'p', created_at: 2 } }
const roomsOf = (agents, ws = workspaces) => toWorld(ws, Object.fromEntries(agents.map(a => [a.id, a])))
const building = (agents, ws = workspaces, layout = OFFICE_LAYOUT) => layoutBuilding(roomsOf(agents, ws), layout)
/** Sessão A em andamento: orquestrador vivo + os agentes dados. */
const live = (...others) => [orchestrator(), ...others]
const advance = (sim, seconds) => { for (let t = 0; t < seconds; t += .04) sim.step(.04, t * 1000, false) }

// ---------------------------------------------------------------------------------------- filtro de sessões
test('sessão aberta com o orquestrador vivo aparece como sala', () => {
  const rooms = roomsOf(live(agent('x')))
  assert.deepEqual(rooms.map(r => [r.id, r.open, r.principalId]), [['a', true, 'o']])
  assert.deepEqual(rooms[0].residents.map(r => r.id), ['o', 'x'])
  for (const status of ['running', 'starting', 'idle', 'waiting', 'queued']) {
    assert.equal(roomsOf([orchestrator({ status })]).length, 1, status)
  }
})
test('sessão encerrada, do histórico ou com o orquestrador fechado NÃO aparece', () => {
  const agents = live(agent('x'))
  // workspace encerrado (open: false), ainda com agentes no store: do histórico
  assert.deepEqual(roomsOf(agents, { a: { ...workspaces.a, open: false } }), [])
  // orquestrador com o CLI fechado
  for (const status of ['exited', 'killed', 'failed']) assert.deepEqual(roomsOf([orchestrator({ status }), agent('x')]), [], status)
  assert.deepEqual(roomsOf([orchestrator({ hidden: true }), agent('x')]), [])
  // sem orquestrador no store
  assert.deepEqual(roomsOf([agent('x')]), [])
  assert.deepEqual(roomsOf([]), [])
  // só as vivas entre várias
  const rooms = roomsOf([orchestrator(), agent('p', { role: 'orchestrator', workspace_id: 'b', status: 'exited' })])
  assert.deepEqual(rooms.map(r => r.id), ['a'])
  assert.equal(isLiveOrchestrator(undefined), false)
  assert.equal(isLiveOrchestrator(agent('x')), false) // executor não vale
})
test('orquestrador vivo é achado mesmo sem orchestrator_id; o de outra sessão não vale', () => {
  assert.equal(roomsOf(live(), { a: { ...workspaces.a, orchestrator_id: null } }).length, 1)
  assert.deepEqual(roomsOf([agent('o', { role: 'orchestrator', workspace_id: 'b' })], { a: workspaces.a }), [])
})
test('ordem das salas é a de criação, independente da ordem de entrada', () => {
  const rooms = roomsOf([orchestrator(), agent('p', { role: 'orchestrator', workspace_id: 'b' })], { b: workspaces.b, a: workspaces.a })
  assert.deepEqual(rooms.map(r => r.id), ['a', 'b'])
})
test('sem jardins: sem sessões o prédio é só o lobby; ao sair uma sala o prédio encolhe', () => {
  const empty = building([])
  assert.equal(empty.floors.length, 0)
  assert.equal(empty.height, OFFICE_LAYOUT.commonHeight + OFFICE_LAYOUT.bottomPad)
  const two = building([orchestrator(), agent('p', { role: 'orchestrator', workspace_id: 'b' })])
  const one = building([orchestrator(), agent('p', { role: 'orchestrator', workspace_id: 'b', status: 'exited' })])
  assert.equal(two.floors.length, 2)
  assert.equal(one.floors.length, 1)
  assert.ok(one.height < two.height)
  assert.equal(one.height, one.floors[0].y + one.floors[0].h + OFFICE_LAYOUT.roomGap + OFFICE_LAYOUT.bottomPad)
  // nenhuma sala sem estação/gente: toda sala do prédio tem o orquestrador vivo na estação 0
  for (const floor of two.floors) assert.ok(floor.stations.has(floor.room.principalId))
})

// ---------------------------------------------------------------------------------------- atividades e rótulos
test('attention overrides running/idle; exits override stale attention; failure has rain', () => {
  for (const status of ['running', 'starting', 'idle']) assert.equal(activityOf(agent('x', { status, attention: true })), 'attention')
  assert.equal(activityOf(agent('x', { needs_user: true, attention_kind: 'trust' })), 'attention')
  assert.equal(activityOf(agent('x', { status: 'exited', attention: true })), 'leave')
  assert.equal(activityOf(agent('x', { status: 'failed' })), 'rain')
  for (const status of ['waiting', 'queued']) assert.equal(activityOf(agent('x', { status })), 'wait')
  assert.equal(activityOf(agent('x', { denied: [{}] })), 'type')
})
test('profile label optional and model fallback stable', () => {
  assert.equal(residentLabel(agent('x', { profile_label: '  Executor econômico  ' })), 'Executor econômico')
  assert.equal(residentLabel(agent('x')), 'sonnet-4')
})
test('rooms grow to fit every live agent; hidden/historical agents do not consume desks', () => {
  const agents = Array.from({ length: 30 }, (_, i) => agent(String(i)))
  const b = building(live(...agents, agent('hidden', { hidden: true }), agent('old', { status: 'exited' })))
  assert.equal(b.floors[0].stations.size, 31) // 30 + orquestrador
  for (const p of b.floors[0].stations.values()) assert.ok(p.y < b.floors[0].y + b.floors[0].h)
  // O orquestrador é sempre a estação 0.
  assert.deepEqual(b.floors[0].stations.get('o'), OFFICE_LAYOUT.station(0, b.floors[0].y, b.floors[0].h))
})

// ---------------------------------------------------------------------------------------- simulação
test('initial actors start at desks; historical exits never replay', () => {
  const sim = new OfficeSimulation(), b = building(live(agent('old', { status: 'exited' })))
  sim.sync(b, false)
  assert.equal(sim.actors.size, 1)
  assert.equal(sim.actors.get('o').x, b.floors[0].stations.get('o').x)
})
test('new executor arrives via elevator, then types', () => {
  const sim = new OfficeSimulation(); sim.sync(building(live()), false)
  sim.sync(building(live(agent('x'))), false)
  assert.equal(sim.actors.get('x').phase, 'arrive')
  assert.equal(sim.actors.get('x').x, 48)
  advance(sim, 15)
  assert.equal(sim.actors.get('x').pose, 'type')
})
test('completion delivers to principal, then goes to coffee; terminal exit leaves', () => {
  const sim = new OfficeSimulation(), x = agent('x')
  sim.sync(building(live(x)), false)
  sim.sync(building(live({ ...x, status: 'idle' })), false)
  assert.equal(sim.actors.get('x').phase, 'deliver')
  assert.equal(sim.actors.get('x').delivery.x, sim.actors.get('o').desk.x)
  assert.equal(sim.actors.get('x').target.x, sim.actors.get('o').desk.x + OFFICE_LAYOUT.deliveryOffset.x)
  advance(sim, 20)
  assert.equal(sim.actors.get('x').held, 'coffee')
  const rest = building(live({ ...x, status: 'idle' })).floors[0].breaks
  assert.ok(rest.some(p => p.x === sim.actors.get('x').x && p.y === sim.actors.get('x').y))
  sim.sync(building(live({ ...x, status: 'exited' })), false)
  advance(sim, 30)
  assert.equal(sim.actors.has('x'), false)
})
test('o tema decide as poses e os destinos; a simulação só os segue', () => {
  const layout = { ...OFFICE_LAYOUT,
    breaks: (y, h) => [{ x: 400, y: y + h - 30 }],
    poses: { ...OFFICE_LAYOUT.poses, work: { pose: 'run', dir: 'up' }, rest: { pose: 'drink', dir: 'down', held: 'water' } } }
  const sim = new OfficeSimulation(), x = agent('x')
  sim.sync(building(live(x), workspaces, layout), false)
  advance(sim, 1)
  assert.equal(sim.actors.get('x').pose, 'run')
  sim.sync(building(live({ ...x, status: 'idle' }), workspaces, layout), false)
  advance(sim, 20)
  const a = sim.actors.get('x'), floor = building(live(x), workspaces, layout).floors[0]
  assert.equal(a.held, 'water')
  assert.deepEqual([a.x, a.y], [400, floor.y + floor.h - 30])
})
test('closing room drains residents; reduced motion immediately reflects final snapshot', () => {
  const sim = new OfficeSimulation(), agents = live(agent('x')), closed = { a: { ...workspaces.a, open: false } }
  sim.sync(building(agents), false)
  // Sessão encerrada: nenhuma sala. Sem o `RoomTracker` o ator some na hora (sem animação).
  sim.sync(building(agents, closed), false)
  assert.equal(sim.actors.size, 0)
  sim.sync(building(agents), true); sim.step(0, 0, true)
  assert.equal(sim.actors.get('o').pose, 'type')
  sim.sync(building(agents, closed), true)
  assert.equal(sim.actors.size, 0)
})
test('deleting workspace removes actor and lifecycle memory', () => {
  const sim = new OfficeSimulation(); sim.sync(building(live(agent('x'))), false)
  sim.sync(building([], {}), false)
  assert.equal(sim.actors.size, 0)
})

// ---------------------------------------------------------------------------------------- saída animada
const closedRoom = () => ({ a: { ...workspaces.a, open: false } })
test('sessão ativa que fecha com o escritório visível: todos saem, o orquestrador apaga a luz, e a sala some de vez', () => {
  const tracker = new RoomTracker(), sim = new OfficeSimulation(), agents = live(agent('x'))
  const occupied = id => sim.hasRoom(id)
  const show = (ws, animate = true) => {
    const b = layoutBuilding(tracker.update(roomsOf(agents, ws), animate, occupied), OFFICE_LAYOUT)
    sim.sync(b, false)
    return b
  }
  const before = show(workspaces)
  assert.equal(before.floors.length, 1)
  assert.equal(sim.actors.size, 2)
  // a sessão fecha: a sala fica (em saída, sem estações) só enquanto alguém está nela
  const closing = show(closedRoom())
  assert.equal(closing.floors.length, 1)
  assert.equal(closing.floors[0].room.open, false)
  assert.equal(closing.floors[0].stations.size, 0)
  assert.equal(closing.height, before.height)
  assert.equal(sim.actors.get('o').phase, 'lights')
  assert.equal(sim.actors.get('x').phase, 'leave')
  assert.equal(tracker.prune(occupied), false) // ainda há gente
  advance(sim, 40)
  assert.equal(sim.hasRoom('a'), false)
  assert.equal(tracker.prune(occupied), true) // a saída acabou
  assert.equal(tracker.size, 0)
  const after = show(closedRoom())
  assert.equal(after.floors.length, 0) // some de vez: sem jardim, sem sala apagada
  assert.equal(after.height, OFFICE_LAYOUT.commonHeight + OFFICE_LAYOUT.bottomPad)
  assert.equal(sim.actors.size, 0)
})
test('sem animação (oculto/pausado/movimento reduzido) ou sala vazia, a sala sai na hora', () => {
  const tracker = new RoomTracker(), agents = live(agent('x'))
  const open = roomsOf(agents)
  tracker.update(open, true, () => true)
  assert.equal(tracker.update([], false, () => true).length, 0)
  assert.equal(tracker.size, 0)
  tracker.update(open, true, () => true)
  assert.equal(tracker.update([], true, () => false).length, 0) // ninguém na sala: nada a animar
  tracker.update(open, true, () => true)
  const view = tracker.update([], true, () => true)
  assert.equal(view.length, 1)
  assert.equal(tracker.update([], false, () => true).length, 0) // perder a visibilidade descarta a saída
})
test('saída em andamento tem prazo; reabrir a sessão cancela a saída; resultado é estável', () => {
  const tracker = new RoomTracker(), open = roomsOf(live(agent('x'))), none = [] // `rooms` do app é memoizado: mesma referência
  tracker.update(open, true, () => true, 1000)
  const view = tracker.update(none, true, () => true, 1000)
  assert.equal(tracker.update(none, true, () => true, 1100), view) // mesma referência: sem relayout
  assert.equal(tracker.prune(() => true, 1000 + CLOSING_MAX_MS), false)
  assert.equal(tracker.prune(() => true, 1001 + CLOSING_MAX_MS), true)
  assert.equal(tracker.update(none, true, () => true).length, 0)
  tracker.update(open, true, () => true)
  tracker.update(none, true, () => true)
  assert.equal(tracker.update(open, true, () => true).length, 1)
  assert.equal(tracker.size, 0)
})
test('a sala em saída mantém seu lugar entre as outras', () => {
  const agents = [orchestrator(), agent('p', { role: 'orchestrator', workspace_id: 'b' })]
  const tracker = new RoomTracker()
  tracker.update(roomsOf(agents), true, () => true)
  const view = tracker.update(roomsOf(agents, { b: workspaces.b }), true, () => true)
  assert.deepEqual(view.map(r => [r.id, r.open]), [['a', false], ['b', true]])
})
test('quando uma sala acima fecha, quem está na de baixo sobe junto com a sala', () => {
  const sim = new OfficeSimulation()
  const agents = [orchestrator(), agent('p', { role: 'orchestrator', workspace_id: 'b' })]
  const both = building(agents)
  sim.sync(both, false)
  const before = sim.actors.get('p')
  assert.equal(before.y, both.floors[1].stations.get('p').y)
  const alone = building(agents, { b: workspaces.b })
  sim.sync(alone, false)
  assert.equal(alone.floors[0].y, both.floors[0].y)
  assert.ok(alone.floors[0].y < both.floors[1].y)
  assert.equal(sim.actors.get('p').y, alone.floors[0].stations.get('p').y)
  assert.equal(sim.actors.get('o'), undefined)
})

// ---------------------------------------------------------------------------------------- cache e temas
test('a superfície estática é refeita só com outro snapshot ou outro tema', () => {
  const b = building(live(agent('x')))
  assert.equal(snapshotKey(b, 'office'), snapshotKey(building(live(agent('x'))), 'office'))
  assert.notEqual(snapshotKey(b, 'office'), snapshotKey(b, 'gym'))
  assert.notEqual(snapshotKey(b, 'office'), snapshotKey(building(live(agent('x'), agent('y'))), 'office'))
  assert.notEqual(snapshotKey(b, 'office'), snapshotKey(building([]), 'office'))
  // trocar só o estado de um agente (digitando → café) não muda as superfícies: nada a redesenhar
  assert.equal(snapshotKey(b, 'office'), snapshotKey(building(live(agent('x', { status: 'idle' }))), 'office'))
})
test('ids dos temas: office, cyberpunk e gym existem; valor desconhecido cai em office', () => {
  assert.deepEqual([...THEME_IDS], ['office', 'cyberpunk', 'gym'])
  assert.equal(DEFAULT_THEME_ID, 'office')
  for (const id of THEME_IDS) { assert.equal(isThemeId(id), true); assert.equal(normalizeThemeId(id), id) }
  for (const bad of [undefined, null, '', ' ', 'vaporwave', 'Office!', 3, {}, ['gym']]) assert.equal(normalizeThemeId(bad), 'office')
  assert.equal(normalizeThemeId('  GYM '), 'gym')
})
test('registro: os 3 temas, na ordem dos ids; getTheme(desconhecido) é o escritório', async () => {
  // Os temas reais desenham em Canvas (arte Habblaud); aqui o registro roda com módulos de tema simulados.
  const theme = id => inlineUrl(`export const ${id}Theme = { id: '${id}', name: '${id}', layout: { width: 1 } }`)
  const registry = await import(await moduleUrl('../src/components/office/themes/index.ts', {
    './ids': idsUrl, './office': theme('office'), './cyberpunk': theme('cyberpunk'), './gym': theme('gym'),
  }))
  assert.deepEqual(Object.keys(registry.THEMES), ['office', 'cyberpunk', 'gym'])
  assert.deepEqual(registry.THEME_LIST.map(t => t.id), [...THEME_IDS])
  for (const [id, t] of Object.entries(registry.THEMES)) assert.equal(t.id, id)
  for (const id of THEME_IDS) assert.equal(registry.getTheme(id).id, id)
  for (const bad of [undefined, null, 'x', 7, '']) assert.equal(registry.getTheme(bad).id, 'office')
})

test('layout gym: estações dentro da sala, sem sobreposição para 1 a 12 agentes, porta/interruptor/pausa nos limites', async () => {
  const { GYM_LAYOUT, gymTheme } = await import(await moduleUrl('../src/components/office/themes/gym.ts', {
    '../../../vendor/habblaud/client/src/art': inlineUrl('export const hash32 = () => 0; export const drawFloor = () => {}; export const drawWallFace = () => {}; export const drawWallTop = () => {}; export const drawSouthWall = () => {}; export const furnitureSprites = () => ({ base: { canvas: null, ax: 0, ay: 0 } });'),
  }))
  assert.equal(gymTheme.id, 'gym')
  assert.equal(GYM_LAYOUT.poses.work.pose, 'run')
  assert.equal(GYM_LAYOUT.poses.rest.held, 'water')
  for (let n = 1; n <= 12; n++) {
    const others = Array.from({ length: n - 1 }, (_, i) => agent(`g${i}`))
    const floor = building(live(...others), workspaces, GYM_LAYOUT).floors[0]
    const pts = [...floor.stations.values()]
    assert.equal(pts.length, n)
    for (const p of pts) {
      assert.ok(p.x > 96 && p.x < GYM_LAYOUT.width, `station x=${p.x} out of room for n=${n}`)
      assert.ok(p.y >= floor.y + 40 && p.y < floor.y + floor.h, `station y=${p.y} out of room for n=${n}`)
    }
    for (let i = 0; i < pts.length; i++) {
      for (let j = i + 1; j < pts.length; j++) {
        const dx = Math.abs(pts[i].x - pts[j].x)
        const dy = Math.abs(pts[i].y - pts[j].y)
        assert.ok(dx >= 36 || dy >= 36, `overlap between ${i} and ${j} for n=${n}: dx=${dx}, dy=${dy}`)
      }
    }
    for (const pt of [floor.door, floor.lights, ...floor.breaks]) {
      assert.ok(pt.x >= 0 && pt.x < GYM_LAYOUT.width, `point x=${pt.x} out of width`)
      assert.ok(pt.y >= floor.y && pt.y < floor.y + floor.h, `point y=${pt.y} out of room`)
    }
    assert.ok(floor.breaks.length >= 1)
  }
})
// ---------------------------------------------------------------------------------------- tema Cyberpunk (layout puro)
const cyber = await import(await moduleUrl('../src/components/office/themes/cyberpunk-layout.ts'))
const { CYBER_LAYOUT, fixtures, stationBox, STATION_SCREENS, WALL_FACE, ROOM_RIGHT, DIVIDER_RIGHT, BAY_LEFT, DOOR_UP } = cyber
const cyberBuilding = n => building(live(...Array.from({ length: n - 1 }, (_, i) => agent(`x${i}`))), workspaces, CYBER_LAYOUT)
const hit = (a, b) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h
/** Corpo de um personagem em pé (~16×26 px) com os pés em `p`. */
const body = p => ({ x: p.x - 8, y: p.y - 26, w: 16, h: 26 })

test('cyberpunk: de 1 a 30 agentes as estações cabem na sala, sem sobreposição e longe do corredor da porta', () => {
  for (let n = 1; n <= 30; n++) {
    const b = cyberBuilding(n), floor = b.floors[0]
    assert.equal(floor.stations.size, n, `n=${n}`)
    const boxes = [...floor.stations.values()].map(stationBox)
    boxes.forEach((box, i) => {
      assert.ok(box.x >= DIVIDER_RIGHT && box.x + box.w <= ROOM_RIGHT - 4, `x n=${n} i=${i}`)
      assert.ok(box.y >= floor.y + WALL_FACE, `topo n=${n} i=${i}`)
      assert.ok(box.y + box.h + 8 <= floor.door.y, `corredor da porta livre n=${n} i=${i}`) // 8 px de folga até onde o agente anda
      assert.ok(box.y + box.h <= floor.y + floor.h, `base n=${n} i=${i}`)
      for (let j = i + 1; j < boxes.length; j++) assert.ok(!hit(box, boxes[j]), `sobreposição n=${n} ${i}×${j}`)
      for (const s of STATION_SCREENS) { // telas dentro da caixa da estação
        const p = [...floor.stations.values()][i], r = { x: p.x + s.x, y: p.y + s.y, w: s.w, h: s.h }
        assert.ok(r.x >= box.x && r.y >= box.y && r.x + r.w <= box.x + box.w && r.y + r.h <= box.y + box.h, `tela n=${n} i=${i}`)
      }
    })
    // o orquestrador é a estação 0 e a sala cresce monotonicamente
    assert.deepEqual(floor.stations.get('o'), CYBER_LAYOUT.station(0, floor.y, floor.h))
    if (n > 1) assert.ok(CYBER_LAYOUT.roomHeight(n) >= CYBER_LAYOUT.roomHeight(n - 1))
  }
})
test('cyberpunk: fileiras escalonadas deixam raias livres para andar (até 2 fileiras)', () => {
  for (let n = 2; n <= 10; n++) {
    const floor = cyberBuilding(n).floors[0], pts = [...floor.stations.values()]
    pts.forEach((p, i) => {
      // raia do agente: da estação até o corredor da porta, 16 px de largura
      const lane = { x: p.x - 8, y: p.y, w: 16, h: floor.door.y - p.y }
      pts.forEach((q, j) => { if (i !== j) assert.ok(!hit(lane, stationBox(q)), `n=${n}: raia de ${i} cruza a estação ${j}`) })
    })
  }
})
test('cyberpunk: porta, interruptor e pausas ficam em chão livre dentro da sala', () => {
  for (const n of [1, 3, 5, 6, 11, 12, 30]) {
    const floor = cyberBuilding(n).floors[0], { y, h } = floor, fx = fixtures(y, h)
    const fixed = Object.entries(fx), boxes = [...floor.stations.values()].map(stationBox)
    const inside = p => p.x >= BAY_LEFT && p.x <= ROOM_RIGHT - 4 && p.y >= y + WALL_FACE && p.y <= y + h - 8
    const spots = [['porta', floor.door], ['luz', floor.lights], ...floor.breaks.map((p, i) => [`pausa ${i}`, p])]
    assert.ok(floor.breaks.length >= 1)
    for (const [name, p] of spots) {
      assert.ok(inside(p), `${name} dentro da sala (n=${n})`)
      for (const [fname, box] of fixed) assert.ok(!hit({ x: p.x, y: p.y, w: 1, h: 1 }, box), `${name} em cima de ${fname} (n=${n})`)
      for (const box of boxes) assert.ok(!hit({ x: p.x, y: p.y, w: 1, h: 1 }, box), `${name} em cima de uma estação (n=${n})`)
    }
    // pontos distintos e separados
    spots.forEach(([a, p], i) => spots.slice(i + 1).forEach(([b, q]) => assert.ok(Math.hypot(p.x - q.x, p.y - q.y) >= 12, `${a} × ${b} (n=${n})`)))
    // móveis dentro da sala, sem se tocarem nem tocarem estações
    fixed.forEach(([a, box], i) => {
      assert.ok(box.x >= BAY_LEFT && box.x + box.w <= ROOM_RIGHT && box.y >= y && box.y + box.h <= y + h, `${a} dentro da sala (n=${n})`)
      fixed.slice(i + 1).forEach(([b, other]) => assert.ok(!hit(box, other), `${a} × ${b}`))
      boxes.forEach((s, k) => assert.ok(!hit(box, s), `${a} × estação ${k} (n=${n})`))
    })
    // o agente nasce no vão da porta (fora dos batentes) e o corredor y+h-DOOR_UP, da porta até a grade, está livre
    assert.equal(floor.door.y, y + h - DOOR_UP)
    const aisle = { x: floor.door.x - 8, y: floor.door.y - 26, w: ROOM_RIGHT - floor.door.x, h: 26 } // o corpo de quem anda por ele
    for (const [name, box] of fixed) assert.ok(!hit(aisle, box), `corredor × ${name} (n=${n})`)
    boxes.forEach((box, k) => assert.ok(!hit(aisle, box), `corredor × estação ${k} (n=${n})`))
    // do corredor até cada ponto de pausa/luz, a raia vertical está livre
    for (const p of [...floor.breaks, floor.lights]) {
      const lane = { x: p.x - 8, y: p.y, w: 16, h: floor.door.y - p.y }
      for (const [name, box] of fixed) assert.ok(!hit(lane, box), `raia até ${p.x},${p.y} × ${name} (n=${n})`)
    }
  }
})
test('cyberpunk: a simulação nasce no vão da porta, anda pela raia e senta no terminal', () => {
  const sim = new OfficeSimulation(), x = agent('x')
  sim.sync(building(live(), workspaces, CYBER_LAYOUT), false)
  const b = building(live(x), workspaces, CYBER_LAYOUT)
  sim.sync(b, false)
  assert.equal(sim.actors.get('x').x, 26)
  advance(sim, 20)
  const a = sim.actors.get('x'), desk = b.floors[0].stations.get('x')
  assert.deepEqual([a.x, a.y, a.pose], [desk.x, desk.y, 'type'])
  // a entrega vai para o ponto combinado ao lado do terminal do orquestrador
  const principal = b.floors[0].stations.get('o'), spot = { x: principal.x + CYBER_LAYOUT.deliveryOffset.x, y: principal.y }
  sim.sync(building(live({ ...x, status: 'idle' }), workspaces, CYBER_LAYOUT), false)
  assert.deepEqual([sim.actors.get('x').target.x, sim.actors.get('x').target.y], [spot.x, spot.y])
})
test('cyberpunk: o ponto de entrega fica na raia livre ao lado do orquestrador (nenhum terminal embaixo)', () => {
  for (let n = 2; n <= 30; n++) {
    const floor = cyberBuilding(n).floors[0], principal = floor.stations.get('o')
    const spot = { x: principal.x + CYBER_LAYOUT.deliveryOffset.x, y: principal.y + CYBER_LAYOUT.deliveryOffset.y }
    for (const p of floor.stations.values()) assert.ok(!hit(body(spot), stationBox(p)) || p === principal, `n=${n}: entrega em cima de um terminal`)
    // quem entrega fica lado a lado do orquestrador, sem cobrir o terminal dele além da cadeira (≤ 4 px de borda)
    assert.ok(body(spot).x - (principal.x + 21) >= -4)
  }
})

// ---------------------------------------------------------------------------------------- tema Cyberpunk (desenho com Canvas falso)
/** Canvas 2D falso: registra cada `fillRect`/`fillText` com o estilo corrente, para conferir determinismo e custo. */
function fakeCtx() {
  const log = [], stack = [], state = { fillStyle: '#000', globalAlpha: 1, font: '10px sans', textAlign: 'left' }
  return new Proxy(state, {
    get: (t, k) => k === 'log' ? log
      : k === 'save' ? () => { stack.push({ ...t }) }
      : k === 'restore' ? () => { Object.assign(t, stack.pop()) }
      : k === 'measureText' ? s => ({ width: String(s).length * 6 })
      : k === 'fillRect' ? (...a) => log.push(`R ${t.fillStyle} ${t.globalAlpha} ${a.join(',')}`)
      : k === 'fillText' ? (...a) => log.push(`T ${t.fillStyle} ${t.font} ${t.textAlign} ${a.join(',')}`)
      : k in t ? t[k] : () => {},
    set: (t, k, v) => { t[k] = v; return true },
  })
}
const stubArt = inlineUrl(`export const hash32 = s => { let h = 0x811c9dc5; for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 0x01000193) } return h >>> 0 }`)
const sharedHashUrl = await moduleUrl('../src/vendor/habblaud/shared/hash.ts')
const cyberLayoutUrl = await moduleUrl('../src/components/office/themes/cyberpunk-layout.ts')
const { cyberpunkTheme } = await import(await moduleUrl('../src/components/office/themes/cyberpunk.ts', {
  '../../../vendor/habblaud/client/src/art': stubArt,
  '../../../vendor/habblaud/shared/hash': sharedHashUrl,
  './cyberpunk-layout': cyberLayoutUrl,
}))
const cyberScene = (n) => {
  const b = cyberBuilding(n), floor = b.floors[0]
  return { b, scene: { ...floor, width: b.width, seed: 1234567 } }
}
const liveFrame = (b, patch = {}) => ({ building: b, time: 12345, reduced: false, ambient: { hour: 23, phase: 'noite', night: 1, warm: 0, outside: [70, 84, 140], inside: [244, 220, 184], dim: [138, 144, 180] }, date: new Date(2026, 0, 1, 23, 14), ...patch })

test('cyberpunk: identidade do tema (id, luz fixa de noite, áreas renomeadas) e layout do módulo puro', () => {
  const t = cyberpunkTheme
  assert.equal(t.id, 'cyberpunk')
  assert.equal(t.layout, CYBER_LAYOUT)
  assert.equal(t.lighting.mode, 'fixed')
  assert.ok(t.lighting.fixedHour >= 20 || t.lighting.fixedHour <= 5) // noite
  assert.deepEqual(t.labels.areas, { lobby: 'Hall', breakRoom: 'Bar de ramen', lounge: 'Arcade', restrooms: 'Cápsulas' })
  for (const k of ['type', 'attention', 'coffee', 'wait', 'leave', 'rain']) assert.ok(t.labels.activity[k])
  for (const k of ['draw' + 'Common', 'drawRoom', 'drawStation', 'drawCommonLive', 'drawRoomLive', 'dress']) assert.equal(typeof t[k], 'function', k)
})
test('cyberpunk: o desenho estático é determinístico e cabe nos limites do prédio', () => {
  const { b, scene } = cyberScene(7)
  const runs = [0, 1].map(() => {
    const c = fakeCtx()
    cyberpunkTheme.drawCommon(c, { width: b.width, height: CYBER_LAYOUT.commonHeight })
    cyberpunkTheme.drawRoom(c, scene)
    ;[...scene.stations].forEach(([id, p], i) => cyberpunkTheme.drawStation(c, { ...p, room: scene, resident: scene.room.residents.find(r => r.id === id), index: i }))
    return c.log
  })
  assert.ok(runs[0].length > 500)
  assert.deepEqual(runs[0], runs[1])
  // nenhum retângulo escapa do prédio (largura × altura), nem da faixa comum nem da sala
  for (const line of runs[0]) {
    if (!line.startsWith('R ')) continue
    const [x, y, w, h] = line.split(' ').at(-1).split(',').map(Number)
    assert.ok(x >= 0 && x + w <= b.width && y >= 0 && y + h <= b.height, line)
  }
})
test('cyberpunk: a sala tem o mesmo desenho em qualquer andar (subir de andar não embaralha o cenário)', () => {
  const { scene } = cyberScene(7), shift = 37
  const lines = (sc, dy) => { // normaliza o y para comparar
    const c = fakeCtx()
    cyberpunkTheme.drawRoom(c, sc)
    ;[...sc.stations].forEach(([id, p], i) => cyberpunkTheme.drawStation(c, { ...p, room: sc, resident: sc.room.residents.find(r => r.id === id), index: i }))
    return c.log.map(l => { const a = l.split(' '), n = a.at(-1).split(','), k = l.startsWith('T') ? 2 : 1; n[k] = String(Number(n[k]) - dy); a[a.length - 1] = n.join(','); return a.join(' ') })
  }
  const moved = { ...scene, y: scene.y + shift, stations: new Map([...scene.stations].map(([id, p]) => [id, { x: p.x, y: p.y + shift }])) }
  assert.deepEqual(lines(scene, 0), lines(moved, shift))
})
test('cyberpunk: as partes vivas são leves e param no movimento reduzido', () => {
  const { b, scene } = cyberScene(12)
  const logOf = (fn) => { const c = fakeCtx(); fn(c); return c.log }
  const common = time => logOf(c => cyberpunkTheme.drawCommonLive(c, liveFrame(b, { time })))
  const room = (time, patch = {}) => logOf(c => cyberpunkTheme.drawRoomLive(c, scene, true, liveFrame(b, { time, ...patch })))
  // orçamento por quadro (a ~24 FPS): bem abaixo de uma centena de retângulos nas áreas comuns, poucos por estação na sala
  assert.ok(common(12345).length < 100, `comum: ${common(12345).length}`)
  assert.ok(room(12345).length < 20 * 12 + 80, `sala: ${room(12345).length}`)
  // anima de verdade (o código desce e a chuva cai)…
  assert.notDeepEqual(room(1000), room(1400))
  assert.notDeepEqual(common(1000), common(1500))
  // …e fica parado com movimento reduzido
  assert.deepEqual(room(1000, { reduced: true }), room(9999, { reduced: true }))
  assert.deepEqual(common(1000).length > 0, true)
  const still = t => logOf(c => cyberpunkTheme.drawCommonLive(c, liveFrame(b, { time: t, reduced: true })))
  assert.deepEqual(still(1000), still(9999))
  // sala apagada escurece o interior
  assert.ok(logOf(c => cyberpunkTheme.drawRoomLive(c, scene, false, liveFrame(b))).some(l => l.startsWith('R ') && l.includes(' 0.55 ')))
})
test('cyberpunk: terminal só mostra código para quem digita e âmbar para quem pede atenção', () => {
  const agents = live(agent('x'), agent('y', { attention: true }), agent('z', { status: 'idle' }))
  const b = building(agents, workspaces, CYBER_LAYOUT), floor = b.floors[0]
  const scene = { ...floor, width: b.width, seed: 9 }
  const c = fakeCtx()
  cyberpunkTheme.drawRoomLive(c, scene, true, liveFrame(b, { reduced: true }))
  const at = id => { const p = floor.stations.get(id); return c.log.filter(l => l.startsWith('R ')).filter(l => { const [x, y] = l.split(' ').at(-1).split(',').map(Number); return Math.abs(x - p.x) <= 21 && y >= p.y - 44 && y <= p.y - 20 }) }
  assert.ok(at('x').length > 6) // código nas 3 telas
  assert.ok(at('y').some(l => l.includes('#ffb83a'))) // âmbar piscando
  assert.equal(at('z').length, 0) // em pausa: nada (a estática já tem o vidro apagado)
})
test('cyberpunk: dress dá visual neon estável por agente e distingue o orquestrador', () => {
  const base = { skin: '#fff', hair: '#222', hairStyle: 'short', eyes: '#000', top: '#fff', topAccent: '#fff', topStyle: 'tshirt', bottom: '#000', shoes: '#000', accessory: 'none', accessoryColor: '#fff', lanyard: null, look: 'm' }
  const a = cyberpunkTheme.dress(base, { id: 'a1', principal: true }), b = cyberpunkTheme.dress(base, { id: 'a1', principal: true }), e = cyberpunkTheme.dress(base, { id: 'e2', principal: false })
  assert.deepEqual(a, b)
  assert.equal(a.accessory, 'sunglasses')
  assert.equal(e.accessory, 'headphones')
  assert.equal(base.accessory, 'none') // não muta a base
})
