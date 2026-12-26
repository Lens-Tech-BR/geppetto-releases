import { readFile } from 'node:fs/promises'
import assert from 'node:assert/strict'
import { test } from 'node:test'
import ts from 'typescript'

const loadTs = async (rel) => {
  const js = ts.transpileModule(await readFile(new URL(rel, import.meta.url), 'utf8'), {
    compilerOptions: { target: ts.ScriptTarget.ES2023, module: ts.ModuleKind.ESNext },
  }).outputText
  return import(`data:text/javascript;base64,${Buffer.from(js).toString('base64')}`)
}

const { CARD_MIN } = await loadTs('../src/breakpoints.ts')
const { bestGrid, GRID_GAP } = await loadTs('../src/components/gridLayout.ts')

test('n=1 retorna sempre 1x1', () => {
  assert.deepEqual(bestGrid(1, 630, 600, CARD_MIN), { cols: 1, rows: 1 })
  assert.deepEqual(bestGrid(1, 1400, 800, CARD_MIN), { cols: 1, rows: 1 })
  assert.deepEqual(bestGrid(0, 630, 600, CARD_MIN), { cols: 1, rows: 1 })
})

test('n=4 com largura 630 e altura 600 retorna grade 2x2 (não degenera em lista)', () => {
  assert.deepEqual(bestGrid(4, 630, 600, CARD_MIN), { cols: 2, rows: 2 })
})

test('n=2 com largura 630 retorna 2 colunas quando 2x1 cabe com folga', () => {
  assert.deepEqual(bestGrid(2, 630, 600, CARD_MIN), { cols: 2, rows: 1 })
  assert.deepEqual(bestGrid(2, 630, 300, CARD_MIN), { cols: 2, rows: 1 })
})

test('largura menor que 2 * CARD_MIN.width + gap retorna 1 coluna', () => {
  assert.deepEqual(bestGrid(4, 2 * CARD_MIN.width - 10, 600, CARD_MIN), { cols: 1, rows: 4 })
  assert.deepEqual(bestGrid(4, 2 * CARD_MIN.width + GRID_GAP - 1, 600, CARD_MIN), { cols: 1, rows: 4 })
  assert.deepEqual(bestGrid(2, 2 * CARD_MIN.width - 10, 600, CARD_MIN), { cols: 1, rows: 2 })
})

test('n=6 em largura grande retorna 3x2', () => {
  assert.deepEqual(bestGrid(6, 1400, 600, CARD_MIN), { cols: 3, rows: 2 })
})

test('altura insuficiente mantém 2 colunas para rolagem vertical em vez de colapsar em lista', () => {
  assert.deepEqual(bestGrid(4, 630, 300, CARD_MIN), { cols: 2, rows: 2 })
})
