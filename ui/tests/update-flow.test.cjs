const assert = require('node:assert/strict')
const { readFileSync } = require('node:fs')
const path = require('node:path')
const { test } = require('node:test')
const vm = require('node:vm')
const ts = require('typescript')

function loadUpdateFlow() {
  const source = readFileSync(path.join(__dirname, '../src/updateFlow.ts'), 'utf8')
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS },
  })
  const exports = {}
  vm.runInNewContext(
    outputText,
    {
      exports,
      require: () => ({}),
    },
    { filename: 'updateFlow.ts' },
  )
  return exports
}

const flow = loadUpdateFlow()

const baseInfo = (overrides = {}) => ({
  version: '1.2.0',
  url: 'https://example.com/release',
  download_url: 'https://example.com/Geppetto.dmg',
  verified: true,
  can_install_in_app: true,
  reason: null,
  ...overrides,
})

const baseInstall = (overrides = {}) => ({
  state: 'idle',
  version: '1.2.0',
  received: 0,
  total: null,
  error: null,
  can_install_in_app: true,
  reason: null,
  running_agents: 0,
  ...overrides,
})

test('resolveUpdateView covers all in-app install states', () => {
  // idle
  const idle = flow.resolveUpdateView(baseInfo(), baseInstall({ state: 'idle' }))
  assert.equal(idle.mode, 'idle')
  assert.equal(idle.canInstallInApp, true)
  assert.equal(idle.primaryAction, 'download')
  assert.equal(idle.primaryLabelKey, 'update.downloadAndInstall')
  assert.equal(idle.showCancel, false)
  assert.equal(idle.showManualLink, false)

  // downloading determinate
  const dlDet = flow.resolveUpdateView(
    baseInfo(),
    baseInstall({ state: 'downloading', received: 5 * 1024 * 1024, total: 10 * 1024 * 1024 }),
  )
  assert.equal(dlDet.mode, 'downloading')
  assert.equal(dlDet.showCancel, true)
  assert.equal(dlDet.statusKey, 'update.downloading')
  assert.equal(dlDet.progress.indeterminate, false)
  assert.equal(dlDet.progress.percent, 50)
  assert.match(dlDet.progress.label, /5\.00 MB \/ 10\.0 MB \(50%\)/)

  // downloading indeterminate (total: null)
  const dlIndet = flow.resolveUpdateView(
    baseInfo(),
    baseInstall({ state: 'downloading', received: 2048, total: null }),
  )
  assert.equal(dlIndet.mode, 'downloading')
  assert.equal(dlIndet.progress.indeterminate, true)
  assert.equal(dlIndet.progress.percent, null)
  assert.equal(dlIndet.progress.label, '2.00 KB')

  // verifying
  const verifying = flow.resolveUpdateView(baseInfo(), baseInstall({ state: 'verifying' }))
  assert.equal(verifying.mode, 'verifying')
  assert.equal(verifying.statusKey, 'update.verifying')
  assert.equal(verifying.showCancel, false)
  assert.equal(verifying.progress.indeterminate, true)

  // ready
  const ready = flow.resolveUpdateView(baseInfo(), baseInstall({ state: 'ready', running_agents: 3 }))
  assert.equal(ready.mode, 'ready')
  assert.equal(ready.primaryAction, 'install')
  assert.equal(ready.primaryLabelKey, 'update.restartAndUpdate')
  assert.equal(ready.runningAgents, 3)

  // installing
  const installing = flow.resolveUpdateView(baseInfo(), baseInstall({ state: 'installing' }))
  assert.equal(installing.mode, 'installing')
  assert.equal(installing.statusKey, 'update.installing')
  assert.equal(installing.primaryAction, null)

  // error
  const err = flow.resolveUpdateView(
    baseInfo(),
    baseInstall({ state: 'error', error: { code: 'checksum_mismatch' } }),
  )
  assert.equal(err.mode, 'error')
  assert.equal(err.errorKey, 'update.error.checksum_mismatch')
  assert.equal(err.primaryAction, 'retry')
  assert.equal(err.primaryLabelKey, 'update.retry')
  assert.equal(err.showManualLink, true)
})

