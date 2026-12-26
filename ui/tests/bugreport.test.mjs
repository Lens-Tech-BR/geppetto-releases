import { readFile } from 'node:fs/promises'
import assert from 'node:assert/strict'
import { test } from 'node:test'
import ts from 'typescript'

const js = ts.transpileModule(await readFile(new URL('../src/bugreportCore.ts', import.meta.url), 'utf8'), {
  compilerOptions: { target: ts.ScriptTarget.ES2023, module: ts.ModuleKind.ESNext },
}).outputText
const core = await import(`data:text/javascript;base64,${Buffer.from(js).toString('base64')}`)

test('ignora ruído do navegador', () => {
  assert.ok(core.shouldIgnoreError('ResizeObserver loop completed with undelivered notifications.'))
  assert.ok(core.shouldIgnoreError('  '))
  assert.ok(!core.shouldIgnoreError('TypeError: x is undefined'))
})

test('makeError limita mensagem e código', () => {
  const e = core.makeError('ui', 'm'.repeat(5000), 'c'.repeat(100))
  assert.equal(e.message.length, core.MESSAGE_MAX)
  assert.equal(e.code.length, 64)
  assert.equal(core.makeError('ui', new Error('boom')).message, 'boom')
})

test('reasonText e throttle', () => {
  assert.equal(core.reasonText(new TypeError('x')), 'TypeError: x')
  assert.equal(core.reasonText({ a: 1 }), '{"a":1}')
  let t = 0
  const allow = core.makeThrottle(1000, () => t)
  assert.ok(allow('a'))
  assert.ok(!allow('a'))
  t = 2000
  assert.ok(allow('a'))
})

test('validateAttachment: tipo, tamanho e limite de 3', () => {
  const png = { type: 'image/png', size: 1000 }
  assert.equal(core.validateAttachment(png, 0), null)
  assert.equal(core.validateAttachment({ type: 'image/jpeg', size: core.ATTACH_MAX_BYTES }, 2), null)
  assert.equal(core.validateAttachment(png, 3), 'limit')
  assert.equal(core.validateAttachment({ type: 'image/heic', size: 10 }, 0), 'type')
  assert.equal(core.validateAttachment({ type: 'image/gif', size: 10 }, 0), 'type')
  assert.equal(core.validateAttachment({ type: '', size: 10 }, 0), 'type')
  assert.equal(core.validateAttachment({ type: 'image/png', size: core.ATTACH_MAX_BYTES + 1 }, 0), 'size')
  assert.equal(core.validateAttachment({ type: 'image/png', size: 0 }, 0), 'empty')
  assert.equal(core.ATTACH_MAX_COUNT, 3)
})

test('descriptionValid: obrigatória (≥10) só no relato manual', () => {
  assert.ok(!core.descriptionValid('manual', ''))
  assert.ok(!core.descriptionValid('manual', '   abc   '))
  assert.ok(core.descriptionValid('manual', 'x'.repeat(10)))
  assert.ok(core.descriptionValid('error', ''))
})
