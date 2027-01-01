import { chromium } from 'playwright'
import { once } from 'node:events'
import assert from 'node:assert/strict'

const port = Number((process.env.GEORDI_PORT || "21860"))
const browser = await chromium.launch(process.env.CHROME_CHANNEL ? { channel: process.env.CHROME_CHANNEL } : {})
const pages = []
const errors = []
let connections = 0
async function sync(state) {
  const wait = once(process.stdin, 'data')
  console.log(state)
  const [value] = await wait
  return value.toString().trim()
}
const online = (page) => page.locator('header .online')
const input = (page) => page.getByLabel('Message', { exact: true })
async function typing(sender, receiver, actor, expire = false) {
  const text = actor + ' is typing…'
  await input(sender).fill('unsent private draft')
  await receiver.getByText(text).waitFor()
  assert.equal(await sender.getByText(text).count(), 0)
  assert.equal(await receiver.getByText('unsent private draft').count(), 0)
  if (expire) await receiver.getByText(text).waitFor({state:'hidden'})
  await input(sender).fill('')
  await receiver.getByText(text).waitFor({state:'hidden'})
}
async function enter(name, port) {
  const page = await browser.newPage()
  pages.push(page)
  page.on('websocket', () => connections++)
  page.setDefaultTimeout(10000)
  page.on('pageerror', (e) => errors.push(e.message))
  await page.goto('http://127.0.0.1:' + port)
  await page.getByLabel('Your name').fill(name)
  await page.getByText('Enter chat').click()
  if (name === 'Lin') await page.getByText('Join room', { exact: true }).click()
  await page.getByLabel('Message', { exact: true }).waitFor()
  return page
}
async function post(sender, text) {
  const input = sender.getByLabel('Message', { exact: true })
  await input.fill(text)
  await input.press('Enter')
  for (const page of pages) await page.getByText(text, { exact: true }).waitFor()
}
try {
  const a = await enter('Ada', port)
  const b = await enter('Lin', port + 4)
  await a.getByText('2 members').waitFor()
  for (const page of pages) await page.getByText('2 online').waitFor()
  const x = await online(a).getAttribute('data-core')
  const y = await online(b).getAttribute('data-core')
  assert.notEqual(x,y)
  if (process.env.MID_POST) {
    const original = connections
    const requests = []
    a.on('request', r => {
      if (r.url().endsWith('/api') && r.postDataJSON().op === 'post') requests.push(r)
    })
    for (const stage of ['before','chosen']) {
      await sync(stage)
      const response = a.waitForResponse(r => r.url().endsWith('/api') && r.request().postDataJSON().op === 'post')
      await input(a).fill(stage)
      await input(a).press('Enter')
      const reply = await response
      assert.equal(reply.status(),200)
      assert.equal((await reply.json()).status,'ok')
      for (const page of pages) await page.getByText(stage,{exact:true}).waitFor()
      await a.waitForFunction(() => document.querySelector('textarea').value === '')
      assert.equal(connections,original)
      await sync('delivered')
    }
    assert.equal(requests.length,2)
    for (const page of pages) {
      for (const stage of ['before','chosen']) assert.equal(await page.getByText(stage,{exact:true}).count(),1)
    }
    assert.equal(connections,original)
    assert.deepEqual(errors,[])
  } else {
    await failover(a,b,x,y)
  }
} finally {
  process.stdin.pause()
  await browser.close()
}

