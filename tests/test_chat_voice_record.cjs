// 使用真实工作线程代码和受控采样时钟，独立计算帧顺序、数量和摘要。不会请求真实麦克风。
const assert = require('node:assert/strict')
const fs = require('node:fs')
const crypto = require('node:crypto')
const {fixture} = require('./chat_voice_browser_support.cjs')
const processor = fs.readFileSync('frontend/static/js/chat-voice-worklet.js','utf8')

function simulate(nativeAudio = false) {
  const sim = window.sim = {live:0, requests:0, sockets:[], nodes:0, contexts:0, inputRate:16000}
  // The simulated stream does not change Chrome's permission state.
  const query = navigator.permissions.query.bind(navigator.permissions)
  navigator.permissions.query = async descriptor => {
    if (descriptor.name !== 'microphone' || sim.permission==='native') return query(descriptor)
    if (sim.permission === 'unsupported') throw new TypeError('microphone')
    if (sim.pauseQuery) await new Promise(resolve => sim.resumeQuery = resolve)
    return {state:sim.permission || 'granted'}
  }
  const fetch = window.fetch.bind(window)
  window.fetch=async (url,options)=>{
    if(sim.delayCheck && String(url).endsWith('/voice/capabilities'))
      await new Promise(resolve=>sim.resumeCheck=resolve)
    if(sim.delayDraft && String(url).endsWith('/voice/drafts') && options?.method==='POST')
      await new Promise(resolve=>sim.createDraft=resolve)
    return fetch(url,options)
  }
  let Constructor
  window.registerProcessor=(name,ctor)=>{ if(name==='chat-voice-input')Constructor=ctor }
  window.sampleRate=16000
  window.AudioWorkletProcessor=class {
    constructor(){ this.port={postMessage:data=>this.deliver(data)} }
  }
  sim.give=()=>{
    sim.live++
    if(nativeAudio){
      const ac = new AudioContext(), source=ac.createOscillator(), output=ac.createMediaStreamDestination()
      source.connect(output)
      source.start()
      ac.resume()
      const stream=output.stream, track=stream.getAudioTracks()[0], release=track.stop.bind(track)
      track.stop=()=>{
        if(track.readyState==='live'){sim.live--;source.stop();void ac.close()}
        release()
      }
      return stream
    }
    const track=sim.track={readyState:'live',muted:!!sim.muted,stop(){if(this.readyState==='live')sim.live--;this.readyState='ended'}}
    return {getTracks:()=>[track],getAudioTracks:()=>[track]}
  }
  Object.defineProperty(navigator.mediaDevices,'getUserMedia',{value:async()=>{
    sim.requests++
    if(sim.deny)throw new DOMException('no','NotAllowedError')
    if(sim.delay)return new Promise((resolve,reject)=>{
      sim.grant=()=>resolve(sim.give())
      sim.refuse=()=>reject(new DOMException('no','NotAllowedError'))
    })
    return sim.give()
  }})
  if(!nativeAudio)window.AudioContext=class {
    constructor(){
      sim.contexts++
      this.audioWorklet={addModule:async url=>{
        if(!url.endsWith('/js/chat-voice-worklet.js'))throw new Error('unexpected worklet')
      }}
    }
    async resume(){
      // A suspended mobile context may stay pending until capture is active.
      if(sim.waitForMic && !sim.live) return new Promise(()=>{})
      this.state='running'
    }
    async close(){this.state='closed';sim.contexts--}
    createMediaStreamSource(){return {disconnect(){},connect(){}}}
  }
  if(!nativeAudio)window.AudioWorkletNode=class {
    constructor(){
      const proc=sim.proc=new Constructor()
      sim.nodes++
      this.port={postMessage:data=>queueMicrotask(()=>proc.port.onmessage({data}))}
      proc.deliver=data=>this.port.onmessage?.({data})
    }
    disconnect(){}
  }
  sim.push=(n,value=0.25)=>{
    const samples=new Float32Array(n).fill(value)
    for(let i=0;i<samples.length;i+=128)sim.proc.process([[samples.subarray(i,i+128)]])
  }
  window.WebSocket=class {
    constructor(url,protocols){
      this.protocol=protocols[0]
      this.readyState=0
      this.bufferedAmount=0
      this.record={controls:[],lengths:[],seq:[],protocols,url}
      sim.sockets.push(this.record)
      sim.ws=this
      this.open=()=>{if(!this.readyState){this.readyState=1;this.onopen?.()}}
      if(!sim.delaySocket)setTimeout(this.open,0)
    }
    send(value){
      if(this.readyState!==1)throw Error('closed')
      const r=this.record
      if(typeof value!=='string'){
        r.seq.push(new DataView(value.buffer).getUint32(0))
        r.lengths.push((value.byteLength-4)/2)
        if(value.subarray(4).some(n=>n))r.nonzero=true
        return
      }
      const msg=JSON.parse(value)
      r.controls.push(msg)
      if(msg.type==='end' && !sim.defer) setTimeout(()=>this.reply(),0)
    }
    reply(){
      this.onmessage?.({data:JSON.stringify({draft_id:this.record.url.split('/').at(-2),state:'ready',can_submit:true})})
    }
    close(){this.readyState=3;setTimeout(()=>this.onclose?.(),0)}
  }
}

