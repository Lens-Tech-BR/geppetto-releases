const assert = require('node:assert/strict')
const { readFileSync } = require('node:fs')
const path = require('node:path')
const { test } = require('node:test')
const vm = require('node:vm')
const ts = require('typescript')

function loadStore({ search = '', pathname = '/', hash = '', sessionInitial = {}, localFail = false } = {}) {
  const sessionMap = new Map(Object.entries(sessionInitial))
  const replaced = []
  const sessionStorage = {
    getItem: (k) => (sessionMap.has(k) ? sessionMap.get(k) : null),
    setItem: (k, v) => sessionMap.set(k, String(v)),
  }
  const localStorage = {
    getItem: () => { if (localFail) throw new Error('localStorage must not be used'); return null },
    setItem: () => { throw new Error('localStorage must not be used for ui_token') },
  }
  const windowObj = {
    location: { search, pathname, hash, origin: 'http://127.0.0.1:43210' },
    sessionStorage,
    history: { replaceState: (state, title, url) => replaced.push({ state, title, url }) },
    addEventListener() {},
    setTimeout() {},
  }
  const source = readFileSync(path.join(__dirname, '../src/store.ts'), 'utf8')
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS },
  })
  const exports = {}
  vm.runInNewContext(outputText, {
    exports,
    URLSearchParams,
    WebSocket: class {},
    window: windowObj,
    document: { addEventListener() {}, documentElement: {} },
    navigator: { language: 'pt-BR' },
    localStorage,
    sessionStorage,
    require: (name) => {
      if (name === 'react') return { useSyncExternalStore: () => ({}) }
      if (name === './i18n') return { resolveLang: () => 'pt-BR', setLang() {}, translate: (k) => k }
      return {}
    },
  }, { filename: 'store.ts' })
  return { exports, sessionMap, replaced }
}

test('store reads token from URL, stores in sessionStorage, and strips it via replaceState', () => {
  const { exports, sessionMap, replaced } = loadStore({
    search: '?token=secret-123',
    pathname: '/app',
    hash: '#pane',
    sessionInitial: { 'geppetto.ui_token': 'old-token' },
    localFail: true,
  })
  assert.equal(exports.TOKEN, 'secret-123')
  assert.equal(sessionMap.get('geppetto.ui_token'), 'secret-123')
  assert.deepEqual(replaced, [{ state: null, title: '', url: '/app#pane' }])
})

test('store preserves other query params like backend when stripping token', () => {
  const { exports, replaced } = loadStore({
    search: '?token=dev-tok&backend=http://127.0.0.1:9000',
    pathname: '/',
    hash: '',
  })
  assert.equal(exports.TOKEN, 'dev-tok')
  assert.equal(exports.BACKEND, 'http://127.0.0.1:9000')
  assert.deepEqual(replaced, [{ state: null, title: '', url: '/?backend=http%3A%2F%2F127.0.0.1%3A9000' }])
})

test('store falls back to sessionStorage on reload when URL has no token', () => {
  const { exports, replaced } = loadStore({
    search: '',
    pathname: '/',
    hash: '',
    sessionInitial: { 'geppetto.ui_token': 'persisted-tok' },
  })
  assert.equal(exports.TOKEN, 'persisted-tok')
  assert.deepEqual(replaced, [])
})
