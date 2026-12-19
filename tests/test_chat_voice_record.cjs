// 使用真实工作线程代码和受控采样时钟，独立计算帧顺序、数量和摘要。不会请求真实麦克风。
const assert = require('node:assert/strict')
const fs = require('node:fs')
const crypto = require('node:crypto')
const {fixture} = require('./chat_voice_browser_support.cjs')
const processor = fs.readFileSync('frontend/static/js/chat-voice-worklet.js','utf8')

function simulate(nativeAudio = false) {
  const sim = window.sim = {live:0, requests:0, sockets:[], nodes:0, contexts:0, inputRate:16000}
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
    const track=sim.track={readyState:'live',stop(){if(this.readyState==='live')sim.live--;this.readyState='ended'}}
    return {getTracks:()=>[track],getAudioTracks:()=>[track]}
  }
  Object.defineProperty(navigator.mediaDevices,'getUserMedia',{value:async()=>{
    sim.requests++
    if(sim.deny)throw new DOMException('no','NotAllowedError')
    if(sim.delay)return new Promise(resolve=>sim.grant=()=>resolve(sim.give()))
    return sim.give()
  }})
  if(!nativeAudio)window.AudioContext=class {
    constructor(){
      sim.contexts++
      this.audioWorklet={addModule:async url=>{
        if(!url.endsWith('/js/chat-voice-worklet.js'))throw new Error('unexpected worklet')
      }}
    }
    async resume(){this.state='running'}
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
      setTimeout(()=>{if(!this.readyState){this.readyState=1;this.onopen?.()}},0)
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

async function run(entry,fixture) {
  const {state,open}=fixture
  state.cap.can_record=true
  const {page,context}=await open(entry,{initialize:'('+simulate.toString()+')();\n'+processor})
  const hold=page.locator('.chat-voice-hold'), mode=page.locator('.chat-voice-mode')
  const local=page.locator('.chat-recording-local')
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
    if(wait)await page.waitForFunction(n=>sim.nodes>n,n)
  }
  const choose=async()=>{
    await mode.click()
    const dialog=page.locator('.chat-mic-notice')
    assert.match(await dialog.innerText(),/仍会录音和识别/)
    await dialog.getByText('继续',{exact:true}).click()
    await dialog.waitFor({state:'hidden'})
  }
  try {
    const base=state.drafts.length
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
    assert.equal(state.posts.length,0)
    assert.equal(state.deletes.length,0)
    assert.equal(state.drafts.length-base,10)
    assert.equal(new Set(state.drafts.map(d=>d.client_message_id)).size,state.drafts.length)
    state.cap.can_record=true
    await page.evaluate(()=>window.dispatchEvent(new Event('online')))
    await mode.waitFor()
    await mode.click()
    await hold.waitFor()
    await begin()
    await push(16222)
    await page.evaluate(()=>window.dispatchEvent(new PageTransitionEvent('pagehide')))
    await page.mouse.up()
    await free()
    assert.deepEqual((await last()).controls.map(e=>e.type),['start','cancel'])
    assert.equal(state.drafts.length-base,11)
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
    await page.locator('.chat-recording-local').waitFor()
    await page.waitForFunction(()=>sim.live===0 && sim.sockets.at(-1)?.controls.at(-1)?.type==='end')
    const record=await page.evaluate(()=>sim.sockets.at(-1))
    assert.equal(record.nonzero,true)
    assert.deepEqual(record.controls.map(x=>x.type),['start','zone','zone','end'])
    assert.equal(record.controls.at(-1).samples,record.lengths.reduce((a,b)=>a+b,0))
    assert.equal(await page.locator('.chat-recording-local').count(),1)
    console.log(entry,'synthetic stream through native Chrome AudioWorklet and touch passed')
  } catch (error) {
    console.error(entry,mediaRequests,shared.server.requests.filter(r=>r.path.endsWith('worklet.js')),
      await page.evaluate(()=>[document.querySelector('.chat-voice-note')?.textContent,
        sim.requests,sim.live,sim.sockets.length,sim.sockets.at(-1)?.controls]))
    throw error
  } finally {await context.close()}
}

async function main() {
  const shared=await fixture()
  try {
    for(const entry of ['shell','standalone'])await run(entry,shared)
    for(const entry of ['shell','standalone'])await touch(entry,shared)
    assert.deepEqual(shared.server.errors,[])
  } finally {await shared.server.close()}
}
main().catch(err=>{console.error(err);process.exitCode=1})
