// Regression test for reconnecting when the snapshot exceeds the socket queue.
import { chromium } from 'playwright'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { mkdtempSync, rmSync } from 'node:fs'
import assert from 'node:assert/strict'
const path = mkdtempSync('../../.context/large-room-')
const port = (process.env.GEORDI_PORT || "21860")
const url = 'http://127.0.0.1:' + port
const server = spawn('../bloodychat', ['web', path, port])
let browser
try {
  await once(server.stdout, 'data')
  const call = async (op, expected, body = '') => {
    const result = await fetch(url + '/api', {
      method: 'POST',
      headers: { Origin: url, 'Content-Type': 'application/json' },
      body: JSON.stringify({
        op,
        actor: 'Test',
        room: 'general',
        id: String(expected),
        expected,
        body,
      }),
    })
    assert.equal(result.status, 200)
    return result.json()
  }
  assert.equal((await call('create', 0)).status, 'ok')
  for (let i = 0; i < 1012; i++) {
    assert.equal((await call('post', i + 2, 'x'.repeat(4096))).status, 'ok')
  }
  assert(Buffer.byteLength(JSON.stringify(await call('read', 0))) > 4194304)
  browser = await chromium.launch(process.env.CHROME_CHANNEL ? { channel: process.env.CHROME_CHANNEL } : {})
  const page = await browser.newPage()
  let sockets = 0
  page.on('websocket', () => sockets++)
  await page.goto(url)
  await page.getByLabel('Your name').fill('Test')
  await page.getByText('Enter chat').click()
  await page.locator('article').nth(1011).waitFor({ timeout: 10000 })
  assert.equal((await call('post', 1014, 'Live after catch-up')).status, 'ok')
  await page.getByText('Live after catch-up').waitFor({ timeout: 3000 })
  assert.equal(sockets, 1)
  console.log('Over 4 MiB of room history and a live post received on one connection')
} finally {
  await browser?.close()
  server.kill()
  rmSync(path, { recursive: true })
}