test('resolveUpdateView covers all non-in-app reasons and unverified fallback', () => {
  const reasons = [
    'dev_mode',
    'unverified',
    'platform',
    'unsupported_package',
    'not_writable',
    'translocated',
  ]
  for (const reason of reasons) {
    const view = flow.resolveUpdateView(
      baseInfo({ can_install_in_app: false, reason }),
      baseInstall({ can_install_in_app: false, reason }),
    )
    assert.equal(view.mode, 'manual')
    assert.equal(view.canInstallInApp, false)
    assert.equal(view.reasonKey, `update.reason.${reason}`)
    assert.equal(view.showManualLink, true)
    assert.equal(view.primaryAction, null)
  }

  // verified: false forces manual mode even if can_install_in_app is true
  const unverified = flow.resolveUpdateView(
    baseInfo({ verified: false, can_install_in_app: true, reason: null }),
    null,
  )
  assert.equal(unverified.mode, 'manual')
  assert.equal(unverified.canInstallInApp, false)
  assert.equal(unverified.reasonKey, 'update.reason.unverified')
  assert.equal(unverified.showManualLink, true)
})

test('errorKey covers all error codes and unknown fallback', () => {
  const codes = [
    'network',
    'too_large',
    'bad_redirect',
    'checksum_mismatch',
    'bad_package',
    'not_writable',
    'apply_failed',
    'cancelled',
  ]
  for (const code of codes) {
    assert.equal(flow.errorKey(code), `update.error.${code}`)
  }
  assert.equal(flow.errorKey(null), 'update.error.unknown')
  assert.equal(flow.errorKey('something_else'), 'update.error.unknown')
})

test('applyUpdateProgress reducer updates state incrementally and clears stale errors', () => {
  const s1 = flow.applyUpdateProgress(null, {
    type: 'update_progress',
    state: 'downloading',
    version: '1.2.0',
    received: 1024,
    total: 4096,
    error: null,
    can_install_in_app: true,
    reason: null,
    running_agents: 2,
  })
  assert.equal(s1.state, 'downloading')
  assert.equal(s1.version, '1.2.0')
  assert.equal(s1.received, 1024)
  assert.equal(s1.total, 4096)
  assert.equal(s1.can_install_in_app, true)
  assert.equal(s1.running_agents, 2)

  // error event
  const s2 = flow.applyUpdateProgress(s1, {
    type: 'update_progress',
    state: 'error',
    error: { code: 'network' },
  })
  assert.equal(s2.state, 'error')
  assert.equal(s2.error?.code, 'network')
  assert.equal(s2.version, '1.2.0')

  // retry clears error when event omits error or sets error: null
  const s3 = flow.applyUpdateProgress(s2, {
    type: 'update_progress',
    state: 'verifying',
    received: 4096,
    total: 4096,
  })
  assert.equal(s3.state, 'verifying')
  assert.equal(s3.error, null)
})

test('install velho (idle, sem versão, unverified) não sobrepõe o info verificado', () => {
  const view = flow.resolveUpdateView(
    baseInfo(),
    baseInstall({ state: 'idle', version: null, can_install_in_app: false, reason: 'unverified' }),
  )
  assert.equal(view.canInstallInApp, true)
  assert.equal(view.mode, 'idle')
  assert.equal(view.primaryLabelKey, 'update.downloadAndInstall')
  assert.equal(view.reasonKey, null)
})

test('isBetaVersion detecta sufixo de pré-lançamento', () => {
  const { isBetaVersion } = loadUpdateFlow()
  assert.equal(isBetaVersion('0.9.7-beta.1'), true)
  assert.equal(isBetaVersion('v1.0.0-rc1'), true)
  assert.equal(isBetaVersion('0.9.7'), false)
  assert.equal(isBetaVersion('0.9.7+build5'), false)
})
