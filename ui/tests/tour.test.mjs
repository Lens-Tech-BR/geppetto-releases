import { readFile } from 'node:fs/promises'
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'
import { readdir } from 'node:fs/promises'
import ts from 'typescript'

const js = ts.transpileModule(await readFile(new URL('../src/components/tourLayout.ts', import.meta.url), 'utf8'), {
  compilerOptions: { target: ts.ScriptTarget.ES2023, module: ts.ModuleKind.ESNext },
}).outputText
const { placeCard, isTargetVisible, spotlightBox, isRendered, intersectBox, isFullyVisible, scrollBlockFor, clipToBounds } = await import(`data:text/javascript;base64,${Buffer.from(js).toString('base64')}`)

const vp = { width: 1000, height: 700 }
const card = { width: 320, height: 200 }
const inside = (p) => p.left >= 0 && p.top >= 0 && p.left + card.width <= vp.width && p.top + card.height <= vp.height

test('sem alvo ou alvo invisível: card centralizado', () => {
  for (const t of [null, undefined, { left: 0, top: 0, width: 0, height: 10 }, { left: -500, top: 10, width: 100, height: 50 }, { left: 2000, top: 0, width: 50, height: 50 }]) {
    const p = placeCard(t, card, vp)
    assert.equal(p.placement, 'center')
    assert.equal(p.left, 340)
    assert.equal(p.top, 250)
  }
})

test('alvo à esquerda: card à direita', () => {
  const p = placeCard({ left: 20, top: 100, width: 200, height: 40 }, card, vp)
  assert.equal(p.placement, 'right')
  assert.equal(p.left, 234)
  assert.ok(inside(p))
})

test('alvo à direita: card à esquerda', () => {
  const p = placeCard({ left: 800, top: 300, width: 180, height: 40 }, card, vp)
  assert.equal(p.placement, 'left')
  assert.ok(inside(p))
})

test('alvo largo: card abaixo; no rodapé, acima', () => {
  assert.equal(placeCard({ left: 10, top: 10, width: 980, height: 40 }, card, vp).placement, 'bottom')
  assert.equal(placeCard({ left: 10, top: 640, width: 980, height: 40 }, card, vp).placement, 'top')
})

test('janela estreita: sem espaço lateral usa vertical e continua dentro', () => {
  const small = { width: 360, height: 640 }
  const p = placeCard({ left: 20, top: 20, width: 320, height: 40 }, card, small)
  assert.equal(p.placement, 'bottom')
  assert.ok(p.left >= 12 && p.left + card.width <= small.width - 12 + 0.01)
})

test('card maior que a janela: não quebra', () => {
  const p = placeCard({ left: 10, top: 10, width: 50, height: 50 }, { width: 900, height: 900 }, { width: 400, height: 400 })
  assert.equal(p.placement, 'center')
  assert.ok(Number.isFinite(p.left) && Number.isFinite(p.top))
})

test('spotlight com folga e limitado à janela', () => {
  assert.deepEqual(spotlightBox({ left: 100, top: 100, width: 50, height: 20 }, vp), { left: 94, top: 94, width: 62, height: 32 })
  const b = spotlightBox({ left: -10, top: 0, width: 5000, height: 20 }, vp)
  assert.equal(b.left, 0)
  assert.equal(b.left + b.width, vp.width)
  assert.equal(isTargetVisible({ left: 0, top: 0, width: 1, height: 1 }, vp), true)
})

// ------------------------------------------------------------------ passos, alvos e modal (tourSteps.ts)
const stepsJs = ts.transpileModule(await readFile(new URL('../src/components/tourSteps.ts', import.meta.url), 'utf8'), {
  compilerOptions: { target: ts.ScriptTarget.ES2023, module: ts.ModuleKind.ESNext },
}).outputText
const { TOUR_STEPS, pickTarget, modalTransition, wantsMenu, stepSatisfied, shouldAutoAdvance, shouldAutoOpenTour, EMPTY_SNAPSHOT, CONDITIONS } = await import(
  `data:text/javascript;base64,${Buffer.from(stepsJs).toString('base64')}`
)
const byId = (id) => TOUR_STEPS.find((s) => s.id === id)

test('pickTarget: usa o alvo específico e cai no contêiner pai quando falta', () => {
  const step = byId('cfgExec')
  assert.equal(pickTarget(step.targets, () => true), 'settings-exec-sug')
  assert.equal(pickTarget(step.targets, (n) => n === 'settings-roles'), 'settings-roles')
  assert.equal(pickTarget(step.targets, () => false), null)
  assert.equal(pickTarget([], () => true), null)
})

test('todo passo do Settings termina no contêiner da aba (nunca centralizado por lista vazia)', () => {
  for (const s of TOUR_STEPS.filter((x) => x.tab)) {
    const last = s.targets.at(-1)
    assert.equal(last, `settings-${s.tab}`, s.id)
  }
})