async function failover(a,b,x,y) {
  await typing(a,b,'Ada',true)
  // A second Ada on the other server must neither add nor evict a name.
  await b.evaluate(async () => {
    const probe = (actor) => new Promise((resolve,reject) => {
      const ws = new WebSocket('ws://' + location.host + '/live')
      ws.onopen = () => ws.send(JSON.stringify({actor,room:'general',signals:true}))
      ws.onerror = reject
      ws.onmessage = ({data}) => {
        const f = JSON.parse(data)
        if (actor === 'Guest') {
          if (f.presence) window.leaked = true
          if (f.state?.status === 'forbidden') {
            ws.send(JSON.stringify({typing:true}))
            resolve(ws)
          }
        } else if (f.presence) resolve(ws)
      }
    })
    window.guest = await probe('Guest')
    window.duplicate = await probe('Ada')
    window.duplicate.send(JSON.stringify({typing:true}))
  })
  await b.getByText('Ada is typing…').waitFor()
  await b.getByText('2 online').waitFor()
  // The raw socket never sends a stop. Its server must expire typing.
  await b.getByText('Ada is typing…').waitFor({state:'hidden',timeout:5500})
  await b.getByText('2 online').waitFor()
  await b.evaluate(() => window.duplicate.close())
  await b.getByText('Ada is typing…').waitFor({state:'hidden'})
  await b.getByText('2 online').waitFor()
  assert.equal(await b.evaluate(() => { window.guest.close(); return !!window.leaked }),false)
  const original = connections
  const leader = await sync('freeze '+x+' '+y)
  await a.locator('header [data-core="'+leader+'"]').waitFor()
  await typing(b,a,'Lin')
  await sync('thaw')
  const next = await sync('follower')
  await b.locator('header [data-core="'+next+'"]').waitFor()
  await typing(a,b,'Ada')
  assert.equal(connections,original)
  await post(a, 'Before failover')
  await sync('restored')
  await input(b).fill('a quiet draft')
  await a.getByText('Lin is typing…').waitFor()
  await a.screenshot({path:'.context/typing.png'})
  await input(b).fill('')
  await input(a).fill('keep this draft')
  for (const page of pages) {
    await page.evaluate(() => {
      window.sawReconnect = false
      new MutationObserver(() => {
        if (document.body.innerText.includes('Reconnecting')) window.sawReconnect = true
      }).observe(document.body, {subtree:true, childList:true, characterData:true})
    })
  }
  const go = once(process.stdin, 'data')
  console.log('kill')
  await go
  assert.equal(connections,original)
  for (const page of pages) await page.getByText('Connected', { exact: true }).waitFor()
  await post(b, 'From Lin after failover')
  assert.equal(await input(a).inputValue(), 'keep this draft')
  console.log('delivered')
  for (const page of pages) await page.getByText('2 online').waitFor()
  await typing(a,b,'Ada')
  await typing(b,a,'Lin')
  await post(a, 'Reply from Ada')
  for (const page of pages) {
    for (const text of ['Before failover', 'From Lin after failover', 'Reply from Ada']) {
      assert.equal(await page.getByText(text, { exact: true }).count(), 1)
    }
  }
  assert.equal(connections,original)
  for (const page of pages) assert.equal(await page.evaluate(() => window.sawReconnect),false)
  if (process.env.LONG_OUTAGE) {
    await sync('minority')
    for (const page of pages) {
      const started = Date.now()
      for (;;) {
        const status = await page.evaluate(async () => (await fetch('/api', {
          method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({op:'list',room:'',actor:'Ada'})
        })).status)
        if (status === 200) break
        assert.equal(status,503)
        assert.ok(Date.now()-started < 10000,'list remained unavailable')
        await page.waitForTimeout(100)
      }
      console.error('List ready after',Date.now()-started,'ms')
    }
    assert.equal(connections,original)
    for (const page of pages) assert.equal(await page.evaluate(() => window.sawReconnect),false)
    console.error('Both original sockets still connected after quorum loss')
    const response = a.waitForResponse(r => r.url().endsWith('/api') && r.request().postDataJSON().op === 'post')
    const delivery = post(a, 'Back from quorum loss')
    const reply = await response
    console.error('Post after quorum recovery',reply.status(),reply.ok() ? (await reply.json()).status : (await reply.text()).length)
    await delivery
    assert.equal(connections,original)
    for (const page of pages) assert.equal(await page.evaluate(() => window.sawReconnect),false)
    await sync('recovered')
  }
  await sync('crash')
  await a.getByText('1 online').waitFor()
  assert.deepEqual(errors, [])
}
