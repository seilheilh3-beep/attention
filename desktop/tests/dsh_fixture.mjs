// Only loaded by the integration test in a fresh, isolated DSH home.
function append(session, turn, letter) {
  const text = (role) => [{ type: 'text', text: role + letter }]
  const surface = { surfaceOp: 'append' }
  const step = 1
  session.append('turn/start', { turn })
  session.append('user/message', {
    id: 'u' + letter, role: 'user', source: { kind: 'user' }, content: text('Q'),
  }, surface)
  session.append('step/start', { turn, step })
  session.append('assistant/message', {
    turn, step, stream: [],
    message: {
      id: 'a' + letter, role: 'assistant', stopReason: 'stop', content: text('A'),
      source: { kind: 'model', provider: 'fixture', model: 'fixture' },
    },
  }, surface)
  session.append('step/end', { turn, step })
  session.append('turn/end', { turn, reason: { kind: 'completed' } })
}

export default {
  name: 'attention-fixture',
  inject: ['sessionController', 'sessions', 'appReady', 'appExit', 'agents', 'agentDefaultModel'],
  apply(ctx) {
    if (!process.env.ATTENTION_FIXTURE) return
    ctx.appReady.onReady(async () => {
      try {
        const id = process.env.ATTENTION_FIXTURE
        const seed = id === 'seed'
        const { sessionId } = seed
          ? await ctx.sessionController.create({ cwd: process.cwd() })
          : { sessionId: id }
        if (!seed) {
          await ctx.agents.resume({
            resumeSessionId: id, agentOptions: ctx.agentDefaultModel.currentSelection(),
          })
        }
        const session = ctx.sessions.get(sessionId)
        if (seed) ['A', 'B', 'C'].forEach((value, i) => append(session, i + 1, value))
        else append(session, 3, 'D')
        await ctx.sessions.flush(session)
        const messages = session.deriveMessages().map(m => m.content[0].text)
        console.log(JSON.stringify({ sessionId, messages }))
        ctx.appExit(0)
      } catch (err) {
        console.error(err)
        ctx.appExit(1)
      }
    })
  },
}
