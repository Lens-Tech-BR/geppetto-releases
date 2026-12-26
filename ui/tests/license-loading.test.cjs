const assert = require('node:assert/strict')
const { readFileSync } = require('node:fs')
const path = require('node:path')
const { test } = require('node:test')
const vm = require('node:vm')
const ts = require('typescript')

// Exercise the real store and render branches without a browser or extra dependencies.
function setup() {
  const jsx = (type, props) => ({ type, props: props ?? {} })
  const react = {
    useEffect() {},
    useState: (value) => [typeof value === 'function' ? value() : value, () => {}],
    useRef: () => ({ current: null }),
    useCallback: (fn) => fn,
    useMemo: (fn) => fn(),
    useSyncExternalStore: (_subscribe, snapshot) => snapshot(),
  }
  const modules = {}
  let fetchResponse = async () => ({ ok: true, json: async () => ({ status: 'active' }) })
  let timeout
  let controller
  let socket
  class WebSocket {
    static OPEN = 1
    constructor() { socket = this }
  }
  function load(file) {
    if (modules[file]) return modules[file]
    const source = readFileSync(path.join(__dirname, '../src', file), 'utf8')
    const { outputText } = ts.transpileModule(source, {
      compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
    })
    const exports = {}
    vm.runInNewContext(outputText, {
      exports,
      URLSearchParams,
      WebSocket,
      structuredClone,
      window: { location: { search: '', origin: 'http://localhost' }, addEventListener() {}, setTimeout() {} },
      document: { addEventListener() {}, documentElement: {} },
      navigator: { language: 'pt-BR' },
      localStorage: { getItem: () => null },
      fetch: (...args) => fetchResponse(...args),
      AbortSignal: { timeout: (ms) => { timeout = ms; controller = new AbortController(); return controller.signal } },
      require: (name) => {
        if (name === 'react') return react
        if (name === 'react/jsx-runtime') return { jsx, jsxs: jsx, Fragment: 'fragment' }
        if (name === './store' || name === '../store') return load('store.ts')
        if (name === './components/LicensePanel') return load('components/LicensePanel.tsx')
        if (name === './components/tourSteps') return load('components/tourSteps.ts')
        if (name === '../guide/content') return load('guide/content.ts')
        if (name === './i18n' || name === '../i18n') return load('i18n/index.ts')
        if (name === './pt-BR') return load('i18n/pt-BR.ts')
        if (name === './en') return load('i18n/en.ts')
        if (name === './format' || name === '../format') return new Proxy({ PORTAL_URL: 'https://geppetto.lenstech.com.br/painel' }, { get: (t, key) => (key in t ? t[key] : () => '') })
        if (name === './zoom') return { useViewportMax: () => false }
        return new Proxy({}, { get: (_, key) => (props) => jsx(String(key), props) })
      },
    }, { filename: file })
    modules[file] = exports
    return exports
  }
  const store = load('store.ts')
  const App = load('App.tsx').default
  function nodes(node) {
    if (node == null || typeof node === 'boolean') return []
    if (Array.isArray(node)) return node.flatMap((child) => nodes(child))
    if (typeof node !== 'object') return [node]
    if (typeof node.type === 'function') return nodes(node.type(node.props))
    return [node, ...nodes(node.props.children)]
  }
  return {
    store, load, react, render: (component, props) => nodes(jsx(component, props)), nodes: () => nodes(jsx(App)),
    text: () => nodes(jsx(App)).filter((n) => typeof n === 'string').join(' '),
    respond: (fn) => { fetchResponse = fn },
    abort: () => controller.abort(),
    timeout: () => timeout,
    event: (data) => socket.onmessage({ data: JSON.stringify(data) }),
  }
}

test('unknown -> active opens the app without showing activation first', async () => {
  const h = setup()
  assert.match(h.text(), /Verificando licença/)
  assert.doesNotMatch(h.text(), /Ativação de Licença|Novo projeto/)
  assert.ok(h.nodes().some((n) => n.props?.role === 'status'))
  await h.store.refreshLicense()
  assert.match(h.text(), /Novo projeto/)
  assert.doesNotMatch(h.text(), /Verificando licença|Ativação de Licença/)
})

for (const status of ['none', 'expired', 'revoked', 'invalid']) {
  test(`unknown -> ${status} shows activation and keeps projects isolated`, async () => {
    const h = setup()
    h.respond(async () => ({ ok: true, json: async () => ({ status }) }))
    await h.store.refreshLicense()
    assert.match(h.text(), /Ativação de Licença/)
    assert.doesNotMatch(h.text(), /Novo projeto|Verificando licença/)
  })
}

for (const failure of ['network', 'http', 'invalid response', 'timeout']) {
  test(`unknown -> ${failure} -> retry -> active`, async () => {
    const h = setup()
    h.respond(async (_url, options) => {
      if (failure === 'network') throw new Error('offline')
      if (failure === 'timeout') {
        return new Promise((_, reject) => options.signal.addEventListener('abort', () => reject(new Error('timeout'))))
      }
      return { ok: failure !== 'http', status: 503, json: async () => null }
    })
    const pending = h.store.refreshLicense()
    assert.equal(h.timeout(), 15_000)
    if (failure === 'timeout') h.abort()
    assert.equal(await pending, null)
    assert.equal(h.store.getState().license, null)
    assert.ok(h.nodes().some((n) => n.props?.role === 'alert'))
    assert.doesNotMatch(h.text(), /Novo projeto|Ativação de Licença|Verificando licença/)
    let resolve
    h.respond(() => new Promise((done) => { resolve = done }))
    h.nodes().find((n) => n.type === 'button' && n.props.children === 'Tentar novamente').props.onClick()
    assert.match(h.text(), /Verificando licença/)
    resolve({ ok: true, json: async () => ({ status: 'active' }) })
    await new Promise(setImmediate)
    assert.match(h.text(), /Novo projeto/)
    assert.equal(h.store.getState().licenseLoadError, null)
  })
}

