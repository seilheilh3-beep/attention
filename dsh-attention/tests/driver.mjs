import assert from 'node:assert/strict'

export default {
  name: 'test-dsh-attention',
  inject: ['commands', 'pluginManager', 'sessions', 'agents', 'sessionController', 'workspaceRegistry', 'appReady', 'appExit'],
  apply(ctx) {
    ctx.appReady.onReady(async () => {
      try {
        const installed = process.env.TEST_BUNDLE === '1'
        const bundles = () => ctx.pluginManager.listBundles({ names: ['dsh-attention'] })
        if (installed) {
          const [info] = await bundles()
          assert(info.installed && info.enabled, JSON.stringify(info))
        }
        const group = await ctx.workspaceRegistry.create(process.cwd(), 'Test')
        const {sessionId} = await ctx.sessionController.create({ workspaceId: group.id })
        const agent = ctx.agents.get(sessionId)
        const command = async suffix => {
          const line = '/attention' + suffix
          const execution = await ctx.commands.execute(agent, line, [], new AbortController().signal)
          assert(execution, 'Missing command: ' + line)
          return execution.result
        }
        assert.equal((await command('')).kind, 'error')
        ;['A','B','C'].forEach((letter, i) => append(agent.session, i+1, letter))
        assert.equal((await command('')).kind, 'success')
        assert.equal((await command(' fork 5')).kind, 'error')
        assert.equal((await command(' fork 0')).kind, 'error')
        const result = await command(' fork 2')
        assert.equal(result.kind, 'success', result.text)
        const childId = result.text.split('\n').at(-1)
        assert.notEqual(childId,sessionId)
        assert(group.sessionIds.includes(sessionId))
        assert(group.sessionIds.includes(childId))
        const child=ctx.sessions.get(childId)
        const lines=s=>s.deriveMessages().map(m=>m.content[0].text)
        assert.deepEqual(lines(child),['QA','AA','QB','AB'])
        append(child,3,'D')
        await ctx.sessions.flush(child)
        await ctx.sessions.flush(agent.session)
        assert.deepEqual(lines(agent.session),['QA','AA','QB','AB','QC','AC'])
        assert.deepEqual(lines(child),['QA','AA','QB','AB','QD','AD'])
        if (installed) {
          await ctx.pluginManager.setBundleEnabled('dsh-attention', false)
          assert.equal((await bundles())[0].enabled, false)
          await ctx.pluginManager.setBundleEnabled('dsh-attention', true)
          assert.equal((await bundles())[0].enabled, true)
        }
        console.log(JSON.stringify({sessionId,childId,at:result.sourceEventSeq,group:group.sessionIds}))
        ctx.appExit(0)
      } catch(err) { console.error(err); ctx.appExit(1) }
    })
  }
}