function verify(record,segments) {
  const end=record.controls.filter(e=>e.type==='end')
  assert.equal(end.length,1)
  const size=segments.reduce((n,[count])=>n+count,0)
  const expected=Buffer.alloc(size*2)
  let offset=0
  for(const [count,v] of segments)for(let i=0;i<count;i++)expected.writeInt16LE(Math.round(v*32767),offset++*2)
  assert.deepEqual(end[0],{type:'end',seq:Math.ceil(size/640),samples:size,inside:false,
    sha256:crypto.createHash('sha256').update(expected).digest('hex')})
  assert.deepEqual(record.seq,Array.from({length:end[0].seq},(_,i)=>i))
  assert.equal(record.lengths.at(-1),size%640||640)
  assert.deepEqual(record.controls[0],{type:'start',format:'pcm_s16le',rate:16000,channels:1})
  assert.deepEqual(record.protocols,['chat.voice.v1','ticket.1.fixture'])
  assert.doesNotMatch(record.url,/ticket|fixture|\?/)
}

async function noticeCache(entry,shared) {
  const token=id=>'e30.'+Buffer.from(JSON.stringify({user_id:id})).toString('base64url')+'.fixture'
  const {page,context}=await shared.open(entry,{guest:true,initialize:
    '('+simulate.toString()+')();\n'+processor+'\nif (!localStorage.token) localStorage.token="'+token(1)+'"'})
  const mode=page.locator('.chat-voice-mode'), dialog=page.locator('.chat-mic-notice')
  const accept=async()=>{
    await dialog.getByText('继续',{exact:true}).click()
    await dialog.waitFor({state:'hidden'})
  }
  const reload=async id=>{
    await page.evaluate(t=>localStorage.setItem('token',t),token(id))
    await page.reload()
    if (entry==='shell') {
      await page.locator('#app-entry-direct').click()
      await page.locator('#app-entry').waitFor({state:'detached'})
    }
    await mode.waitFor()
  }
  try {
    const drafts=shared.state.drafts.length
    await mode.click()
    await accept()
    assert.deepEqual(await page.evaluate(()=>[sim.requests,sim.live]),[1,0])
    await reload(1)
    await context.grantPermissions(['microphone'],{origin:shared.server.origin})
    await page.evaluate(()=>sim.permission='native')
    await mode.click()
    assert(await dialog.isHidden(),entry+' should remember the notice across reloads')
    assert(await page.locator('.chat-voice-hold').isVisible())
    assert.equal(await page.evaluate(()=>sim.requests),0)
    await reload(2)
    await mode.click()
    assert(await dialog.isVisible(),'another account must confirm independently')
    await dialog.getByText('暂不使用').click()
    await reload(1)
    for (const state of ['prompt','denied']) {
      await page.evaluate(value=>sim.permission=value,state)
      await mode.click()
      await dialog.waitFor()
      assert.equal(await page.evaluate(()=>sim.requests),0)
      await dialog.getByText('暂不使用').click()
    }
    // A fast press must wait for the query, then stop without recording if permission expired.
    await page.evaluate(()=>{sim.pauseQuery=true})
    await mode.click()
    await page.waitForFunction(()=>!!sim.resumeQuery)
    await page.locator('.chat-voice-hold').hover()
    await page.mouse.down()
    await page.locator('.chat-capture').waitFor()
    await page.evaluate(()=>sim.resumeQuery())
    await dialog.waitFor()
    await page.mouse.up()
    assert.deepEqual(await page.evaluate(()=>[sim.requests,sim.contexts]),[0,0])
    await dialog.getByText('暂不使用').click()
    // A delayed permissions query must not reopen the dialog over the keyboard.
    await page.evaluate(()=>{sim.resumeQuery=null})
    await mode.click()
    await page.waitForFunction(()=>!!sim.resumeQuery)
    await mode.click()
    await page.evaluate(()=>{sim.resumeQuery();sim.pauseQuery=false})
    assert(await dialog.isHidden())
    assert(await page.locator('#msg-input').isVisible())

    // Browsers without microphone permission queries must still honor real capture failures.
    await page.evaluate(()=>{sim.permission='unsupported';sim.deny=true})
    await mode.click()
    assert(await dialog.isHidden())
    await page.locator('.chat-voice-hold').hover()
    await page.mouse.down()
    await page.locator('#msg-input').waitFor()
    await page.mouse.up()
    assert.match(await page.locator('.chat-voice-note').innerText(),/未获得麦克风权限/)
    await page.evaluate(()=>{sim.deny=false;sim.permission='granted'})
    await mode.click()
    await accept()
    // System prompts can outlast the press, including on browsers without permissions.query.
    await page.evaluate(()=>{sim.delay=true;sim.permission='unsupported'})
    await page.locator('.chat-voice-hold').hover()
    await page.mouse.down()
    await page.waitForFunction(()=>!!sim.refuse)
    await page.mouse.up()
    await page.evaluate(()=>{sim.refuse();sim.delay=false;sim.permission='granted'})
    await mode.click()
    await mode.click()
    assert(await dialog.isVisible(),'a mic denial after release must invalidate the cached notice')
    await accept()
    await mode.click()
    await page.evaluate(()=>{
      const token=localStorage.token
      localStorage.clear()
      localStorage.token=token
    })
    await mode.click()
    assert(await dialog.isVisible(),'clearing site storage should invalidate the notice in the same page')
    await page.evaluate(()=>{
      sim.setItem=Storage.prototype.setItem
      Storage.prototype.setItem=()=>{throw new DOMException('full','QuotaExceededError')}
    })
    await accept()
    await page.evaluate(()=>{Storage.prototype.setItem=sim.setItem})
    await mode.click()
    await mode.click()
    assert(await dialog.isHidden(),'a failed storage write should still allow same-page reuse')
    assert.equal(shared.state.drafts.length,drafts)
    console.log(entry,'notice persists per account and missing permission shows it again without opening the mic')
  } finally {await context.close()}
}

