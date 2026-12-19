const assert=require('node:assert/strict')
const fs=require('node:fs')
const vm=require('node:vm')
const {fixture}=require('./chat_voice_browser_support.cjs')

function controlled(){
  let time=0
  const window=new EventTarget(), document=new EventTarget(), navigator={onLine:true}
  const log=[]
  const context={window,document,navigator,AbortController,performance:{now:()=>time},crypto:{randomUUID:()=>'clock'},
    ChatVoiceMessages:{isVoice:m=>m.type==='voice'}}
  vm.runInNewContext(fs.readFileSync('frontend/static/js/chat-reply-timing.js','utf8'),context)
  const timing=window.ChatReplyTiming.mount({current:()=>'1',post:async e=>{log.push(JSON.parse(JSON.stringify(e)))},
    findRow:()=>({isConnected:true,querySelector:()=>({textContent:'正文'})})})
  function start(key,type,t0){
    const item={id:key};time=t0
    timing.action(item,type)
    return item
  }
  function receive(item,generation,t5,words=true){
    const r={request_id:item.id,operation:'send',source_messages:[{id:1}]}
    timing.start(r,item)
    const sample={accepted_generation_id:generation,effective_generation_id:generation,processing_state:'pending'}
    timing.observe(r,sample)
    assert(!('t5' in log.at(-1)))
    time=t5
    if (words)timing.text(r,generation)
    else r.receivedAt=timing.stamp()
    return {r,sample}
  }
  function finish({r,sample},t7,voice=false){
    time=t7;r.terminal=true
    const status={...sample,processing_state:'success',result:{round_id:'r1',messages:[{type:voice?'voice':'text',id:2}]}}
    timing.observe(r,status)
    const n=log.length
    time+=60000
    timing.observe(r,status)
    assert.equal(log.length,n)
    return log.at(-1)
  }
  const a=start('A','release',0)
  time=1000;timing.queue(a,'failed')
  const b=start('B','text',60000)
  time=120000;timing.action(a,'retry_send')
  time=120500;timing.queue(a,'failed')
  const pending=receive(b,'b',120600)
  time=120610;timing.showedText(pending.r)
  const result=finish(pending,120900)
  assert.equal(result.action.t0,60000)
  assert.equal(result.t6,120610)
  assert.equal(result.voice,undefined)
  time=183000;timing.action(a,'retry_send')
  time=183100;timing.queue(a,'pause')
  time=185000;timing.queue(a,'resume')
  navigator.onLine=false;window.dispatchEvent(new Event('offline'));navigator.onLine=true
  const response=finish(receive(a,'a',187000,false),188000,true)
  assert.deepEqual(response.action,{source:'retry_send',first:0,t0:183000,failures:[1000,120500],pauses:[[183100,185000]]})
  assert.equal(response.page,'offline')
  assert.equal(response.voice,188000)
  assert.equal(response.t5-response.action.t0,4000)
  assert.equal(response.t6-response.action.t0,5000)
  const c=start('C','limit',250000)
  const d=receive(c,'c',254100)
  time=254200;timing.showedText(d.r)
  const last=finish(d,255500)
  assert.deepEqual([last.t5,last.t6,last.t7].map(t=>t-last.action.t0),[4100,4200,5500])
  const row={dataset:{voiceId:'audio'}}
  timing.metric('play',row,42)
  timing.metric('play',row,61)
  assert.deepEqual(log.filter(e=>e.kind==='play'),[{kind:'play',audio_id:'audio',elapsed_ms:42}])
  const x=start('X','text',320000)
  const f=receive(x,'x',321000,false)
  time=320100
  const n=log.length
  timing.observe({...f.r,terminal:true},{...f.sample,processing_state:'success',result:{round_id:'r',messages:[{id:8}]}})
  assert.equal(log.length,n)
  timing.destroy()
  console.log('monotonic clock, rejected retries, pause, offline, N19/N79, replay, clock rollback and independent playback passed')
}
async function run(entry){
  let posts=0
  const events=[]
  const shared=await fixture({intercept:async(req,res,url)=>{
    if(url.pathname==='/api/chat/voice/timing'){
      let body=''
      for await(const b of req) body+=b
      events.push(JSON.parse(body))
      res.writeHead(503).end()
      return true
    }
    if(url.pathname!=='/api/chat/send')return false
    posts++
    let body=''
    for await(const b of req) body+=b
    const id=JSON.parse(body).client_message_id
    const meta={operation:'send',request_id:id,accepted_generation_id:'g',effective_generation_id:'g',generation_id:'g',
      state_revision:'8',source_messages:[{id:1,source:'user',sort_seq:'1'}]}
    res.writeHead(200,{'Content-Type':'text/event-stream'})
    const send=event=>res.write('data: '+JSON.stringify({...meta,...event})+'\n\n')
    send({type:'meta',message_count:2})
    await new Promise(r=>setTimeout(r,120))
    send({type:'done',round_id:'r1',messages:[{id:2,type:'text',content:'有效回复',sort_seq:'2'},
      {id:3,type:'voice',sort_seq:'3',voice:{audio_id:'clip',duration_ms:2300,playable:true}}]})
    res.end()
    return true
  }})
  const {page,context}=await shared.open(entry)
  try{
    await page.locator('#msg-input').fill('不应进入观测事件的输入')
    await page.locator('#send-btn').click()
    await page.locator('.voice-play').waitFor()
    await page.getByText('有效回复').waitFor()
    for(let i=0;i<60&&!events.find(e=>e.outcome==='success');i++) await page.waitForTimeout(30)
    const e=events.find(e=>e.outcome==='success')
    assert(e,JSON.stringify(events))
    assert.equal(e.action.source,'text')
    assert(e.t5-e.action.t0>=100 && e.t5<=e.t6 && e.t6<=e.voice && e.voice<=e.t7)
    assert.equal(posts,1)
    assert.equal(events.filter(e=>e.outcome==='success').length,1)
    assert(!/有效回复|不应进入|clip|ticket|token/.test(JSON.stringify(events)))
    assert.equal(await page.locator('.voice-unheard').count(),1)
    assert.deepEqual(shared.server.errors,[])
    console.log(entry,'mixed reply received, rendered and usable despite rejected timing requests, no text or audio leaked')
  }finally{await context.close();await shared.server.close()}
}
;(async()=>{controlled();for(const entry of ['shell','standalone'])await run(entry)})().catch(e=>{console.error(e);process.exitCode=1})
