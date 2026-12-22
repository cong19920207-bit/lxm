// 真浏览器运行两个聊天入口，使用受控 SSE、状态查询和音频采样，避免等待外部模型。
const assert = require('node:assert/strict')
const {fixture} = require('./chat_voice_browser_support.cjs')
const {simulate,processor} = require('./test_chat_voice_record.cjs')

async function run(entry) {
  const streams = new Map()
  const history = Array.from({length:20},(_,i)=>({
    id:i+1,sort_seq:String(i+1),source:'user',content:'以前的消息 '+i,
    created_at:new Date(Date.now()-45000).toISOString(),delivery_status:'delivered'
  }))
  const shared = await fixture({async intercept(req,res,url) {
    const path=url.pathname
    const reply = data => {
      res.writeHead(200,{'Content-Type':'application/json'})
      res.end(JSON.stringify({code:0,data}))
      return true
    }
    if (path==='/api/chat/timeline') return reply({items:history,has_more:false})
    if (path==='/api/chat/send' || path==='/api/chat/resend') {
      let raw=''
      for await (const chunk of req) raw+=chunk
      const body=JSON.parse(raw)
      const id=body.client_message_id || body.client_resend_id
      const seq=30+streams.size*3
      const source=body.client_resend_id ? seq-3 : seq
      const info={operation:path.split('/').at(-1),request_id:id,admission_state:'accepted',
        generation_id:'g'+seq,effective_generation_id:'g'+seq,accepted_generation_id:'g'+seq,
        state_revision:String(seq),source_messages:[{source:'user',id:source,sort_seq:String(source)}],
        effective_deadline_at:new Date(Date.now()+180000).toISOString(),processing_state:'pending'}
      const frame=data=>res.write('data: '+JSON.stringify(data)+'\n\n')
      const meta=()=>frame({...info,type:'meta',message_count:1})
      const done=message=>{
        const result={round_id:'round'+seq,messages:[{id:seq+1,sort_seq:String(seq+1),type:'text',...message}]}
        Object.assign(info,{processing_state:'success',state_revision:String(seq+1),result})
        frame({type:'done',state_revision:info.state_revision,...result})
        res.end()
      }
      streams.set(id,{body,info,frame,meta,done,seq})
      res.writeHead(200,{'Content-Type':'text/event-stream'})
      res.flushHeaders()
      if (body.content!=='延迟首包') meta()
      return true
    }
    if (req.method==='GET' && path.startsWith('/api/chat/submissions/')) {
      const id=Buffer.from(path.split('/').at(-1).slice(4),'base64url').toString()
      return reply(streams.get(id).info)
    }
    return false
  }})
  const {page,context}=await shared.open(entry,{initialize:'('+simulate.toString()+')();\n'+processor})
  const input=page.locator('#msg-input'), list=page.locator('#chat-messages')
  const bubble=list.locator('.thinking-bubble')
  const state=async (count,label='在线')=>{
    assert.equal(await bubble.count(),count)
    assert.equal(await page.locator('.bar-profile .online-text').textContent(),label)
    if (count) assert.ok(await bubble.isVisible())
  }
  const move=ms=>page.clock.fastForward(ms)
  const top=()=>list.evaluate(el=>el.scrollTop)
  const send=async text=>{
    const seq=30+streams.size*3
    await input.fill(text)
    const headers=page.waitForResponse(r=>r.url().endsWith('/api/chat/send'))
    await page.locator('#send-btn').click()
    await headers
    if (text!=='延迟首包') await list.locator('[data-message-id="'+seq+'"]').waitFor()
    return [...streams.values()].at(-1)
  }
  try {
    await page.locator('.chat-voice-mode').waitFor()
    await list.locator('[data-message-id="20"]').waitFor()
    if (entry==='shell') await page.emulateMedia({reducedMotion:'no-preference'})
    // 中间值对应 2.5s 静默、4s 显示、2.5s 间歇、4s 显示、5s 间歇。
    await page.evaluate(()=>{Math.random=()=>.5})
    const start=Date.now()
    await page.clock.install({time:new Date(start)})
    await page.clock.pauseAt(new Date(start+500))
    const first=await send('延迟首包')
    await state(0)
    await move(2100)
    await list.locator('[data-message-id="30"]').waitFor()
    await state(0)
    await move(600)
    await state(1)
    const animation=()=>bubble.evaluate(el=>[getComputedStyle(el.closest('.msg-row')).animationDuration,
      getComputedStyle(el.querySelector('.loading-dots span')).animationName])
    assert.deepEqual(await animation(),entry==='shell'?['0.2s','chat-thinking-breathe']:['0s','none'])
    const anchored=await top()
    await input.focus()
    await state(1)
    await move(3600)
    if (entry==='shell') assert.equal((await animation())[0],'0.3s')
    await move(400)
    await state(0)
    assert.equal(await top(),anchored,'间歇不改变滚动位置')
    await move(2500)
    await state(1)
    assert.equal(await top(),anchored)
    await input.fill('补充')
    await state(0)
    await move(2950)
    await state(0)
    await move(100)
    await state(1)
    await input.dispatchEvent('compositionstart')
    await move(6100)
    await state(0)
    await input.dispatchEvent('compositionend')
    await move(3100)
    await state(1)
    await move(3500)
    await state(0)
    await move(100)
    await state(0,'思考中')
    first.meta()
    first.done({content:'现在就回复'})
    await page.getByText('现在就回复',{exact:true}).waitFor()
    await state(0)
    assert.equal(await input.inputValue(),'补充')

    const second=await send('快速回复')
    await move(1200)
    second.done({content:'很快'})
    await page.getByText('很快',{exact:true}).waitFor()
    await state(0)
    const third=await send('正在等')
    await move(2600)
    await state(1)
    const fourth=await send('补发一条')
    third.info.processing_state='superseded'
    await move(1900)
    await state(0)
    await list.evaluate(el=>el.scrollTop-=240)
    const scroll=await top()
    await move(900)
    await state(1)
    assert.equal(await top(),scroll,'上翻历史时不拉回底部')
    await input.fill('我还在打字')
    await state(0)
    fourth.frame({type:'delta',message_index:0,content:'先回一句'})
    await page.getByText('先回一句',{exact:true}).waitFor()
    await move(7300)
    await state(0)
    fourth.done({content:'先回一句'})
    await list.locator('[data-message-id="'+(fourth.seq+1)+'"]').waitFor()
    assert.equal(await top(),scroll,'真实回复不打断上翻')

    const fifth=await send('继续说')
    await move(2700)
    await state(1)
    await page.clock.resume()
    await page.locator('.chat-voice-mode').click()
    await page.locator('.chat-mic-notice').getByText('继续',{exact:true}).click()
    const box=await page.locator('.chat-voice-hold').boundingBox()
    const hold=async()=>{
      const prior=await page.evaluate(()=>sim.nodes)
      await page.mouse.move(box.x+20,box.y+15)
      await page.mouse.down()
      await state(0)
      await page.waitForFunction(n=>sim.nodes>n && sim.ws.readyState===1,prior)
      await page.evaluate(()=>sim.push(16000))
    }
    await hold()
    await page.mouse.move(box.x+20,box.y-100)
    await page.mouse.up()
    await state(1)
    await page.evaluate(()=>sim.defer=true)
    await hold()
    await page.mouse.up()
    await page.waitForFunction(()=>sim.sockets.at(-1).controls.at(-1)?.type==='end')
    await move(3000)
    await state(0)
    assert.equal(streams.size,5)
    await page.evaluate(()=>sim.ws.reply())
    await list.locator('[data-message-id="45"]').waitFor()
    fifth.info.processing_state='superseded'
    const voice=[...streams.values()].at(-1)
    assert.ok(voice.body.voice_draft_id)
    await move(1600)
    await state(0)
    await move(1200)
    await state(1)
    voice.done({type:'voice',message_type:'voice',voice:{audio_id:'reply',duration_ms:2200,playable:true}})
    await list.locator('[data-message-id="46"] .voice-play').waitFor()
    await state(0)
    await page.locator('.chat-voice-mode').click()
    const last=await send('中断')
    await move(2700)
    await state(1)
    last.info.processing_state='unverified'
    await move(2300)
    await list.locator('[data-message-id="48"] .msg-sync-status').waitFor()
    await state(0)
    await move(25000)
    await state(0)
    Object.assign(last.info,{processing_state:'failed',status_reason:'deadline_exceeded',can_resend:true,
      state_revision:'49',group_id:'retry',group_version:'49'})
    await move(2300)
    await list.locator('.msg-bang').click()
    await list.locator('[data-message-id="48"][data-processing="pending"]').waitFor()
    await move(1900)
    await state(0)
    await move(900)
    await state(1)
    const retry=[...streams.values()].at(-1)
    assert.equal(retry.body.group_id,'retry')
    retry.done({content:'这次回复成功'})
    await page.getByText('这次回复成功',{exact:true}).waitFor()
    await state(0)
    assert.deepEqual(shared.server.errors,[])
    console.log('PASS',entry,'delay, pauses, typing/IME, 25s, replies, resubmission, scroll, record/cancel/upload, voice, unverified')
  } finally {
    await context.close()
    await shared.server.close()
  }
}
;(async()=>{for(const entry of ['shell','standalone']) await run(entry)})().catch(err=>{console.error(err);process.exitCode=1})