async function run(entry,fixture) {
  const {state,open}=fixture
  state.cap.can_record=true
  const {page,context}=await open(entry,{initialize:'('+simulate.toString()+')();\n'+processor})
  const hold=page.locator('.chat-voice-hold'), mode=page.locator('.chat-voice-mode')
  const local=page.locator('.msg-row.user[data-request-id]')
  const last=()=>page.evaluate(()=>sim.sockets.at(-1))
  const free=async()=>{
    await page.waitForFunction(()=>sim.live===0 && sim.contexts===0)
    assert(await page.locator('.chat-capture').isHidden())
  }
  const push=(n,v=.25)=>page.evaluate(([n,v])=>sim.push(n,v),[n,v])
  let x,y
  const begin=async(wait=true)=>{
    const box=await hold.boundingBox()
    x=box.x+box.width/2
    y=box.y+box.height/2
    const n=await page.evaluate(()=>sim.nodes)
    await page.mouse.move(x,y)
    await page.mouse.down()
    if(wait)await page.waitForFunction(n=>sim.nodes>n && sim.ws?.readyState===1,n)
  }
  const choose=async()=>{
    await mode.click()
    const dialog=page.locator('.chat-mic-notice')
    assert.match(await dialog.innerText(),/仍会录音和识别/)
    await dialog.getByText('继续',{exact:true}).click()
    await dialog.waitFor({state:'hidden'})
  }
  try {
    const base=state.drafts.length, priorPosts=state.posts.length
    async function submitted(indices) {
      await page.waitForFunction(n=>document.querySelectorAll('.msg-row.user[data-message-id]').length===n,indices.length)
      const posts=state.posts.slice(priorPosts)
      assert.deepEqual(posts.map(p=>p.client_message_id),indices.map(i=>state.drafts[base+i].client_message_id))
      assert.deepEqual(posts.map(p=>p.voice_draft_id),indices.map(i=>'test-'+(base+i+1)))
      assert(posts.every(p=>!Object.hasOwn(p,'content')))
    }
    await page.evaluate(()=>sim.deny=true)
    await choose()
    await free()
    assert(await page.locator('#msg-input').isVisible())
    await page.evaluate(()=>sim.deny=false)
    await choose()
    await free()
    assert.equal(state.drafts.length,base)
    assert.equal(await page.evaluate(()=>sim.requests),2)
    await mode.click()
    await mode.click()
    assert(await hold.isVisible())
    await page.evaluate(()=>sim.delay=true)
    await begin(false)
    await page.waitForFunction(()=>!!sim.grant)
    await page.mouse.up()
    await page.evaluate(()=>{sim.grant(); sim.delay=false})
    await free()
    assert.equal(state.drafts.length,base)

    await begin()
    await push(15999)
    await page.mouse.up()
    await free()
    assert.match(await page.locator('.chat-voice-note').innerText(),/太短/)
    assert.equal((await last()).controls.at(-1).type,'cancel')
    assert.equal(await local.count(),0)

    await begin()
    await push(16000)
    await page.mouse.up()
    await local.first().waitFor()
    await free()
    verify(await last(),[[16000,.25]])

    await begin()
    await push(6107)
    await page.mouse.move(x,y-125)
    assert(await page.locator('.chat-cancel-zone').isVisible())
    await push(7027,-.15)
    await page.mouse.move(x,y)
    await push(4100,.4)
    await page.mouse.up()
    await local.nth(1).waitFor()
    await free()
    const back=await last()
    verify(back,[[6107,.25],[7027,-.15],[4100,.4]])
    assert.deepEqual(back.controls.filter(x=>x.type==='zone').map(x=>x.inside),[true,false])
    assert.equal(await local.nth(1).getAttribute('data-request-id'),state.drafts.at(-1).client_message_id)

    for(const full of [false,true]) {
      await begin()
      await push(16000)
      await page.mouse.move(x,y-130)
      await push(full?59*16000:1537)
      await page.mouse.up()
      await free()
      await page.evaluate(()=>sim.ws.reply())
      const {controls}=await last()
      assert.deepEqual(controls.map(e=>e.type),['start','zone','cancel'])
      assert.equal(await local.count(),2)
    }
    await begin()
    await push(800000)
    assert.match(await page.locator('.chat-capture-clock').innerText(),/还剩 10 秒/)
    await page.mouse.move(x,y-125)
    await push(157000,-.1)
    await page.mouse.move(x,y)
    await push(3000,.5)
    await page.mouse.up()
    await free()
    verify(await last(),[[800000,.25],[157000,-.1],[3000,.5]])
    assert.equal(await local.count(),3)
    for (const interrupt of ['pointercancel','blur','mute']) {
      await begin()
      await push(17000)
      await page.evaluate(kind=>{
        if (kind==='pointercancel') {
          const el=document.querySelector('.chat-voice-hold')
          el.dispatchEvent(new PointerEvent('pointercancel',{pointerId:1}))
        } else if(kind==='mute') sim.track.onmute()
        else window.dispatchEvent(new Event(kind))
      },interrupt)
      await page.mouse.up()
      await free()
      assert.deepEqual((await last()).controls.map(e=>e.type),['start','cancel'])
      assert.equal(await local.count(),3)
    }
    await begin()
    await push(16000)
    state.cap.can_record=false
    await page.evaluate(()=>window.dispatchEvent(new Event('online')))
    await push(32,-.25)
    await page.mouse.up()
    await free()
    await mode.waitFor({state:'hidden'})
    assert.equal(await local.count(),4)
    verify(await last(),[[16000,.25],[32,-.25]])
    await submitted([1,2,5,9])
    assert.equal(state.deletes.length,0)
    assert.equal(state.drafts.length-base,10)
    assert.equal(new Set(state.drafts.map(d=>d.client_message_id)).size,state.drafts.length)
    state.cap.can_record=true
    await page.evaluate(()=>window.dispatchEvent(new Event('online')))
    await mode.waitFor()
    await mode.click()
    await hold.waitFor()
    // Recording and the next press must not wait for a draft, a playback gesture or a previous result.
    const before = await local.count()
    const prevNodes = await page.evaluate(()=>sim.nodes)
    await page.evaluate(()=>{sim.delayDraft=true;sim.defer=true})
    await begin(false)
    await page.waitForFunction(()=>!!sim.createDraft)
    await page.waitForFunction(n=>sim.nodes>n,prevNodes,{timeout:1800})
    await push(6107,.31)
    await page.mouse.move(x,y-130)
    await push(6089,-.17)
    await page.mouse.move(x,y)
    await push(4210,.41)
    await page.mouse.up()
    await free()
    assert.equal(await local.count(),before+1)
    await page.evaluate(()=>{sim.delayDraft=false;sim.waitForMic=true;sim.createDraft()})
    await page.waitForFunction(n=>sim.sockets.length===n && sim.ws?.record.controls.at(-1)?.type==='end',prevNodes+1)
    verify(await last(),[[6107,.31],[6089,-.17],[4210,.41]])
    assert.deepEqual((await last()).controls.map(e=>e.type),['start','zone','zone','end'])
    await page.evaluate(()=>{sim.prev=sim.ws;sim.delaySocket=true;sim.defer=false})
    await begin(false)
    await page.waitForFunction(n=>sim.nodes>n+1 && sim.ws!==sim.prev,prevNodes,{timeout:2000})
    await push(9901)
    await page.evaluate(()=>{sim.prev.reply();sim.ws.open()})
    await push(7789,-.21)
    await page.mouse.up()
    await free()
    await page.waitForFunction(()=>sim.ws?.record.controls.at(-1)?.type==='end')
    verify(await last(),[[9901,.25],[7789,-.21]])
    assert.equal(await local.count(),before+2)

    await page.evaluate(()=>{sim.delaySocket=false;sim.delayDraft=true;sim.createDraft=null})
    await begin(false)
    await page.waitForFunction(()=>!!sim.createDraft)
    await push(18000)
    await page.mouse.move(x,y-120)
    await page.mouse.up()
    await free()
    const socketCount=await page.evaluate(()=>sim.sockets.length)
    const deleted=page.waitForResponse(r=>r.request().method()==='DELETE' && r.url().includes('voice/drafts/'))
    await page.evaluate(()=>{sim.delayDraft=false;sim.createDraft()})
    await deleted
    assert.equal(await page.evaluate(()=>sim.sockets.length),socketCount)
    assert.equal(await local.count(),before+2)
    await submitted([1,2,5,9,10,11])
    assert.equal(state.deletes.length,1)
    state.deletes.length=0
    console.log(entry,'delayed draft, ordered pre-connect audio, suspended resume, consecutive recordings and late cancellation passed')
    await begin()
    await push(16222)
    await page.evaluate(()=>window.dispatchEvent(new PageTransitionEvent('pagehide')))
    await page.mouse.up()
    await free()
    assert.deepEqual((await last()).controls.map(e=>e.type),['start','cancel'])
    assert.equal(state.drafts.length-base,14)
    await submitted([1,2,5,9,10,11])
    console.log(entry,'notice, permissions, interrupted capture, partial tail, 1s, zones, 60s and live closure passed')

  } catch(err) {
    console.error(entry,await page.evaluate(()=>[document.querySelector('.chat-voice-note')?.textContent,
      sim.requests,sim.live,sim.nodes,sim.contexts,sim.sockets.length,sim.sockets.at(-1)?.controls]))
    throw err
  } finally {await context.close()}
}

