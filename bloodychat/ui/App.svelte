<script>
  import { onMount, tick } from 'svelte'
  let actor = $state(localStorage.actor || '')
  let name = $state('')
  let room = $state(localStorage.room || 'general')
  let rooms = $state([])
  let data = $state(null)
  let draft = $state('')
  let newRoom = $state('')
  let error = $state('')
  let offline = $state(true)
  let busy = $state(false)
  let drawer = $state(false)
  let loaded = $state(false)
  let modal = $state(),
    people = $state(),
    feed = $state(),
    input = $state(),
    pending
  let socket, retry, deadline
  let online = $state([])
  let typing = $state([])
  let core = $state(0)
  let lastTyping = 0
  let pause
  function signal(active) {
    clearTimeout(pause)
    if (!socket || socket.readyState !== WebSocket.OPEN || offline || !data?.members) return
    const now = performance.now()
    if (active) pause = setTimeout(() => signal(false), 2200)
    if (active ? lastTyping && now - lastTyping < 900 : !lastTyping) return
    lastTyping = active ? now : 0
    socket.send(JSON.stringify({ typing: active }))
  }
  function resetPresence() {
    clearTimeout(pause)
    lastTyping = 0
    online = []
    typing = []
    core = 0
  }
  let failures = 0
  let firstVisit = false

  async function api(op, fields = {}) {
    const res = await fetch('/api', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ op, actor, room, ...fields }),
      signal: AbortSignal.timeout(6000),
    })
    if (!res.ok) throw Error('Server unavailable')
    return res.json()
  }

  function disconnect() {
    resetPresence()
    clearTimeout(retry)
    clearTimeout(deadline)
    const previous = socket
    socket = null
    previous?.close()
  }

  function connect() {
    disconnect()
    if (!actor) return
    offline = true
    const ws = new WebSocket(`ws://${location.host}/live`)
    socket = ws
    deadline = setTimeout(() => ws.close(), 8000)
    ws.onopen = () => {
      if (socket === ws) ws.send(JSON.stringify({ actor, room, signals: true }))
    }
    ws.onclose = () => {
      if (socket !== ws) return
      socket = null
      resetPresence()
      clearTimeout(deadline)
      offline = true
      const delay = Math.min(8000, 250 * 2 ** failures++)
      retry = setTimeout(connect, delay + (Math.random() * delay) / 4)
    }
    // Preserve frame order even if an oversized snapshot needs a one-time HTTP read.
    let chain = Promise.resolve()
    ws.onmessage = ({ data: raw }) => {
      chain = chain.then(() => applyFrame(raw)).catch(() => ws.close())
    }
    async function applyFrame(raw) {
      if (socket !== ws) return
      const update = JSON.parse(raw)
      if (typeof update.available === 'boolean') {
        offline = !update.available
        if (offline) resetPresence()
        return
      }
      if (update.presence) {
        if (update.presence.room === room && data?.members) {
          online = update.presence.online.filter((who) => data.members.includes(who))
          typing = update.presence.typing.filter((who) => who !== actor && online.includes(who))
          core = update.core
        }
        return
      }
      if (update.resync) {
        const [names, state] = await Promise.all([api('list'), api('read')])
        if (socket !== ws) return
        update.rooms = names
        update.state = state
      }
      const scroll = !feed || feed.scrollHeight - feed.scrollTop - feed.clientHeight < 75
      if (update.state) {
        clearTimeout(deadline)
        failures = 0
        offline = false
        loaded = true
        rooms = update.rooms
        data = update.state
        if (!data.members) {
          resetPresence()
          people?.close()
        } else {
          online = online.filter((who) => data.members.includes(who))
          typing = typing.filter((who) => online.includes(who))
        }
        if (firstVisit) {
          firstVisit = false
          if (!rooms.length) await act('create', 'general')
        }
      } else if (update.created) {
        if (!rooms.includes(update.created)) rooms.push(update.created)
      } else if (update.message && data?.members && update.message.sequence > data.revision) {
        data.messages.push(update.message)
        data.revision = update.message.sequence
      }
      if (scroll) {
        await tick()
        feed?.scrollTo(0, feed.scrollHeight)
      }
    }
  }

  onMount(() => {
    connect()
    return disconnect
  })

  function select(next) {
    room = next
    localStorage.room = room
    drawer = false
    draft = ''
    error = ''
    data = null
    loaded = false
    connect()
  }

  async function earlier() {
    if (busy || offline || !data?.more) return
    const current = data
    busy = true
    try {
      const first = current.messages[0]
      const page = await api('earlier', { expected: first.sequence, author: first.actor, id: first.id })
      if (current !== data) return
      if (!page.messages) throw Error()
      const height = feed.scrollHeight
      data.messages.unshift(...page.messages)
      data.more = page.more
      await tick()
      feed.scrollTop += feed.scrollHeight - height
    } catch {
      error = 'Could not load earlier messages.'
    } finally {
      busy = false
    }
  }

  async function act(op, target = room) {
    if (busy || offline || !loaded) return
    busy = true
    error = ''
    try {
      const fields = { room: target, expected: op === 'create' ? 0 : data?.revision || 0 }
      if (op === 'post') {
        signal(false)
        const body = draft.trim()
        if (!body) return
        if (new TextEncoder().encode(body).length > 4096) {
          error = 'Message is over 4 KB.'
          return
        }
        const key = JSON.stringify([actor, room, body])
        if (pending?.key !== key) pending = { key, id: crypto.randomUUID() }
        Object.assign(fields, { body, id: pending.id })
      }
      const result = await api(op, fields)
      if (['ok', 'duplicate', 'already_joined'].includes(result.status)) {
        if (op === 'post') {
          draft = ''
          pending = null
        }
        if (op === 'create') {
          modal?.close()
          newRoom = ''
          select(target)
        }
        if (op === 'leave') people.close()
      } else {
        if (result.status === 'conflict') connect()
        error =
          op === 'create'
            ? 'That room already exists. Choose another name.'
            : result.status === 'conflict'
              ? 'Room updated. Check the latest messages and try again.'
              : 'Could not complete that action.'
      }
    } catch {
      error = 'No response. Please retry.'
    } finally {
      busy = false
      await tick()
      if (op === 'post') {
        feed?.scrollTo(0, feed.scrollHeight)
        input?.focus()
      }
    }
  }

  function enter(e) {
    e.preventDefault()
    actor = name.trim()
    localStorage.actor = actor
    firstVisit = true
    connect()
  }
