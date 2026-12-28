// DSH Host plugin. Accept exactly one request, with no socket or prompt interface.
export async function forkAtTurn(ctx, { sessionId, turn, atSeq }) {
  if (typeof sessionId !== 'string' || !/^session-[a-f0-9-]{36}$/i.test(sessionId)
      || !Number.isSafeInteger(turn) || turn < 1 || !Number.isSafeInteger(atSeq) || atSeq < 0) {
    throw new Error('Invalid source or turn')
  }
  const source = await ctx.sessionQuery.observeSession(sessionId)
  try {
    const end = source.events[atSeq]
    if (source.header.id !== sessionId || source.header.origin === 'subagent'
        || end?.seq !== atSeq || end.type !== 'turn/end'
        || end.data.turn !== turn || end.data.reason?.kind !== 'completed') {
      throw new Error('Source no longer matches the selected completed turn')
    }
  } finally {
    source[Symbol.dispose]()
  }
  const { sessionId: child } = await ctx.sessionController.fork({
    sessionId, atSeq, allowMigration: false,
  })
  try {
    const session = ctx.sessions.get(child)
    if (!session || !await ctx.sessions.flush(session)) throw new Error('No writer')
  } catch {
    return { child, error: 'flush-failed' }
  }
  return { child, sessionId, turn, atSeq }
}

export default {
  name: 'attention-bridge',
  inject: ['sessionController', 'sessions', 'sessionQuery', 'appReady', 'appExit', 'profileContext'],
  apply(ctx) {
    const request = process.env.ATTENTION_DSH_FORK
    if (!request || ctx.profileContext.name !== 'sdk-preset') return
    ctx.appReady.onReady(async () => {
      let result
      try {
        result = await forkAtTurn(ctx, JSON.parse(request))
      } catch (err) {
        result = { error: err.code || 'fork-failed', child: err.details?.childId }
      }
      process.stdout.write('attention-fork ' + JSON.stringify(result) + '\n',
        () => ctx.appExit(result.error ? 1 : 0))
    })
  },
}