async function touch(entry,shared) {
  const {page,context}=await shared.open(entry,{touch:true,initialize:'('+simulate.toString()+')(true)'})
  const mediaRequests=[]
  page.on('response',res=>{if(res.url().includes('chat-voice-worklet.js'))mediaRequests.push(res.status())})
  try {
    await page.locator('.chat-voice-mode').tap()
    await page.locator('.chat-mic-notice').getByText('继续',{exact:true}).tap()
    await page.locator('.chat-mic-notice').waitFor({state:'hidden'})
    const box=await page.locator('.chat-voice-hold').boundingBox()
    const session=await context.newCDPSession(page)
    const dispatch=(type,dy=0)=>session.send('Input.dispatchTouchEvent',{type,
      touchPoints:type==='touchEnd'?[]:[{x:box.x+box.width/2,y:box.y+box.height/2+dy}]})
    await dispatch('touchStart')
    await page.waitForFunction(()=>sim.sockets.at(-1)?.lengths.length>=9)
    await dispatch('touchMove',-140)
    await page.waitForFunction(()=>sim.sockets.at(-1)?.lengths.length>=20)
    await dispatch('touchMove')
    await page.waitForFunction(()=>sim.sockets.at(-1)?.lengths.length>=28)
    await dispatch('touchEnd')
    await page.locator('.msg-row.user[data-request-id]').waitFor()
    await page.waitForFunction(()=>sim.live===0 && sim.sockets.at(-1)?.controls.at(-1)?.type==='end')
    const record=await page.evaluate(()=>sim.sockets.at(-1))
    assert.equal(record.nonzero,true)
    assert.deepEqual(record.controls.map(x=>x.type),['start','zone','zone','end'])
    assert.equal(record.controls.at(-1).samples,record.lengths.reduce((a,b)=>a+b,0))
    assert.equal(await page.locator('.msg-row.user[data-request-id]').count(),1)
    await dispatch('touchStart')
    await page.waitForFunction(()=>sim.sockets.length===2 && sim.sockets[1].lengths.length>=27)
    await dispatch('touchEnd')
    await page.waitForFunction(()=>sim.live===0 && sim.sockets[1].controls.at(-1)?.type==='end')
    const second=await page.evaluate(()=>sim.sockets[1])
    assert.equal(second.nonzero,true)
    assert.notEqual(record.url,second.url)
    assert.deepEqual(second.controls.map(x=>x.type),['start','end'])
    assert.equal(second.controls.at(-1).samples,second.lengths.reduce((a,b)=>a+b,0))
    assert.equal(await page.locator('.msg-row.user[data-request-id]').count(),2)
    console.log(entry,'two recordings without playback through native Chrome AudioWorklet and touch passed')
  } catch (error) {
    console.error(entry,mediaRequests,shared.server.requests.filter(r=>r.path.endsWith('worklet.js')),
      await page.evaluate(()=>[document.querySelector('.chat-voice-note')?.textContent,
        sim.requests,sim.live,sim.sockets.length,sim.sockets.at(-1)?.controls]))
    throw error
  } finally {await context.close()}
}