</script>

{#snippet drop()}
  <svg class="drop" viewBox="0 0 64 72" aria-hidden="true">
    <path fill="#f54260" d="M32 2C27 3 4 32 4 43a28 27 0 0 0 56 0C60 32 37 3 32 2Z" />
    <path
      d="M15 39q1-5 7-12"
      fill="none"
      stroke="#ff9bad"
      stroke-width="5"
      stroke-linecap="round"
    />
    <g fill="#461733"
      ><ellipse cx="24" cy="43" rx="2.8" ry="4" /><ellipse cx="40" cy="43" rx="2.8" ry="4" /></g
    >
    <path
      d="M28 50q4 5 8 0"
      fill="none"
      stroke="#461733"
      stroke-width="2.5"
      stroke-linecap="round"
    />
  </svg>
{/snippet}
{#snippet avatar(user)}
  <span class={'avatar tone' + (user.charCodeAt(0) % 5)}>{user[0].toUpperCase()}</span>
{/snippet}

{#if !actor}
  <main class="entry">
    <form class="card" onsubmit={enter}>
      <div class="art"><span>✦</span>{@render drop()}<span>✦</span></div>
      <h1>BloodyChat</h1>
      <p>Pick a name to chat on this machine.</p>
      <label
        >Your name<input
          required
          maxlength="64"
          pattern="[A-Za-z0-9_\-]+"
          title="Use letters, numbers, dashes or underscores"
          placeholder="e.g. ada"
          bind:value={name}
        /></label
      >
      <button class="primary">Enter chat <span>→</span></button>
      <small>Local demo · Names are not verified</small>
    </form>
  </main>
{:else}
  <main class="shell">
    {#if drawer}<button class="shade" aria-label="Close rooms" onclick={() => (drawer = false)}
      ></button>{/if}
    <aside class={{ drawer }}>
      <div class="brand">{@render drop()} BloodyChat</div>
      <div class="section">
        Rooms<button
          class="icon"
          aria-label="Create room"
          onclick={() => {
            error = ''
            modal.showModal()
          }}>+</button
        >
      </div>
      <nav>
        {#each rooms as r (r)}
          <button class={{ active: r === room }} disabled={busy} onclick={() => select(r)}
            ><b>#</b>{r}</button
          >
        {/each}
      </nav>
      <button
        class="account"
        title="Switch name"
        disabled={busy}
        onclick={() => {
          localStorage.removeItem('actor')
          location.reload()
        }}
      >
        {@render avatar(actor)}<span><strong>{actor}</strong><small>Switch name</small></span><b
          >⇄</b
        >
      </button>
    </aside>
    <section>
      <header>
        <button class="menu icon" aria-label="Show rooms" onclick={() => (drawer = true)}>☰</button
        >
        <b>#</b>
        <h2>{room}</h2>
        {#if data?.members}
          <button class="members" onclick={() => people.showModal()}>
            <svg
              width="18"
              height="18"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="1.8"
              aria-hidden="true"
              ><circle cx="9" cy="8" r="3.5" /><path
                d="M2 20v-1a7 6 0 0 1 14 0v1M15 5a4 4 0 0 1 0 7m3 2q4 1 4 6"
              /></svg
            >
            <span>{data.members.length} {data.members.length === 1 ? 'member' : 'members'}</span>
            {#if online.length}
              <span class="online" data-core={core}>{online.length} online</span>
            {/if}
          </button>
        {/if}
      </header>
      {#if offline}<p class="error" role="status">Reconnecting…</p>{/if}
      <div class="feed" bind:this={feed}>
        {#if loaded}
          <div class={['welcome', { empty: !data?.messages?.length }]}>
            {@render drop()}
            <h2>Welcome to #{room}</h2>
            {#if data?.more}
              <button class="primary" disabled={busy || offline} onclick={earlier}>Load earlier messages</button>
            {:else if data?.messages}
              <p>
                {data.messages.length
                  ? 'This is the start of the conversation.'
                  : 'No messages yet. Say hello!'}
              </p>
            {:else}
              <p>Join the room to see its messages.</p>
              <button
                class="primary"
                disabled={busy || offline}
                onclick={() => act(rooms.includes(room) ? 'join' : 'create')}
                >{rooms.includes(room) ? 'Join' : 'Create'} room</button
              >
            {/if}
          </div>
          {#each data?.messages || [] as m (m.sequence)}
            <article>
              {@render avatar(m.actor)}
              <div>
                <strong>{m.actor}</strong>{#if m.actor === actor}<em>you</em>{/if}
                <div class="body">{m.body}</div>
              </div>
            </article>
          {/each}
        {/if}
      </div>
      {#if error}<p role="alert" class="error">{error}</p>{/if}
      {#if data?.members}
        <form
          class="compose"
          onsubmit={(e) => {
            e.preventDefault()
            act('post')
          }}
        >
          <textarea
            rows="2"
            bind:this={input}
            aria-label="Message"
            placeholder={'Message #' + room}
            bind:value={draft}
            oninput={(e) => signal(Boolean(e.currentTarget.value.trim()))}
            onblur={() => signal(false)}
            readonly={busy}
            onkeydown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
                e.preventDefault()
                act('post')
              }
            }}></textarea>
          <button
            class="send"
            disabled={busy || offline || !draft.trim()}
            aria-label="Send message"
          >
            <svg
              width="21"
              height="21"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-linecap="round"
              stroke-linejoin="round"
              stroke-width="2"
              aria-hidden="true"><path d="M12 20V4m-7 7 7-7 7 7" /></svg
            >
          </button>
        </form>
        <footer>
          <span class={{ offline }}>{offline ? 'Offline' : 'Connected'}</span>
          <div class="activity" aria-live="polite">
            {#if typing.length}
              <strong>{typing.join(', ')} {typing.length === 1 ? 'is' : 'are'} typing…</strong>
            {:else}
              Enter to send · Shift + Enter for a new line
            {/if}
          </div>
        </footer>
      {/if}
    </section>
  </main>
  <dialog bind:this={modal}>
    <form
      onsubmit={(e) => {
        e.preventDefault()
        act('create', newRoom)
      }}
    >
      <h2>Create a room</h2>
      <label
        >Room name<input
          required
          pattern="[A-Za-z0-9_\-]+"
          maxlength="64"
          bind:value={newRoom}
          placeholder="design"
        /></label
      >
      {#if error}<p class="error">{error}</p>{/if}
      <div class="actions">
        <button type="button" onclick={() => modal.close()}>Cancel</button><button
          class="primary"
          disabled={busy || offline}>Create</button
        >
      </div>
    </form>
  </dialog>
  <dialog bind:this={people}>
    <h2>Members</h2>
    {#each data?.members || [] as user (user)}<div class="person">
        {@render avatar(user)}{user}
        {#if online.includes(user)}<small class="online">Online</small>{/if}
      </div>{/each}
    <div class="actions">
      <button disabled={busy || offline} onclick={() => act('leave')}>Leave room</button><button
        class="primary"
        onclick={() => people.close()}>Done</button
      >
    </div>
  </dialog>
{/if}