test('executors: abre o menu CLIs só quando cai no fallback (sem painéis)', () => {
  const step = byId('executors')
  assert.equal(wantsMenu(step, 'executors'), false)
  assert.equal(wantsMenu(step, 'cli-menu'), true)
  assert.equal(wantsMenu(step, 'cli-pop'), true)
  assert.equal(wantsMenu(step, null), false)
  assert.equal(wantsMenu(byId('usage'), 'usage'), false)
})

test('modalTransition: abre, troca de aba, fecha e respeita o Settings do usuário', () => {
  assert.deepEqual(modalTransition('providers', { open: false, owns: false }), { action: 'open', open: true, owns: true })
  assert.deepEqual(modalTransition('roles', { open: true, owns: true }), { action: 'switch', open: true, owns: true })
  assert.deepEqual(modalTransition(undefined, { open: true, owns: true }), { action: 'close', open: false, owns: false })
  assert.equal(modalTransition(undefined, { open: true, owns: false }).action, 'none') // aberto pelo usuário: não fecha
  assert.equal(modalTransition('general', { open: true, owns: false }).owns, false)
  assert.equal(modalTransition(undefined, { open: false, owns: false }).action, 'none')
})

test('sequência: ir e voltar atravessando o modal termina sempre fechado e consistente', () => {
  const run = (indices) => {
    let st = { open: false, owns: false }
    for (const i of indices) {
      const tr = modalTransition(TOUR_STEPS[i].tab, st)
      st = { open: tr.open, owns: tr.owns }
      assert.equal(st.open, !!TOUR_STEPS[i].tab || (st.open && !st.owns), `passo ${TOUR_STEPS[i].id}`)
    }
    return st
  }
  const n = TOUR_STEPS.length
  const forward = [...Array(n).keys()]
  assert.deepEqual(run(forward), { open: false, owns: false })
  assert.deepEqual(run([...forward, ...forward.slice().reverse()]), { open: false, owns: false })
  const first = TOUR_STEPS.findIndex((s) => s.tab)
  assert.equal(run([first - 1, first]).open, true)
  assert.equal(run([first, first - 1]).open, false)
})

test('passos únicos, com i18n e a ordem: sessão -> Settings -> Primeiros passos', () => {
  const ids = TOUR_STEPS.map((s) => s.id)
  assert.equal(new Set(ids).size, ids.length)
  assert.ok(ids.indexOf('cfgCustom') < ids.indexOf('guide'))
  assert.equal(ids.at(-1), 'guide')
})

// ------------------------------------------------------------------ tutorial interativo de primeiro uso
const snap = (o = {}) => ({ ...EMPTY_SNAPSHOT, ...o })
const order = (...ids) => ids.map((i) => TOUR_STEPS.findIndex((s) => s.id === i))

test('ordem do primeiro uso: IAs -> orquestrador -> executores -> salvar -> sessão -> painel da sessão', () => {
  const idx = order('welcome', 'cfgDetect', 'cfgOrch', 'cfgExec', 'cfgExecFields', 'cfgSave', 'newSession', 'newFolder', 'newStart', 'orchestrator', 'executors', 'autoMode', 'usage', 'guide')
  assert.ok(idx.every((i) => i >= 0))
  assert.deepEqual(idx, [...idx].sort((a, b) => a - b))
  assert.ok(TOUR_STEPS[0].start)
})

test('passos avançados de Geral são opcionais e ficam depois do essencial', () => {
  for (const id of ['settings', 'cfgClose', 'cfgLang', 'cfgCustom']) assert.ok(byId(id).optional, id)
  assert.ok(order('usage')[0] < order('cfgClose')[0])
  for (const s of TOUR_STEPS.filter((x) => x.optional)) assert.ok(!s.advance, s.id)
})

test('condições de avanço: não satisfeita / satisfeita', () => {
  const detect = byId('cfgDetect')
  assert.equal(stepSatisfied(detect, snap()), false)
  assert.equal(stepSatisfied(detect, snap({ providersCount: 2, detecting: true })), false)
  assert.equal(stepSatisfied(detect, snap({ providersCount: 2 })), true)
  assert.equal(stepSatisfied(byId('cfgOrch'), snap({ providersCount: 1 })), false)
  assert.equal(stepSatisfied(byId('cfgOrch'), snap({ hasOrchestrator: true })), true)
  assert.equal(stepSatisfied(byId('cfgExec'), snap()), false)
  assert.equal(stepSatisfied(byId('cfgExec'), snap({ executorsCount: 1 })), true)
  assert.equal(stepSatisfied(byId('cfgSave'), snap({ providersCount: 1, settingsDirty: true })), false)
  assert.equal(stepSatisfied(byId('cfgSave'), snap({ providersCount: 1 })), true)
  assert.equal(stepSatisfied(byId('newFolder'), snap()), false)
  assert.equal(stepSatisfied(byId('newFolder'), snap({ newSessionOpen: true, newSessionHasFolder: true })), true)
  assert.equal(stepSatisfied(byId('newStart'), snap({ newSessionOpen: true, newSessionHasFolder: true })), false)
  assert.equal(stepSatisfied(byId('newStart'), snap({ sessionsCount: 1 })), true)
})