async function mobileStartup(entry,shared) {
  const {page,context}=await shared.open(entry,{touch:true,initialize:'('+simulate.toString()+')();\n'+processor})
  try {
    await page.evaluate(()=>{
      sim.touches=[]
      document.addEventListener('touchstart',event=>{
        if (event.target.closest('.chat-voice-hold,.chat-voice-mode'))
          sim.touches.push([!!event.target.closest('.chat-voice-hold'),event.defaultPrevented])
      },{passive:true})
    })
    await page.locator('.chat-voice-mode').tap()
    await page.locator('.chat-mic-notice').getByText('继续',{exact:true}).tap()
    await page.locator('.chat-mic-notice').waitFor({state:'hidden'})
    assert.deepEqual(await page.evaluate(()=>[sim.live,sim.nodes,sim.sockets.length]),[0,0,0])
    const hold=page.locator('.chat-voice-hold')
    const session=await context.newCDPSession(page)
    const press=async down=>{
      const box=await hold.boundingBox()
      await session.send('Input.dispatchTouchEvent',{type:down?'touchStart':'touchEnd',touchPoints:down?
        [{x:box.x+box.width/2,y:box.y+box.height/2}]:[]})
    }
    await page.evaluate(()=>sim.muted=true)
    await press(true)
    await page.waitForFunction(()=>!!sim.track.onunmute)
    // Only the hold button consumes native touch gestures. No emulated click or scroll wait.
    assert.deepEqual(await page.evaluate(()=>sim.touches),[[false,false],[true,true]])
    assert.deepEqual(await page.evaluate(()=>[sim.nodes,sim.sockets.length]),[0,0])
    await press(false)
    await page.waitForFunction(()=>!sim.live && !sim.contexts)
    await page.evaluate(()=>sim.waitForMic=true)
    for(let n=1;n<=2;n++){
      await press(true)
      await page.waitForFunction(()=>!!sim.track.onunmute)
      await page.evaluate(()=>{sim.track.muted=false;sim.track.onunmute()})
      await page.waitForFunction(n=>sim.sockets.length===n && sim.ws.readyState===1,n)
      await page.evaluate(()=>sim.push(16037))
      await press(false)
      await page.waitForFunction(n=>sim.live===0 && sim.sockets[n-1].controls.at(-1)?.type==='end',n)
      assert.equal(await page.evaluate(()=>sim.contexts),1)
      verify(await page.evaluate(()=>sim.sockets.at(-1)),[[16037,.25]])
    }
    await page.locator('.chat-voice-mode').tap()
    await page.waitForFunction(()=>!sim.contexts && !sim.live)
    assert.equal(await page.locator('.msg-row.user[data-request-id]').count(),2)
    // A fast gesture must still check the current server switch before acquiring the microphone.
    await page.locator('.chat-voice-mode').tap()
    const calls=await page.evaluate(()=>{sim.delayCheck=true;return sim.requests})
    await press(true)
    await page.waitForFunction(()=>!!sim.resumeCheck)
    assert.equal(await page.locator('.chat-capture-clock b').innerText(),'准备中')
    assert.equal(await page.evaluate(()=>sim.requests),calls)
    shared.state.cap.can_record=false
    await page.evaluate(()=>sim.resumeCheck())
    await hold.waitFor({state:'hidden'})
    await press(false)
    await page.waitForFunction(()=>!sim.contexts && !sim.live)
    assert.deepEqual(await page.evaluate(()=>[sim.requests,sim.nodes,sim.sockets.length]),[calls,2,2])
    console.log(entry,'immediate touch handling, muted startup, release, mic-free reuse, keyboard cleanup and fresh permission gate passed')
  } finally {shared.state.cap.can_record=true;await context.close()}
}

async function main() {
  const shared=await fixture()
  try {
    for(const entry of ['shell','standalone'])await noticeCache(entry,shared)
    for(const entry of ['shell','standalone'])await run(entry,shared)
    for(const entry of ['shell','standalone'])await touch(entry,shared)
    for(const entry of ['shell','standalone'])await mobileStartup(entry,shared)
    assert.deepEqual(shared.server.errors,[])
  } finally {await shared.server.close()}
}
module.exports={simulate,processor}
if(require.main===module)main().catch(err=>{console.error(err);process.exitCode=1})
