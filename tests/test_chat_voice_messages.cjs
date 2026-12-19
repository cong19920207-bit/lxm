const assert=require('node:assert/strict')
const {fixture}=require('./chat_voice_browser_support.cjs')
const voice=(id,source,duration_ms)=>({id,source,message_type:'voice',sort_seq:String(id),is_read:source==='user'?null:false,
  created_at:new Date().toISOString(),voice:{audio_id:'a'+id,duration_ms,playable:true,transcript_available:true,
    is_listened:source==='user'?null:false}})
const mixed=[voice(2,'assistant',810),{id:3,source:'assistant',sort_seq:'3',message_type:'text',content:'记得休息哦',is_read:false},
  voice(4,'assistant',7101)]
function mockPlayback(){
  const Native=window.Audio
  window.players=[]
  window.Audio=class {
    constructor(url) {
      if(url) return new Native(url)
      this.volume=1
      this.currentTime=0
      this.paused=true
    }
    async play(){
      this.paused=false
      players.push(this)
      this.onplaying?.()
    }
    pause(){this.paused=true}
    load(){}
    removeAttribute(){this.src=''}
  }
}
async function run(entry){
  const log=[],reads=[]
  let revoked=false, denied=false
  const shared=await fixture({intercept:async(req,res,url)=>{
    const p=url.pathname
    const ok=data=>{res.writeHead(200,{'Content-Type':'application/json'});res.end(JSON.stringify({code:0,data}));return true}
    const unread=mixed.filter(m=>!reads.includes('/api/chat/messages/assistant/'+m.id+'/read'))
    if (p==='/api/chat/unread')return ok({count:unread.length,first_unread:unread[0],latest_unread:unread.at(-1)})
    if (p==='/api/chat/unread/status')return ok({unread})
    if (p==='/api/chat/timeline') return ok({items:url.searchParams.has('after')?[]:[voice(1,'user',2145),...mixed],
      has_more:false,listening_notices:[{message_id:4,round_id:'r1',listening_notice:'unconfirmed'}]})
    if (p.endsWith('/read')){reads.push(p);return ok({})}
    if (p==='/api/chat/send') {
      let raw=''
      for await (const b of req)raw+=b
      const id=JSON.parse(raw).client_message_id
      const meta={type:'meta',operation:'send',request_id:id,generation_id:'g',effective_generation_id:'g',
        state_revision:'12',source_messages:[{id:5,source:'user',sort_seq:'5'}]}
      const messages=mixed.map((m,i)=>({...m,id:6+i,sort_seq:String(6+i),voice:m.voice?{...m.voice,audio_id:'a'+(6+i)}:null}))
      res.writeHead(200,{'Content-Type':'text/event-stream'})
      for(const event of [meta,{...meta,type:'done',round_id:'r2',messages,listening_notice:'unconfirmed'}])
        res.write('data: '+JSON.stringify(event)+'\n\n')
      res.end()
      return true
    }
    const match=p.match(/^\/api\/chat\/voice\/(a\d+)\/(.*)$/)
    if(!match)return false
    const [,id,op]=match
    assert(req.headers.authorization?.startsWith('Bearer '))
    assert.equal(url.search,'')
    log.push(id+'/'+op)
    if(op==='play')return ok({url:'/api/chat/voice/'+id+'/audio',ticket:'test-'+id})
    if(op==='audio'){
      assert.equal(req.headers['x-chat-voice-ticket'],'test-'+id)
      if(revoked || denied || log.filter(x=>x===id+'/audio').length===1)res.writeHead(revoked?410:403).end()
      else res.writeHead(200,{'Content-Type':'audio/mpeg'}).end(Buffer.from('mock audio'))
      return true
    }
    if(op==='transcript')return ok({id,content:'仅在展开后显示 '+id})
    return ok({id,is_listened:true,viewed:true})
  }})
  const {page,context}=await shared.open(entry,{initialize:mockPlayback})
  const row=n=>page.locator('.msg-row[data-message-id="'+n+'"]')
  const play=n=>row(n).locator('.voice-play').click()
  const count=(n,op)=>log.filter(x=>x==='a'+n+'/'+op).length
  const until=async fn=>{for(let i=0;i<100&&!fn();i++)await page.waitForTimeout(25);assert(fn())}
  try {
    await row(4).locator('.voice-play').waitFor()
    await row(4).locator('.voice-play').evaluate(button=>{
      const cover=document.createElement('div')
      cover.id='test-cover'
      cover.style.cssText='position:absolute;top:0;bottom:0;left:70px;width:20px;background:white;z-index:10'
      button.parentElement.parentElement.style.position='relative'
      button.parentElement.parentElement.append(cover)
    })
    assert.equal(await row(2).locator('.voice-play').innerText(),'1″')
    assert.equal(await row(4).locator('.voice-play').innerText(),'8″')
    assert.equal(await page.locator('.voice-unheard').count(),2)
    assert.equal(await page.locator('.voice-listening-note').count(),1)
    assert.equal(await row(1).locator('.voice-unheard').count(),0)
    const widths=await page.locator('.voice-play').evaluateAll(b=>b.map(v=>v.getBoundingClientRect().width))
    assert(widths[1]<widths[0] && widths[0]<widths[2])
    await until(()=>reads.includes('/api/chat/messages/assistant/3/read'))
    await page.waitForTimeout(250)
    assert(!reads.includes('/api/chat/messages/assistant/4/read'))
    await page.locator('#test-cover').evaluate(el=>el.remove())
    await until(()=>reads.includes('/api/chat/messages/assistant/4/read'))
    assert.deepEqual(log,[])
    await row(1).getByRole('button',{name:'语音操作'}).click()
    await row(1).getByText('转文字').click()
    await row(1).getByText('语音识别结果').waitFor()
    const b=await row(2).locator('.voice-play').boundingBox()
    await page.mouse.move(b.x+22,b.y+22)
    await page.mouse.down();await page.waitForTimeout(550);await page.mouse.up()
    await row(2).getByText('转文字').click()
    await row(2).getByText('仅在展开后显示 a2').waitFor()
    await row(2).getByText('收起文字').click()
    await row(2).getByRole('button',{name:'语音操作'}).click()
    await row(2).getByText('转文字').click()
    await row(2).getByText('仅在展开后显示 a2').waitFor()
    assert.equal(count(2,'transcript-viewed'),1)
    assert.equal(count(2,'listened'),0)
    assert.equal(count(2,'play'),0)
    await play(2)
    await page.waitForFunction(()=>players.length===1)
    assert.equal(count(2,'play'),2)
    assert.equal(await page.locator('.is-playing.voice-play').count(),0)
    await play(2)
    assert.equal(count(2,'listened'),0)
    assert.equal(await row(2).locator('.voice-unheard').count(),1)
    await play(2)
    await page.waitForFunction(()=>players.length===2)
    await page.evaluate(()=>{Object.defineProperty(navigator,'onLine',{configurable:true,value:false});players[1].currentTime=.2})
    await row(2).locator('.voice-play.is-playing').waitFor()
    assert.equal(await row(2).locator('.voice-unheard').count(),0)
    assert.equal(count(2,'listened'),0)
    assert.equal(await page.evaluate(()=>localStorage.getItem('chat_listened:1:a2')),'1')
    await page.evaluate(()=>{delete navigator.onLine;window.dispatchEvent(new Event('online'))})
    await until(()=>count(2,'listened')===1)
    await play(1)
    await page.waitForFunction(()=>players.length===3)
    assert.equal(await page.evaluate(()=>players[1].paused),true)
    await page.evaluate(()=>players[2].currentTime=.15)
    await row(1).locator('.is-playing').waitFor()
    assert.equal(count(1,'listened'),0)
    await page.evaluate(()=>players[2].onended())
    assert.equal(await page.locator('.voice-play.is-playing').count(),0)
    denied=true
    await play(4)
    await row(4).getByText('播放失败，点击重试').waitFor()
    assert.equal(count(4,'play'),2)
    assert.equal(await row(4).locator('.voice-unheard').count(),1)
    revoked=true
    await row(4).getByText('播放失败，点击重试').click()
    await row(4).getByText('语音已失效').waitFor()
    assert.equal(await row(4).locator('.voice-play').isDisabled(),true)
    await page.locator('#msg-input').fill('再来一组')
    await page.locator('#send-btn').click()
    await row(8).locator('.voice-play').waitFor()
    assert.deepEqual(await page.locator('.msg-row[data-message-id]').evaluateAll(rows=>rows.map(r=>r.dataset.messageId)),
      ['1','2','3','4','5','6','7','8'])
    assert.equal(await page.locator('.voice-listening-note').count(),2)
    assert.equal(await row(7).locator('.msg-content').innerText(),'记得休息哦')
    assert.equal(count(2,'listened'),1)
    assert.deepEqual(shared.server.errors,[])
    console.log(entry,'mixed timeline and SSE, full visibility read, long press + accessible transcript, expiring grants, offline listened and revoked audio passed')
  }catch(err){console.error(entry,log,reads,shared.server.errors,await page.locator('#chat-messages').innerText());throw err}
  finally {await context.close();await shared.server.close()}
}
;(async()=>{for(const entry of ['shell','standalone'])await run(entry)})().catch(err=>{console.error(err);process.exitCode=1})