test('passo de clique: satisfeito de antemão só se já existe sessão; informativo sempre satisfeito', () => {
  const ns = byId('newSession')
  assert.deepEqual(ns.advance, { kind: 'click', target: 'new-session', done: 'sessionCreated' })
  assert.equal(stepSatisfied(ns, snap()), false)
  assert.equal(stepSatisfied(ns, snap({ sessionsCount: 1 })), true)
  assert.equal(stepSatisfied(byId('usage'), snap()), true)
  assert.equal(stepSatisfied(byId('cfgExecFields'), snap()), true)
})

test('auto-avanço: só quando passa a valer durante o passo (já satisfeito ao entrar = só ✓)', () => {
  const orch = byId('cfgOrch')
  assert.equal(shouldAutoAdvance(orch, false, true), true)
  assert.equal(shouldAutoAdvance(orch, true, true), false)
  assert.equal(shouldAutoAdvance(orch, false, false), false)
  assert.equal(shouldAutoAdvance(byId('newFolder'), false, true), false)
  assert.equal(shouldAutoAdvance(byId('newSession'), false, true), false)
  assert.equal(shouldAutoAdvance(byId('usage'), false, true), false)
})

test('todo passo com avanço tem condição conhecida', () => {
  for (const s of TOUR_STEPS.filter((x) => x.advance)) {
    const id = s.advance.kind === 'condition' ? s.advance.id : s.advance.done
    if (id) assert.equal(typeof CONDITIONS[id], 'function', s.id)
  }
})

test('abertura automática: só sem onboarding concluído e sem IAs configuradas', () => {
  assert.equal(shouldAutoOpenTour(false, 0), true)
  assert.equal(shouldAutoOpenTour(false, 2), false)
  assert.equal(shouldAutoOpenTour(true, 0), false)
  assert.equal(shouldAutoOpenTour(undefined, 0), false)
})

test('alvo existente mas fora da vista é escolhido no lugar do fallback', () => {
  const rendered = new Set(['settings-exec-list', 'settings-roles'])
  assert.equal(pickTarget(['settings-exec-list', 'settings-roles'], (n) => rendered.has(n)), 'settings-exec-list')
  assert.ok(isRendered({ left: 10, top: 5000, width: 300, height: 80 }))
  assert.ok(!isTargetVisible({ left: 10, top: 5000, width: 300, height: 80 }, vp))
})

test('fallback só quando o alvo não existe ou não está renderizado', () => {
  const rendered = new Set(['settings-roles'])
  assert.equal(pickTarget(['settings-exec-list', 'settings-roles'], (n) => rendered.has(n)), 'settings-roles')
  assert.ok(!isRendered({ left: 0, top: 0, width: 0, height: 40 }))
  assert.ok(!isRendered(null))
  assert.equal(pickTarget(['a', 'b'], () => false), null)
})

test('spotlight recortado à área visível do contêiner', () => {
  const bounds = { left: 100, top: 100, width: 600, height: 400 }
  const tall = { left: 120, top: 300, width: 500, height: 900 }
  assert.equal(scrollBlockFor(tall, bounds), 'start')
  assert.equal(scrollBlockFor({ left: 120, top: 300, width: 500, height: 100 }, bounds), 'center')
  assert.ok(!isFullyVisible(tall, bounds))
  assert.deepEqual(clipToBounds(tall, bounds), { left: 120, top: 300, width: 500, height: 200 })
  assert.equal(clipToBounds({ left: 120, top: 900, width: 50, height: 50 }, bounds), null)
  assert.ok(isFullyVisible({ left: 120, top: 150, width: 50, height: 50 }, bounds))
  assert.deepEqual(intersectBox({ left: 0, top: 0, width: 10, height: 10 }, { left: 5, top: 5, width: 10, height: 10 }), { left: 5, top: 5, width: 5, height: 5 })
})

test('todo alvo de TOUR_STEPS existe como data-tour literal em algum .tsx', async () => {
  const src = fileURLToPath(new URL('../src/', import.meta.url))
  const files = (await readdir(src, { recursive: true })).filter((f) => f.endsWith('.tsx'))
  let all = ''
  for (const f of files) all += await readFile(src + f, 'utf8')
  const missing = new Set()
  for (const st of TOUR_STEPS) for (const t of st.targets) {
    const lit = all.includes(`data-tour="${t}"`) || new RegExp(`data-tour=\\{[^\\n]*'${t}'`).test(all)
    // Alvos gerados por template (ex.: settings-${kind}-list) precisam do prefixo literal.
    if (!lit) missing.add(`${st.id}:${t}`)
  }
  const dynamic = new Set(['settings-orch-list', 'settings-exec-list', 'settings-add-executors'])
  const real = [...missing].filter((m) => !dynamic.has(m.split(':')[1]))
  assert.deepEqual(real, [])
  assert.ok(all.includes("data-tour={`settings-${kind === 'orchestrators' ? 'orch' : 'exec'}-list`}"))
  assert.ok(all.includes('data-tour={`settings-add-${kind}`}'))
})