test('mandatory update takes priority over unknown, error, active and inactive license', async () => {
  const h = setup()
  h.respond(() => new Promise(() => {}))
  h.store.connect()
  h.event({ type: 'update_available', version: '9.0', url: '', current_supported: false })
  assert.ok(h.nodes().some((n) => n.type === 'MandatoryUpdateGate'))
  assert.doesNotMatch(h.text(), /Verificando licença/)
  for (const status of [null, 'active', 'none']) {
    if (status) h.store.setLicense({ status })
    else {
      h.respond(async () => { throw new Error('offline') })
      await h.store.refreshLicense()
    }
    assert.ok(h.nodes().some((n) => n.type === 'MandatoryUpdateGate'))
    assert.doesNotMatch(h.text(), /Novo projeto|Ativação de Licença|Verificando licença|Tentar novamente/)
  }
})

test('a later revocation closes the app again', async () => {
  const h = setup()
  await h.store.refreshLicense()
  assert.match(h.text(), /Novo projeto/)
  h.respond(async () => ({ ok: true, json: async () => ({ status: 'revoked' }) }))
  await h.store.refreshLicense()
  assert.match(h.text(), /Ativação de Licença/)
  assert.doesNotMatch(h.text(), /Novo projeto/)
})

// ------------------------------------------------------------------ base aberta (`required: false`)
const SNAPSHOT = {
  type: 'snapshot', workspaces: [], agents: [], usage: null, detected: null,
  settings: { providers: [], orchestrators: [], executors: [], general: { language: 'pt-BR', onboarding_done: false } },
}
const OPEN = { status: 'active', plan: 'open', exp: null, required: false }

/** App conectado com o resumo de licença do snapshot; o GET nunca responde, então só o snapshot vale. */
function connected(license) {
  const h = setup()
  h.respond(() => new Promise(() => {}))
  h.store.connect()
  h.event({ ...SNAPSHOT, license })
  return h
}

test('open base: the snapshot alone opens the app, with no license screen', () => {
  const h = connected(OPEN)
  assert.equal(h.store.isOpenMode(h.store.getState()), true)
  assert.match(h.text(), /Novo projeto/)
  assert.doesNotMatch(h.text(), /[Ll]icença/)
})

test('open base: required survives the GET and wins over any status', async () => {
  const h = setup()
  h.respond(async () => ({ ok: true, json: async () => ({ ...OPEN, status: 'none', offline_days_left: 0 }) }))
  await h.store.refreshLicense()
  assert.match(h.text(), /Novo projeto/)
  assert.doesNotMatch(h.text(), /[Ll]icença/) // nem o LicenseGate nem o aviso de dias offline
})

test('required true or missing keeps the gate', async () => {
  for (const extra of [{}, { required: true }]) {
    const h = setup()
    h.respond(async () => ({ ok: true, json: async () => ({ status: 'none', ...extra }) }))
    await h.store.refreshLicense()
    assert.equal(h.store.isOpenMode(h.store.getState()), false)
    assert.match(h.text(), /Ativação de Licença/)
  }
})

test('bug report entry points only exist outside the open base', async () => {
  for (const [license, visible] of [[OPEN, false], [{ status: 'active', plan: 'pro', exp: null }, true]]) {
    const h = connected(license)
    h.store.notify('quebrou', 'error')
    assert.match(h.text(), /quebrou/) // o aviso de erro continua; só a ação de envio some
    assert.equal(/Reportar problema/.test(h.text()), visible)
    assert.equal(/Enviar para os devs/.test(h.text()), visible)
    const guide = h.render(h.load('components/GuidePanel.tsx').GuidePanel, { onClose() {}, onReplayTour() {} })
    assert.equal(guide.includes('Encontrou um problema? Reportar'), visible)
    const calls = []
    h.respond((url) => { calls.push(url); return new Promise(() => {}) })
    void h.load('bugreport.ts').reportProblem('manual')
    assert.equal(calls.some((url) => url.includes('/api/bugreport/capture')), visible)
  }
})

test('the License tab of Settings only exists outside the open base', () => {
  for (const [license, visible] of [[OPEN, false], [{ status: 'active', plan: 'pro', exp: null }, true]]) {
    const h = connected(license)
    const tabs = (props) => h.render(h.load('components/dialogs.tsx').SettingsDialog, { onClose() {}, ...props })
    const names = tabs({}).filter((n) => n.props?.role === 'tab')
    assert.equal(names.length, visible ? 4 : 3)
    assert.equal(tabs({}).includes('Licença'), visible)
    assert.equal(tabs({ tourTab: 'license' }).some((n) => n.type === 'LicensePanel'), visible)
  }
})

test('open base: the tutorial still opens by itself on first use', () => {
  for (const [done, opens] of [[false, true], [true, false]]) {
    const h = connected(OPEN)
    h.event({ ...SNAPSHOT, license: OPEN, settings: { ...SNAPSHOT.settings, general: { language: 'pt-BR', onboarding_done: done } } })
    const set = []
    h.react.useEffect = (fn) => { fn() }
    h.react.useState = (value) => [typeof value === 'function' ? value() : value, (next) => set.push(next)]
    h.nodes()
    assert.equal(set.includes(true), opens)
  }
})
