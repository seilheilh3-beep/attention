import { readFileSync, watchFile, unwatchFile, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { homedir } from 'node:os'

const session = /^session-[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i

// Only the local desktop file may request a navigation. The page may report
// the ID DSH assigned to a blank chat, never ask the server to open one.
export function mountNavigation(ctx) {
  const home = process.env.DSH_HOME || join(homedir(), '.dsh')
  const path = join(home, 'attention-open.json')
  const ack = join(home, 'attention-open.ack')
  const waiters = new Set()
  let delivered

  function current() {
    try {
      const { action, sessionId, token, expires } = JSON.parse(readFileSync(path, 'utf8'))
      const life = expires - Date.now()
      if (!(life > 0 && life <= 30000 && /^[a-f0-9]{32}$/.test(token))) return
      if (action === 'new' && sessionId === undefined) return { action, token, expires }
      if (action === undefined && session.test(sessionId)) return { sessionId, token, expires }
    } catch { /* No pending navigation. */ }
  }

  function wake() {
    if (!waiters.size) return
    const request = current()
    if (!request || delivered === request.token) return
    delivered = request.token
    waiters.values().next().value(request)
  }

  ctx.effect(() => {
    watchFile(path, { interval: 300, persistent: false }, wake)
    return () => {
      unwatchFile(path, wake)
      for (const done of waiters) done()
    }
  })
  ctx.effect(() => ctx.webServer.register({
    kind: 'exact', auth: 'required', path: '/attention/open-session',
    handler(req, res, peer) {
      res.setHeader('Cache-Control', 'no-store')
      if (peer?.principal.kind !== 'owner' || req.headers['x-attention'] !== 'desktop' ||
          !['127.0.0.1', '::1', '::ffff:127.0.0.1'].includes(req.socket.remoteAddress)) {
        res.writeHead(403).end()
        return
      }
      if (req.method === 'POST') {
        const request = current()
        if (request && request.token === delivered && delivered === req.headers['x-attention-ack']) {
          const id = req.headers['x-attention-created']
          if (request.action === 'new') {
            if (typeof id !== 'string' || !session.test(id)) {
              res.writeHead(400).end()
              return
            }
            writeFileSync(ack, delivered + ':' + id, { mode: 0o600 })
          } else {
            writeFileSync(ack, delivered, { mode: 0o600 })
          }
        }
        res.writeHead(204).end()
        return
      }
      if (req.method !== 'GET' || waiters.size >= 4) {
        res.writeHead(400).end()
        return
      }
      return new Promise(resolve => {
        const timer = setTimeout(() => done(), 20000)
        function done(request) {
          if (!waiters.delete(done)) return
          clearTimeout(timer)
          if (!res.destroyed) {
            if (request) res.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify(request))
            else res.writeHead(204).end()
          }
          resolve()
        }
        res.once('close', () => done())
        waiters.add(done)
        wake()
      })
    },
  }))
}
