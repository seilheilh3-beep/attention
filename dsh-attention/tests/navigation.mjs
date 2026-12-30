import test from 'node:test'
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { tmpdir } from 'node:os'
import { runInNewContext } from 'node:vm'
import { mountNavigation } from '../navigation.js'

test('only the local owner can consume an address and acknowledge the matching request', async t => {
  const home = mkdtempSync(join(tmpdir(), 'attention-nav-'))
  const original = process.env.DSH_HOME
  process.env.DSH_HOME = home
  const actions = []
  t.after(() => {
    for (const dispose of actions.reverse()) dispose()
    if (original === undefined) delete process.env.DSH_HOME
    else process.env.DSH_HOME = original
    rmSync(home, { recursive: true })
  })
  let route
  mountNavigation({
    webServer: { register(spec) { route = spec; return () => {} } },
    effect(start) { actions.push(start()) },
  })
  assert.equal(route.auth, 'required')
  async function call(method, token, kind = 'owner', remoteAddress = '127.0.0.1', created) {
    const res = Object.assign(new EventEmitter(), {
      setHeader() {},
      writeHead(status) { this.status = status; return this },
      end(body) { this.body = body },
    })
    await route.handler({
      method, socket: { remoteAddress },
      headers: { 'x-attention': 'desktop', 'x-attention-ack': token, 'x-attention-created': created },
    }, res, { principal: { kind } })
    return res
  }
  const address = join(home, 'attention-open.json')
  const ack = join(home, 'attention-open.ack')
  const request = {
    sessionId: 'session-12345678-1234-1234-1234-123456789abc',
    token: 'a'.repeat(32), expires: Date.now() + 20000,
  }
  writeFileSync(address, JSON.stringify(request))
  assert.equal((await call('GET', null, 'guest')).status, 403)
  assert.equal((await call('GET', null, 'owner', '192.0.2.1')).status, 403)
  assert.deepEqual(JSON.parse((await call('GET')).body), request)
  await call('POST', 'b'.repeat(32))
  assert.equal(existsSync(ack), false)
  await call('POST', request.token)
  assert.equal(readFileSync(ack, 'ascii'), request.token)
  const blank = { action: 'new', token: 'd'.repeat(32), expires: Date.now() + 20000 }
  writeFileSync(address, JSON.stringify(blank))
  assert.deepEqual(JSON.parse((await call('GET')).body), blank)
  assert.equal((await call('POST', blank.token, 'owner', '::1', '../fake')).status, 400)
  assert.equal(readFileSync(ack, 'ascii'), request.token)
  await call('POST', blank.token, 'owner', '::1', request.sessionId)
  assert.equal(readFileSync(ack, 'ascii'), blank.token + ':' + request.sessionId)
  writeFileSync(address, JSON.stringify({ ...request, token: 'c'.repeat(32), expires: Date.now() - 1 }))
  const pending = call('GET')
  actions.shift()()
  assert.equal((await pending).status, 204)
})

test('new chat opens the active DSH workspace and reports only the actual blank ID', async () => {
  const requests = []
  const id = 'session-12345678-1234-1234-1234-123456789abc'
  const { promise, resolve } = Promise.withResolvers()
  const workspace = {
    selection: { getSnapshot: () => ({ sessionId: 'active' }) },
    async openWorkspace(key, opened) { requests.push(key); opened(id) },
  }
  let client
  runInNewContext(readFileSync(new URL('../lib/client.js', import.meta.url), 'utf8'), {
    window: { __ModuleLoader__: { load: mod => { client = mod.factory() } } },
    AbortController, setTimeout,
    async fetch(url, options) {
      if (options.method === 'POST') {
        resolve(options.headers)
        return { status: 204 }
      }
      return { ok: true, json: () => ({ action: 'new', token: 'abc', expires: Date.now() + 20000 }) }
    },
  })
  const items = [{ workspaceId: 'other', sessionIds: [] }, { workspaceId: 'here', sessionIds: ['active'] }]
  const list = { getSnapshot: () => ({ phase: 'ready', items }) }
  const stop = client.apply({ uiWorkspace: workspace, workspaces: { list }, sessions: { list } })
  const receipt = await promise
  stop()
  assert.deepEqual(requests, ['here'])
  assert.equal(receipt['X-Attention-Ack'], 'abc')
  assert.equal(receipt['X-Attention-Created'], id)
})
