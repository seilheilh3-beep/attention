// DSH owns the current session, its workspace and all persistence.
import { mountNavigation } from './navigation.js'
export const name = 'attention-conversation'
export const inject = ['commands', 'sessionController', 'sessionQuery', 'sessions']

const usage = '发送 /attention fork 2 可保留到第 2 轮回答，并新建独立会话。'
const error = text => ({ kind: 'error', text })

async function completedTurns(ctx, id) {
  const source = await ctx.sessionQuery.observeSession(id)
  try {
    if (source.header.id !== id || source.header.origin === 'subagent') return []
    return source.events
      .filter(e => e.type === 'turn/end' && e.data.reason?.kind === 'completed')
      .map(e => ({ turn: e.data.turn, seq: e.seq }))
  } finally {
    source[Symbol.dispose]()
  }
}

export function apply(ctx) {
  ctx.inject(['webServer'], mountNavigation)
  const busy = new Set()
  ctx.commands.register({
    name: 'attention',
    description: '查看已完成轮次，或从指定轮次分叉到新会话',
    input: { hint: 'fork <轮次>' },
    async handler({ agent, rawInput, signal }) {
      const id = agent.session.id
      const input = rawInput.trim()
      const match = /^fork\s+([1-9]\d*)$/.exec(input)
      if (input && !match) return error(usage)
      if (busy.has(id)) return error('正在处理这段会话，请稍候。')
      busy.add(id)
      let child
      try {
        const turns = await completedTurns(ctx, id)
        if (!turns.length) return error('当前会话还没有可分叉的完整问答。')
        if (!match) {
          const recent = turns.slice(-8).map(t => t.turn).join('、')
          return { kind: 'success', text: '最近完成的轮次为 ' + recent + '。\n' + usage }
        }
        const selected = turns.find(t => String(t.turn) === match[1])
        if (!selected) return error('未找到这一轮的完整回答。发送 /attention 可查看最近轮次。')
        if (signal.aborted) return error('已取消分叉。')
        const result = await ctx.sessionController.fork({
          sessionId: id, atSeq: selected.seq, allowMigration: false,
        })
        child = result.sessionId
        const session = ctx.sessions.get(child)
        if (!session || !await ctx.sessions.flush(session)) throw new Error('flush')
        // DSH persists this result as command/done, outside the model transcript.
        // Keep the child ID on its own final line for the optional board reader.
        return {
          kind: 'success',
          sourceEventSeq: selected.seq,
          text: '已从第 ' + selected.turn + ' 轮分叉。当前窗口仍是原会话。\n' + child,
        }
      } catch (failure) {
        const created = child || failure.details?.sessionId
        if (created && created !== id) return error('分支可能已创建，请先核对，避免重复操作。\n' + created)
        return error('未能确认分叉。请先检查 DSH 会话列表和插件版本。')
      } finally {
        busy.delete(id)
      }
    },
  })
}
