// Native Node runner; TypeScript is already a dev dependency.
import { readFile } from 'node:fs/promises'
import assert from 'node:assert/strict'
import { test } from 'node:test'
import ts from 'typescript'

const loadTs = async (file, imports = {}) => {
  let js = ts.transpileModule(await readFile(new URL(file, import.meta.url), 'utf8'), {
    compilerOptions: { target: ts.ScriptTarget.ES2023, module: ts.ModuleKind.ESNext },
  }).outputText
  for (const [name, url] of Object.entries(imports)) {
    js = js.replaceAll(`'${name}'`, `'${url}'`).replaceAll(`"${name}"`, `"${url}"`)
  }
  return `data:text/javascript;base64,${Buffer.from(js).toString('base64')}`
}

const ptUrl = await loadTs('../src/i18n/pt-BR.ts')
const enUrl = await loadTs('../src/i18n/en.ts')
const i18nUrl = await loadTs('../src/i18n/index.ts', {
  react: `data:text/javascript;base64,${Buffer.from('export const useCallback = fn => fn; export const useSyncExternalStore = (_s, g) => g()').toString('base64')}`,
  './pt-BR': ptUrl,
  './en': enUrl,
})

const { ptBR } = await import(ptUrl)
const { en } = await import(enUrl)
const { detectLang, resolveLang, setLang, getLang, translate } = await import(i18nUrl)

test('pt-BR.ts and en.ts have the exact same set of keys and non-empty values', () => {
  const ptKeys = Object.keys(ptBR).sort()
  const enKeys = Object.keys(en).sort()
  assert.deepEqual(enKeys, ptKeys)
  for (const k of ptKeys) {
    assert.ok(typeof ptBR[k] === 'string' && ptBR[k].length > 0, `ptBR[${k}] should be non-empty`)
    assert.ok(typeof en[k] === 'string' && en[k].length > 0, `en[${k}] should be non-empty`)
  }
})

test('pt-BR.ts and en.ts keep identical interpolation placeholders', () => {
  const varsOf = (s) => [...s.matchAll(/\{([a-zA-Z0-9_]+)\}/g)].map((m) => m[1]).sort()
  for (const k of Object.keys(ptBR)) {
    assert.deepEqual(varsOf(en[k]), varsOf(ptBR[k]), `Placeholder mismatch on key "${k}"`)
  }
})

test('resolveLang handles explicit settings and falls back to detectLang', () => {
  assert.equal(resolveLang('en'), 'en')
  assert.equal(resolveLang('en-US'), 'en')
  assert.equal(resolveLang('pt-BR'), 'pt-BR')
  assert.equal(resolveLang('pt'), 'pt-BR')
  assert.equal(resolveLang('pt-PT'), 'pt-BR')
  assert.equal(resolveLang(''), detectLang())
  assert.equal(resolveLang(null), detectLang())
  assert.equal(resolveLang(undefined), detectLang())
  assert.equal(resolveLang('fr'), detectLang())
})

test('setLang, getLang, and translate interpolate variables and fall back', () => {
  const prev = getLang()
  try {
    setLang('en')
    assert.equal(getLang(), 'en')
    assert.equal(translate('dialogs.settings.general.title'), 'General')
    assert.equal(translate('app.working.other', { count: 3 }), '3 agents working')

    setLang('pt-BR')
    assert.equal(getLang(), 'pt-BR')
    assert.equal(translate('dialogs.settings.general.title'), 'Geral')
    assert.equal(translate('app.working.other', { count: 3 }), '3 agentes trabalhando')

    assert.equal(translate('nonexistent.key'), 'nonexistent.key')
  } finally {
    setLang(prev)
  }
})

test('catalogCardKey inclui o idioma (trocar o idioma não reutiliza a observação antiga)', async () => {
  const { catalogCardKey } = await import(await loadTs('../src/catalogKey.ts'))
  const p = { id: 'claude', command: 'claude', adapter: 'claude' }
  assert.notEqual(catalogCardKey(p, 'sonnet', 'pt-BR'), catalogCardKey(p, 'sonnet', 'en'))
  assert.equal(catalogCardKey(undefined, 'sonnet', 'en'), '')
})
