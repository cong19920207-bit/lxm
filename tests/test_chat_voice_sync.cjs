// 两个隔离的浏览器上下文共用一份服务端状态。没有新消息时也能清除另一端的未听红点。
const assert=require('node:assert/strict')
const {fixture}=require('./chat_voice_browser_support.cjs')
function clock(){
  const Native=window.Audio
  window.Audio=class {
    constructor(url){
      if (url) return new Native(url)
      this.paused=true
      this.volume=1
      this.currentTime=0
    }
    async play(){this.paused=false; this.currentTime=.1; this.onplaying?.()}
    pause(){this.paused=true}
    load(){}
    removeAttribute(){}
  }
}
async function run(){
  const listened=new Set(),receipts=[],checks=[]
  const rows=[31,32].map(id=>({id,source:'assistant',sort_seq:String(id),message_type:'voice',
    created_at:new Date().toISOString(),is_read:true,voice:{audio_id:'clip'+id,duration_ms:1020,
      playable:true,transcript_available:true,is_listened:false}}))
  const shared=await fixture({intercept:async(req,res,url)=>{
    const p=url.pathname
    const ok=data=>{res.writeHead(200,{'Content-Type':'application/json'});res.end(JSON.stringify({code:0,data}));return true}
    if (p==='/api/chat/timeline'){
      if (!url.searchParams.has('after')) return ok({items:rows,has_more:false})
      const ids=url.searchParams.getAll('heard_id').map(Number)
      checks.push(ids)
      return ok({items:[],has_more:false,listened_ids:ids.filter(id=>listened.has(id))})
    }
    const match=p.match(/^\/api\/chat\/voice\/(clip(31|32))\/(play|audio|listened)$/)
    if (!match) return false
    const [,id,n,op]=match
    if(op==='play')return ok({url:'/api/chat/voice/'+id+'/audio',ticket:'test'})
    if(op==='audio'){res.writeHead(200,{'Content-Type':'audio/mpeg'}).end('synthetic');return true}
    assert.equal(req.method,'POST')
    receipts.push(+n)
    listened.add(+n)
    return ok({id,is_listened:true})
  }})
  const a=await shared.open('shell',{initialize:clock})
  const b=await shared.open('standalone',{initialize:clock})
  const row=(client,n)=>client.page.locator('.msg-row[data-message-id="'+n+'"]')
  try{
    for(const client of [a,b]){
      await row(client,32).locator('.voice-unheard').waitFor()
      assert.equal(await client.page.locator('.voice-unheard').count(),2)
    }
    for(const [player,other,n] of [[a,b,31],[b,a,32]]){
      await other.context.setOffline(true)
      await other.page.waitForFunction(()=>!navigator.onLine)
      const ack=player.page.waitForResponse(r=>r.url().endsWith('/clip'+n+'/listened'))
      await row(player,n).locator('.voice-play').click()
      await ack
      assert.equal(await row(other,n).locator('.voice-unheard').count(),1)
      const sync=other.page.waitForResponse(r=>r.url().includes('/api/chat/timeline?')&&r.url().includes('after=32'))
      await other.context.setOffline(false)
      const response=await sync
      assert.deepEqual((await response.json()).data.items,[])
      assert.deepEqual(new URL(response.url()).searchParams.getAll('heard_id'),n===31?['31','32']:['32'])
      await row(other,n).locator('.voice-unheard').waitFor({state:'detached'})
      assert.equal(await other.page.locator('.voice-unheard').count(),32-n)
      assert.equal(await other.page.locator('.msg-row.ai').count(),2)
      assert.equal(await other.page.locator('.msg-unread-tag').count(),0)
    }
    assert.deepEqual(receipts,[31,32])
    assert.deepEqual(shared.server.errors,[])
    console.log('two H5 contexts, offline then forward sync with no new messages, one receipt per clip passed')
  }catch(e){console.log('checks',checks,'receipts',receipts,shared.server.errors);throw e}
  finally{await a.context.close();await b.context.close();await shared.server.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1})
