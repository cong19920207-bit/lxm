// 时间线前缀模拟展示到任意位置时连接中断。恢复按正式 ID 合并，刷新与补拉不触发播放或计时。
const assert=require('node:assert/strict')
const {fixture}=require('./chat_voice_browser_support.cjs')
const rows=[
  {id:11,voice:{audio_id:'first',duration_ms:3100,is_listened:true,playable:true,transcript_available:true}},
  {id:12,content:'请记得带证件。'},
  {id:13,voice:{audio_id:'third',duration_ms:800,is_listened:false,playable:true,transcript_available:true}},
  {id:14,content:'这是原位回退的文字',voice_fallback:true},
].map(m=>({...m,source:'assistant',sort_seq:String(m.id),message_type:m.voice?'voice':'text',
  is_read:true,created_at:new Date().toISOString()}))
async function run(entry,cut){
  let complete=false,forward=0
  const unexpected=[]
  const shared=await fixture({intercept:async(req,res,url)=>{
    const p=url.pathname
    if(p==='/api/chat/timeline'){
      const cursor=url.searchParams.get('after')
      if(cursor!==null)forward++
      const items=rows.slice(0,complete?rows.length:cut).filter(r=>r.id>+(cursor||0))
      const listening_notices=items.some(m=>m.id===14)?[{message_id:14,round_id:'r',listening_notice:'unconfirmed'}]:[]
      res.writeHead(200,{'Content-Type':'application/json'}).end(JSON.stringify({code:0,data:{items,has_more:false,listening_notices}}))
      return true
    }
    if(p.startsWith('/api/chat/voice/')&&!p.endsWith('/capabilities')||p.endsWith('/read')||p==='/api/chat/send')unexpected.push(p)
    return false
  }})
  const {page,context}=await shared.open(entry)
  const list=page.locator('#chat-messages .msg-row.ai')
  async function check(){
    await page.locator('.voice-listening-note').waitFor()
    const snapshot=await list.evaluateAll(rr=>rr.map(r=>[r.dataset.messageId,r.dataset.voiceId||
      r.querySelector('.msg-content').textContent,!!r.querySelector('.voice-unheard')]))
    assert.deepEqual(snapshot,[['11','first',false],['12','请记得带证件。',false],['13','third',true],['14','这是原位回退的文字',false]])
    assert.equal(await page.locator('.voice-listening-note').count(),1)
    assert.equal(await page.locator('.msg-unread-tag').count(),0)
    assert.deepEqual(unexpected,[])
  }
  try{
    await list.nth(cut-1).waitFor()
    assert.equal(await list.count(),cut)
    await context.setOffline(true)
    await page.waitForFunction(()=>!navigator.onLine)
    complete=true
    await context.setOffline(false)
    await check()
    assert(forward>0)
    await page.reload()
    if(entry==='shell'){
      await page.locator('#app-entry-direct').click({timeout:2200}).catch(()=>{})
    }
    await check()
    assert.deepEqual(shared.server.errors,[])
    console.log(entry,'offline after item',cut,'forward recovery and reload preserve all messages, reads and one notice')
  }catch(err){console.log(entry,cut,forward,shared.server.errors,await page.locator('body').innerText().then(s=>s.slice(0,240)));throw err}
  finally{await context.close();await shared.server.close()}
}
;(async()=>{for(const entry of ['shell','standalone'])for(const cut of [1,2,3,4])await run(entry,cut)})()
  .catch(e=>{console.error(e);process.exitCode=1})
