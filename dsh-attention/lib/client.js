// Classic DSH browser module. Keep this dependency-free for offline installs.
window.__ModuleLoader__.load({
  id: 'dsh-attention',
  factory: () => ({
    inject: ['uiWorkspace', 'workspaces', 'sessions'],
    apply(ctx) {
      const controller = new AbortController()
      const signal = controller.signal
      const route = 'attention/open-session'
      const headers = { 'X-Attention': 'desktop' }
      async function openBlank(expires) {
        // On cold start the workspace selection is restored asynchronously.
        const ui = ctx.uiWorkspace
        while (!signal.aborted && Date.now() < expires) {
          const list = ctx.workspaces.list.getSnapshot()
          if (list.phase === 'ready' && ctx.sessions.list.getSnapshot().phase === 'ready') {
            const current = ui.selection.getSnapshot().sessionId
            const workspace = list.items.find(item => item.sessionIds.includes(current))
              ?? (list.items.length === 1 ? list.items[0] : undefined)
            if (workspace) {
              // Same blank-session operation as DSH's sidebar. Its callback
              // identifies the actual draft even if DSH reused an empty one.
              let created
              await ui.openWorkspace(workspace.workspaceId, id => { created = id })
              return created
            }
          }
          await new Promise(resolve => setTimeout(resolve, 200))
        }
      }
      async function listen() {
        while (!signal.aborted) {
          try {
            const response = await fetch(route, { headers, signal, cache: 'no-store' })
            if (response.status === 204) continue
            if (!response.ok) throw new Error('Navigation unavailable')
            const { action, sessionId, token, expires } = await response.json()
            if (signal.aborted || expires <= Date.now()) continue
            const receipt = { ...headers, 'X-Attention-Ack': token }
            if (action === 'new') {
              const id = await openBlank(expires)
              if (!id || signal.aborted || expires <= Date.now()) continue
              receipt['X-Attention-Created'] = id
            } else {
              ctx.uiWorkspace.openSession(sessionId)
            }
            await fetch(route, {
              method: 'POST', signal, headers: receipt,
            })
          } catch {
            if (!signal.aborted) await new Promise(resolve => setTimeout(resolve, 3000))
          }
        }
      }
      void listen()
      return () => controller.abort()
    },
  }),
})
