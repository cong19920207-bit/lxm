// 真实浏览器播放本地生成的无声 WAV，合成采集源。所有网络请求都留在测试夹具中。
const assert=require('node:assert/strict')
const {fixture}=require('./chat_voice_browser_support.cjs')
const {simulate}=require('./test_chat_voice_record.cjs')
const audio=Buffer.alloc(44+16000*30)
audio.write('RIFF');audio.writeUInt32LE(audio.length-8,4);audio.write('WAVEfmt ',8)
;[16,0x10001,8000,16000,0x100002].forEach((x,i)=>audio.writeUInt32LE(x,16+4*i))
audio.write('data',36);audio.writeUInt32LE(audio.length-44,40)
const track={id:'music',name:'测试',media_version:'1',audio_url:'https://media.invalid/test.wav',
  duration_seconds:30,cover_url:null,cover_version:null}
async function run(entry){
  let calls=0,listened=0
  const shared=await fixture({intercept:async(req,res,url)=>{
    const ok=data=>{res.writeHead(200,{'Content-Type':'application/json'});res.end(JSON.stringify({code:0,data}));return true}
    if(url.pathname.startsWith('/api/voice/'))calls++
    switch(url.pathname){
      case '/api/bgm/catalog': return ok({catalog_version:1,tracks:[track],default_track_id:track.id})
      case '/api/chat/timeline':return ok({items:url.searchParams.has('after')?[]:[{id:1,source:'assistant',
        message_type:'voice',sort_seq:'1',is_read:true,voice:{audio_id:'v1',playable:true,duration_ms:30000}}],has_more:false})
      case '/api/chat/voice/v1/play':return ok({ticket:'fixture',url:'/api/chat/voice/v1/audio'})
      case '/api/chat/voice/v1/audio':res.writeHead(200,{'Content-Type':'audio/wav'}).end(audio);return true
      case '/api/chat/voice/v1/listened':listened++;return ok({id:'v1',is_listened:true})
    }
    return false
  }})
  const {page,context}=await shared.open(entry,{initialize:'('+simulate.toString()+')(true)'})
  const play=page.locator('.voice-play')
  const occupied=value=>page.evaluate(occupied=>dispatchEvent(new CustomEvent('voice:audio-occupancy',{detail:{occupied}})),value)
  const press=async()=>{
    const box=await page.locator('.chat-voice-hold').boundingBox()
    await page.mouse.move(box.x+box.width/2,box.y+box.height/2)
    await page.mouse.down()
  }
  try{
    await page.route('https://media.invalid/**',route=>route.fulfill({headers:{'access-control-allow-origin':'*'},contentType:'audio/wav',body:audio}))
    await page.evaluate(()=>{
      window.music=window.AppShell?.services.audio || BgmPage.getCurrent()
      window.activities=()=>music.activities?.state().map(a=>a.kind) || [
        ...(music.ducking.state().count?['short']:[]),...(music.mediaActivities.state().count?['recording']:[])]
    })
    await page.waitForFunction(()=>music.state().track)
    await page.evaluate(()=>music.player.play('home',{gesture:true}))
    await page.waitForFunction(()=>music.state().actual==='playing')
    await play.click()
    await page.locator('.voice-play.is-playing').waitFor()
    assert.deepEqual(await page.evaluate(()=>activities()),['short'])
    await page.evaluate(()=>music.player.pause())
    await play.click()
    await page.waitForFunction(()=>!activities().length && music.state().actual!=='playing')
    assert.equal(await page.evaluate(()=>music.state().intent),'pause')
    await page.locator('.chat-voice-mode').click()
    await page.locator('.chat-mic-notice').getByText('继续',{exact:true}).click()
    await page.locator('.chat-mic-notice').waitFor({state:'hidden'})
    await page.evaluate(()=>music.player.play('home',{gesture:true}))
    await page.waitForFunction(()=>music.state().actual==='playing')
    await play.click()
    await page.locator('.voice-play.is-playing').waitFor()
    await press()
    await page.waitForFunction(()=>sim.live && sim.sockets.length && music.state().actual!=='playing')
    assert.deepEqual(await page.evaluate(()=>activities()),['recording'])
    assert.equal(await play.getAttribute('aria-pressed'),'false')
    await play.evaluate(b=>b.click())
    assert.equal(await play.getAttribute('aria-pressed'),'false')
    await page.mouse.move(100,120)
    await page.mouse.up()
    await page.waitForFunction(()=>!sim.live && !activities().length && music.state().actual==='playing')
    assert.equal(await play.getAttribute('aria-pressed'),'false')
    await press()
    await page.waitForFunction(()=>sim.live)
    await occupied(true)
    await page.mouse.up()
    await page.waitForFunction(()=>!sim.live && !activities().length)
    const count=await page.evaluate(()=>sim.requests)
    await press()
    await page.mouse.up()
    await play.click()
    assert.deepEqual(await page.evaluate(()=>[sim.requests,activities()]),[count,[]])
    await occupied(false)
    await play.click()
    await page.locator('.voice-play.is-playing').waitFor()
    await occupied(true)
    await occupied(false)
    await page.waitForFunction(()=>!activities().length)
    assert.equal(await play.getAttribute('aria-pressed'),'false')
    assert.equal(listened,1)
    assert.equal(calls,0)
    assert.deepEqual(shared.state.posts,[])
    assert.deepEqual(shared.server.errors,[])
    console.log(entry,'local WAV, BGM, manual pause, mic priority, cancel, call interruption, no implicit resume or chat send passed')
  } catch (e) {
    console.error(entry,shared.server.errors,await page.evaluate(()=>[music?.state()?.actual,music?.state()?.intent,activities(),sim.requests,sim.live]))
    throw e
  } finally {await context.close();await shared.server.close()}
}
;(async()=>{for(const entry of ['shell','standalone'])await run(entry)})().catch(e=>{console.error(e);process.exitCode=1})
