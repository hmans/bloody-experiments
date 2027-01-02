// Exercise a real embedded release binary with independent voter directories.
import { chromium } from 'playwright'
import { spawn, execFileSync } from 'node:child_process'
import { mkdtempSync, readFileSync, rmSync, statSync, writeFileSync, existsSync } from 'node:fs'
import { resolve, join } from 'node:path'
import { randomUUID } from 'node:crypto'
import { createConnection } from 'node:net'
import { setTimeout as sleep } from 'node:timers/promises'
import { once } from 'node:events'
import assert from 'node:assert/strict'

const root = mkdtempSync(resolve('.context/browser-'))
const fault = process.env.CHOSEN_BINARY
const binary = fault || resolve('bin/bloodychat-node')
const port = Number(process.env.GEORDI_PORT || 21860)
const peers = [port + 3, port + 4, port + 5]
const epoch = randomUUID()
const group = 'BST-R3-1/' + epoch + '/' + peers.map(p => '127.0.0.1:' + p).join('/')
const origin = i => 'http://127.0.0.1:' + (port+i)
const args = (op,i) => [op, join(root,String(i)), String(port+i), String(i), peers.join(','), epoch]
const children = new Map()
const start = (i, alone = false) => {
  const cmd = alone ? [join(root,'solo'),String(port)] : args('node',i)
  const child = spawn(binary,cmd,{cwd:root,stdio:'inherit'})
  children.set(i,child)
}
async function stop(i) {
  const child = children.get(i)
  if (!child) return
  children.delete(i)
  if (child.exitCode === null && child.signalCode === null) {
    const done = once(child,'exit')
    child.kill('SIGKILL')
    await done
  }
}
async function waitFor(probe,label,ms=12000) {
  const deadline = Date.now()+ms
  let err
  while (Date.now()<deadline) {
    try {
      const answer = await probe()
      if (answer) return answer
    } catch (e) { err=e }
    await sleep(60)
  }
  throw Error('Timed out waiting for '+label,{cause:err})
}
async function status(i) {
  const socket = createConnection(peers[i],'127.0.0.1')
  socket.setTimeout(800,()=>socket.destroy(Error('probe timeout')))
  try {
    await once(socket,'connect')
    const body = Buffer.from(JSON.stringify({group,op:'status',from_id:0}))
    const len = Buffer.alloc(4)
    len.writeUInt32BE(body.length)
    socket.write(Buffer.concat([len,body]))
    let buf=Buffer.alloc(0)
    for await (const chunk of socket) {
      buf=Buffer.concat([buf,chunk])
      if (buf.length>=4 && buf.length===buf.readUInt32BE()+4) return JSON.parse(buf.subarray(4))
    }
    throw Error('short reply')
  } finally { socket.destroy() }
}
async function leader(position) {
  return (await waitFor(async()=>{
    const states=await Promise.all([...children.keys()].map(status))
    const found=states.filter(s=>s.op==='leader')
    if (found.length===1 && states.every(s=>s.tip.position===position && s.ballot===found[0].ballot)) return found[0]
  },'leader at '+position)).from_id
}
async function api(i,op,expected=0,id='probe',body='probe') {
  const res=await fetch(origin(i)+'/api',{method:'POST',
    headers:{origin:origin(i),'content-type':'application/json'},
    body:JSON.stringify({op,expected,id,body,room:'general',actor:'Ada'}),signal:AbortSignal.timeout(8000)})
  if (res.status===503) return {status:'unavailable'}
  assert.equal(res.status,200)
  return res.json()
}
const input = page=>page.getByLabel('Message',{exact:true})
const errors=[]
async function enter(i,actor) {
  const page=await browser.newPage()
  page.on('pageerror',err=>errors.push(err.message))
  page.setDefaultTimeout(12000)
  await page.goto(origin(i))
  await page.getByLabel('Your name').fill(actor)
  await page.getByText('Enter chat').click()
  if (actor==='Lin') await page.getByText('Join room',{exact:true}).click()
  await input(page).waitFor()
  return page
}
async function race(a,b,expected) {
  const results=await Promise.all([api(a,'post',expected,'one','first'),api(b,'post',expected,'two','second')])
  assert.deepEqual(results.map(x=>x.status).sort(),['conflict','ok'])
  const room=await api(a,'read')
  const winner=room.messages.at(-1)
  assert.equal((await api(b,'post',expected,winner.id,winner.body)).status,'duplicate')
  assert.equal((await api(a,'post',expected,winner.id,'changed')).status,'id_reused')
}
const browser=await chromium.launch(process.env.CHROME_CHANNEL?{channel:process.env.CHROME_CHANNEL}:{})
try {
  start(0,true)
  await waitFor(async()=> (await fetch(origin(0))).ok,'standalone')
  const solo=await enter(0,'Ada')
  await race(0,0,2)
  const winner=(await api(0,'read')).messages[0]
  for(let n=3;n<132;n++) assert.equal((await api(0,'post',n,'page-'+n,'line '+n)).status,'ok')
  await solo.reload()
  const earlier=solo.getByText('Load earlier messages')
  await earlier.waitFor()
  assert.equal(await solo.getByText(winner.body,{exact:true}).count(),0)
  await earlier.click()
  await solo.getByText(winner.body,{exact:true}).waitFor()
  assert.equal((await api(0,'post',2,winner.id,winner.body)).status,'duplicate')
  await solo.close()
  await stop(0)
  start(0,true)
  await waitFor(async()=> (await api(0,'read')).revision===132,'standalone restart')
  await stop(0)
  console.log('standalone browser, concurrent OCC and persistence passed')

  for (let i=0;i<3;i++) execFileSync(binary,args('init',i))
  for (let i=0;i<3;i++) start(i)
  const first=await leader(0)
  const [a,b]=[0,1,2].filter(i=>i!==first)
  const sender=await enter(a,'Ada')
  await leader(2)
  const other=await enter(b,'Lin')
  for (const page of [sender,other]) await page.getByText('2 online').waitFor()
  await input(sender).fill('unsent private draft')
  await other.getByText('Ada is typing…').waitFor()
  assert.equal(await other.getByText('unsent private draft').count(),0)
  await input(sender).fill('')
  await other.getByText('Ada is typing…').waitFor({state:'hidden'})
  assert.equal(await leader(3),first)
  console.log('two browser sessions on followers, presence and typing passed')
  const post=r=>r.url().endsWith('/api') && r.postDataJSON().op==='post'
  let requests=0, reconnects=0
  sender.on('request',r=>{if(post(r)) requests++})
  for (const page of [sender,other]) page.on('websocket',()=>reconnects++)
  const sent=sender.waitForRequest(post)
  const answer=sender.waitForResponse(r=>post(r.request()))
  if (fault) writeFileSync(join(root,String(first),'majority'),'')
  else children.get(first).kill('SIGSTOP')
  await input(sender).fill('one surviving post')
  await input(sender).press('Enter')
  await sent
  if (fault) {
    await waitFor(()=>existsSync(join(root,String(first),'paused')),'majority acceptance')
    const votes=[0,1,2].map(i=>JSON.parse(readFileSync(join(root,String(i),'bloodstone.vote')).subarray(0,-4)))
    assert.ok(votes.filter(v=>v.accepted && v.tip.position===3).length>=2)
    writeFileSync(join(root,'no-resubmission'),'')
    console.log('verified durable majority before killing leader, disabled resubmission')
  } else await sleep(80)
  const startTime=Date.now()
  await stop(first)
  if (fault) {
    rmSync(join(root,String(first),'majority'))
    rmSync(join(root,String(first),'paused'))
  }
  const reply=await answer
  assert.equal(reply.status(),200)
  assert.equal((await reply.json()).status,'ok')
  for (const page of [sender,other]) {
    const msg=page.getByText('one surviving post',{exact:true})
    await msg.waitFor()
    assert.equal(await msg.count(),1)
  }
  if (fault) {
    assert.equal(existsSync(join(root,'resent')),false)
    rmSync(join(root,'no-resubmission'))
  }
  assert.equal(requests,1)
  assert.equal(reconnects,0)
  assert.deepEqual(errors,[])
  console.log('leader killed mid-post, 1 HTTP POST, no reconnects, delivery ms',Date.now()-startTime)
  await sender.close()
  await other.close()
  await leader(4)
  await race(a,b,4)
  for(let n=5;n<25;n++) assert.equal((await api(a,'post',n,'more-'+n)).status,'ok')
  start(first)
  await leader(25)
  const before=await waitFor(async()=>{ const r=await api(first,'read');return r.revision===25 && r },'voter ready')
  assert.equal(before.messages.filter(m=>m.body==='one surviving post').length,1)
  console.log('two-voter writes and multi-round rejoin passed')
  const view=await enter(first,'Ada')
  await stop(a)
  await stop(b)
  await view.getByText('Reconnecting…').waitFor()
  assert.equal((await api(first,'read')).status,'unavailable')
  assert.equal((await api(first,'post',25,'lost-quorum')).status,'unavailable')
  await view.close()
  for(let i=0;i<3;i++) await stop(i)
  for(let i=0;i<3;i++) start(i)
  await leader(25)
  for(let i=0;i<3;i++) {
    assert.deepEqual(await api(i,'read'),before)
    const log=j=>join(root,String(j),'bloodstone.log')
    assert.deepEqual(readFileSync(log(i)),readFileSync(log(first)))
    if (i!==first) assert.notEqual(statSync(log(i)).ino,statSync(log(first)).ino)
  }
  console.log('quorum loss, cold restart, independent identical BST1 journals passed')
  if (fault) {
    let n=25
    for (const stage of ['before','minority','appended','published']) {
      const current=await leader(n)
      const survivor=(current+1)%3
      const dir=join(root,String(current))
      writeFileSync(join(dir,stage),'')
      const pending=api(survivor,'post',n,stage,stage)
      await waitFor(()=>existsSync(join(dir,'paused')),stage)
      await stop(current)
      rmSync(join(dir,'paused'))
      rmSync(join(dir,stage))
      assert.equal((await pending).status,'ok')
      n++
      await leader(n)
      start(current)
      await leader(n)
      const recovered=await waitFor(async()=>{ const r=await api(current,"read"); return r.revision===n && r }, "restarted web read")
      assert.equal(recovered.messages.filter(m=>m.id===stage).length,1)
      console.log(stage,'leader kill, one request, restart and catchup passed')
    }
    const current=await leader(n)
    const isolated=(current+1)%3
    const cut=join(root,'isolate-'+isolated)
    const ballot=(await status(current)).ballot
    writeFileSync(cut,'')
    await waitFor(async()=>(await status(isolated)).ballot>ballot,'isolated higher ballot')
    assert.equal((await api(isolated,'read')).status,'unavailable')
    assert.equal((await api(current,'post',n,'majority-only')).status,'ok')
    n++
    assert.equal((await api(isolated,'read')).status,'unavailable')
    rmSync(cut)
    await leader(n)
    await waitFor(async()=>(await api(isolated,'read')).revision===n,'partition recovery')
    console.log('higher-ballot minority rejoined, stale read refused')
    for (const i of [0,1,2]) {
      await stop(i)
      await leader(n)
      start(i)
      await leader(n)
    }
    console.log('every two-voter majority elected and preserved the committed history')
  }
} finally {
  for(const i of children.keys()) await stop(i)
  await browser.close()
  rmSync(root,{recursive:true,force:true})
}
