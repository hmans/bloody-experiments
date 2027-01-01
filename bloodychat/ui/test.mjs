import { randomBytes } from 'node:crypto'
import { chromium } from 'playwright'
import { spawn } from 'node:child_process'
import { mkdtempSync, copyFileSync, mkdirSync, rmSync, readFileSync } from 'node:fs'
import { once } from 'node:events'
import { request } from 'node:http'
import { setTimeout as delay } from 'node:timers/promises'
import assert from 'node:assert/strict'
import { resolve } from 'node:path'
const temp = mkdtempSync(resolve('../../.context/isolated-'))
const port = (process.env.GEORDI_PORT || "21860")
const url = 'http://127.0.0.1:' + port
const errors = []
const split = process.argv.includes('--split')
const dbPort = String(Number(port) + 1)
const secondPort = split ? String(Number(port) + 2) : port
let browser, server, bloodstream, second
async function ready(proc) {
  const started = await Promise.race([
    once(proc.stdout, 'data').then(() => true),
    once(proc, 'exit').then(() => false),
  ])
  assert(started, 'server failed to start')
}
async function startBloodstream() {
  bloodstream = spawn('./bloodstream-server', ['data', dbPort], {
    cwd: temp,
    stdio: ['ignore', 'pipe', 'inherit'],
  })
  await ready(bloodstream)
}
async function stopBloodstream() {
  if (bloodstream?.exitCode === null && !bloodstream.signalCode) {
    bloodstream.kill('SIGKILL')
    await once(bloodstream, 'exit')
  }
}
const apiCalls = []
const frames = new Map()
async function command(payload, origin = url) {
  const res = await fetch(origin + '/api', {
    method: 'POST',
    headers: { Origin: origin, 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  assert.equal(res.status, 200)
  return res.json()
}
function handshake(headers) {
  return new Promise((resolve, reject) => {
    const req = request(url + '/live', {
      headers: {
        Connection: 'Upgrade',
        Upgrade: 'websocket',
        Origin: url,
        'Sec-WebSocket-Key': randomBytes(16).toString('base64'),
        'Sec-WebSocket-Version': '13',
        ...headers,
      },
    })
    req.on('response', (r) => {
      r.resume()
      resolve(r.statusCode)
    })
    req.on('upgrade', (_, sock) => {
      sock.destroy()
      resolve(101)
    })
    req.on('error', reject)
    req.end()
  })
}
async function start() {
  server = spawn('./bloodychat', ['web', split ? '127.0.0.1:' + dbPort : 'data', port], {
    cwd: temp,
    stdio: ['ignore', 'pipe', 'inherit'],
  })
  await ready(server)
}
async function stop() {
  if (server?.exitCode === null && !server.signalCode) {
    server.kill()
    await once(server, 'exit')
  }
}
async function page(width, name, onPort = port) {
  const origin = 'http://127.0.0.1:' + onPort
  const p = await browser.newPage({ viewport: { width, height: 760 } })
  p.setDefaultTimeout(5000)
  p.on('pageerror', (e) => {
    errors.push(e.message)
    console.log(e.message)
  })
  p.on('console', (m) => {
    if (m.type() === 'error') console.log(m.text().slice(0, 200))
  })
  frames.set(p, [])
  p.on('websocket', (ws) => {
    assert.equal(ws.url(), 'ws://127.0.0.1:' + onPort + '/live')
    ws.on('framereceived', (frame) => {
      const update = JSON.parse(frame.payload)
      if (!update.presence) frames.get(p).push(update)
    })
  })
  p.on('request', (req) => {
    if (req.url() === origin + '/api') apiCalls.push(req.postDataJSON().op)
  })
  await p.goto(origin)
  assert.equal(await p.title(), 'BloodyChat')
  await p.getByRole('heading', { name: 'BloodyChat', exact: true }).waitFor()
  if (width > 600) await p.screenshot({ path: '../../.context/web-entry.png' })
  await p.getByLabel('Your name').fill(name)
  await p.getByText('Enter chat').click()
  return p
}
async function post(p, body) {
  const box = p.getByLabel('Message', { exact: true })
  await box.fill(body)
  await box.press('Enter')
  await p.getByText(body, { exact: true }).waitFor()
}
try {
  copyFileSync(split ? '../../bin/bloodychat' : '../bloodychat', temp + '/bloodychat')
  mkdirSync(temp + '/data')
  if (split) {
    copyFileSync('../../bin/bloodstream-server', temp + '/bloodstream-server')
    await startBloodstream()
    second = spawn('./bloodychat', ['web', '127.0.0.1:' + dbPort, secondPort], {
      cwd: temp,
      stdio: ['ignore', 'pipe', 'inherit'],
    })
    await ready(second)
  }
  await start()
  for (const name of ['index.html', 'app.js', 'app.css']) {
    const res = await fetch(url + '/' + (name === 'index.html' ? '' : name))
    assert.equal(res.status, 200)
    assert.deepEqual(Buffer.from(await res.arrayBuffer()), readFileSync('dist/' + name))
  }
  assert.equal(
    (
      await fetch(url + '/api', {
        method: 'POST',
        headers: { Origin: 'https://example.org', 'Content-Type': 'application/json' },
        body: '{}',
      })
    ).status,
    403,
  )
  assert.equal(await handshake({ Origin: 'https://example.org' }), 403)
  assert.equal(await handshake({ Host: 'example.org' }), 403)
  assert.equal(await handshake({ 'Sec-WebSocket-Key': 'invalid' }), 400)
  browser = await chromium.launch(process.env.CHROME_CHANNEL ? { channel: process.env.CHROME_CHANNEL } : {})
  const a = await page(1080, 'Ada')
  await post(a, 'Is this running from just one file?')
  const b = await page(390, 'Lin', secondPort)
  await b.getByText('Join room', { exact: true }).click()
  await post(b, 'Yep! Even the little droplet. 🩸')
  await a.getByText('Yep!', { exact: false }).waitFor()
  assert.equal(frames.get(a).at(-1).message.body, 'Yep! Even the little droplet. 🩸')
  const before = apiCalls.length
  await delay(4000)
  assert.equal(apiCalls.length, before, 'idle tabs made API requests')
  assert(!apiCalls.includes('read') && !apiCalls.includes('list'))
  await post(a, 'Hello from BloodyChat.')
  await b.getByText('Hello from BloodyChat.').waitFor()
  await a.screenshot({ path: '../../.context/web-chat.png' })
  await b.screenshot({ path: '../../.context/web-mobile.png' })
  await b.getByText('2 members').click()
  await b.getByText('Leave room').click()
  await b.getByText('Join room', { exact: true }).waitFor()
  await a.getByText('1 member', { exact: true }).waitFor()
  await a.getByText('1 online', { exact: true }).waitFor()
  const previous = frames.get(a).length
  const postRequest = {
    op: 'post',
    actor: 'Ada',
    room: 'general',
    id: 'manual',
    expected: frames.get(b).at(-1).state.revision,
    body: 'Members only',
  }
  const ack = await command(postRequest)
  assert.equal(ack.status, 'ok')
  await a.getByText('Members only').waitFor()
  assert.equal((await command(postRequest)).status, 'duplicate')
  assert.equal((await command({ ...postRequest, id: 'late' })).status, 'conflict')
  await delay(300)
  assert.equal(frames.get(a).length, previous + 1)
  assert(!JSON.stringify(frames.get(b)).includes('Members only'))
  await a.getByLabel('Create room').click()
  await a.getByLabel('Room name').fill('design')
  await a.getByRole('button', { name: 'Create', exact: true }).click()
  await a.getByPlaceholder('Message #design').waitFor()
  await post(a, '<b>Plain text</b>')
  await b.getByLabel('Show rooms').click()
  await b.getByRole('button', { name: /design/ }).waitFor()
  await b.getByRole('button', { name: /general/ }).click()
  await stop()
  await a.getByText('Reconnecting…').waitFor()
  if (split) {
    await stopBloodstream()
    await startBloodstream()
  }
  await start()
  const missing = await command({
    op: 'post',
    actor: 'Ada',
    room: 'design',
    id: 'offline',
    expected: frames.get(a).at(-1).message.sequence,
    body: 'Back after restart',
  })
  assert.equal(missing.status, 'ok')
  await a.getByText('Back after restart').waitFor()
  await a.getByText('Connected', { exact: true }).waitFor()
  assert.equal(await a.getByText('Back after restart').count(), 1)
  await a.getByText('<b>Plain text</b>').waitFor()
  await a.getByRole('button', { name: /general/ }).click()
  await a.getByText('Hello from BloodyChat.').waitFor()
  if (split) {
    await stopBloodstream()
    const failed = await fetch(url + '/api', {
      method: 'POST',
      headers: { Origin: url, 'Content-Type': 'application/json' },
      body: JSON.stringify({
        ...postRequest,
        id: 'down',
        expected: ack.revision,
        body: 'Must not appear',
      }),
    }).catch((e) => {
      if (e.cause?.code !== 'ECONNREFUSED' && e.cause?.code !== 'ECONNRESET') throw e
    })
    if (failed) assert.equal(failed.status, 503)
    await a.getByText('Reconnecting…').waitFor()
    await startBloodstream()
    await a.getByText('Connected', { exact: true }).waitFor()
    assert.equal(await a.getByText('Must not appear').count(), 0)
    await post(a, 'Survived the Bloodstream restart')
    const target = frames.get(a).at(-1).message.sequence
    for (let i = 0; i < 100 && frames.get(b).at(-1)?.state?.revision !== target; i++)
      await delay(50)
    assert.equal(frames.get(b).at(-1).state.revision, target)
    await b.getByText('Join room', { exact: true }).click()
    await b.getByText('Survived the Bloodstream restart').waitFor()
    await post(b, 'Back on the second server')
    await a.getByText('Back on the second server').waitFor()
    await raceServers(a, b)
    console.log('Both BloodyChat instances resumed live delivery after Bloodstream restart')
  }
  assert.deepEqual(errors, [])
  console.log(
    'WebSocket delivery, no idle API calls, isolation, duplicate suppression and automatic reconnect passed',
  )
} finally {
  await browser?.close()
  if (second?.exitCode === null && !second.signalCode) {
    second.kill()
    await once(second, 'exit')
  }
  await stop()
  await stopBloodstream()
  rmSync(temp, { recursive: true })
}

async function raceServers(a, b) {
  const other = 'http://127.0.0.1:' + secondPort
  const read = { op: 'read', actor: 'Ada', room: 'general' }
  const same = async (room = 'general') => {
    const [left, right] = await Promise.all(
      [url, other].map((origin) => command({ ...read, room }, origin)),
    )
    assert.deepEqual(left, right)
    return left
  }
  const msg = { ...read, op: 'post', expected: (await same()).revision, body: 'Race', id: 'race' }
  const race = async (left, right) => Promise.all([command(left), command(right, other)])
  const statuses = (rs) => rs.map((r) => r.status).sort()
  const winners = await race(msg, { ...msg, id: 'other' })
  assert.deepEqual(statuses(winners), ['conflict', 'ok'])
  const retry = { ...msg, id: 'same', expected: (await same()).revision }
  assert.deepEqual(statuses(await race(retry, retry)), ['duplicate', 'ok'])
  const room = await same()
  assert.equal(room.messages.filter((m) => m.id === 'same').length, 1)
  const independent = await race(
    { ...msg, id: 'another', expected: room.revision },
    { ...msg, room: 'design', expected: (await same('design')).revision },
  )
  assert.deepEqual(statuses(independent), ['ok', 'ok'])
  await same('design')
  // Put leave and post into one catch-up page. The second server must
  // project the leave before it routes the post to its browser.
  second.kill('SIGSTOP')
  try {
    let rev = independent[0].revision
    for (let i = 0; i < 70; i++) {
      const ack = await command({ ...msg, id: 'burst' + i, body: 'burst ' + i, expected: rev })
      assert.equal(ack.status, 'ok')
      rev = ack.revision
    }
    const left = await command({ ...read, actor: 'Lin', op: 'leave', expected: rev })
    assert.equal(left.status, 'ok')
    assert.equal(
      (await command({ ...msg, id: 'private', body: 'After leave', expected: left.revision }))
        .status,
      'ok',
    )
  } finally {
    second.kill('SIGCONT')
  }
  await b.getByText('Join room', { exact: true }).waitFor()
  await a.getByText('After leave', { exact: true }).waitFor()
  await same()
  for (const origin of [url, other]) {
    assert.deepEqual(await command({ ...read, op: 'list' }, origin), ['general', 'design'])
  }
  assert(!JSON.stringify(frames.get(b)).includes('After leave'))
  assert.deepEqual(
    frames
      .get(b)
      .filter((x) => x.message?.id.startsWith('burst'))
      .map((x) => x.message.body),
    Array.from({ length: 70 }, (_, i) => 'burst ' + i),
  )
  console.log(
    'Concurrent writes, duplicate IDs, independent rooms and ordered catch-up across two pages passed',
  )
}
