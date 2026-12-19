const assert=require('node:assert/strict')
const {fixture}=require('./chat_voice_browser_support.cjs')

const cases=[
  ['not_selected','这次没能发出语音',true],
  ['model_invalid','这次回复没能生成',true],
  ['conflict','这些要求没法同时满足，请重新说明',false],
  ['conflict','这些要求没法同时满足，请重新说明',false],
  ['content_blocked','消息包含不适当内容，请修改后重试',false],
  ['fallback','原位回退文字',false],
  ['unverified','待核实',false],
]
async function run(entry){
  let seq=0, latest=null, limit=false
  const retries=[]
  const shared=await fixture({intercept:async(req,res,url)=>{
    const p=url.pathname
    const response=(data,code=0)=>{
      res.writeHead(200,{'Content-Type':'application/json'})
      res.end(JSON.stringify({code,data}))
      return true
    }
    if(p==='/api/chat/resend-eligibility' && latest){
      return response({...latest,can_resend:latest.can_resend&&!limit,
        retry_denied_reason:limit?'limit':null,message_ids:latest.can_resend&&!limit?[seq]:[]})
    }
    if(!['/api/chat/send','/api/chat/resend'].includes(p))return false
    let raw=''
    for await(const b of req)raw+=b
    const body=JSON.parse(raw)
    if(p.endsWith('/resend')){
      retries.push(body)
      if(retries.length===1){
        latest={...latest,group_id:'other-group',group_version:'44',can_resend:false}
        return response(null,10107)
      }
      limit=true
      return response(null,10105)
    }
    const [reason,message,allowed]=cases[seq++]
    const item={source:'user',id:seq,sort_seq:String(seq)}
    latest={operation:'send',request_id:body.client_message_id,admission_state:'accepted',
      source_messages:[item],accepted_generation_id:'g'+seq,effective_generation_id:'g'+seq,
      group_id:'group'+seq,group_version:String(seq),can_resend:allowed,state_revision:String(seq),
      capacity_revision:String(seq),pending_message_ids:[]}
    if (reason==='fallback')return response({...latest,processing_state:'success',result:{round_id:'round',
      listening_notice:'unconfirmed',messages:[{id:30,type:'text',sort_seq:'30',content:message,voice_fallback:true}]}})
    if (reason==='unverified')return response({...latest,processing_state:'unverified'})
    return response({...latest,processing_state:'failed',failure_reason:reason,failure_message:message})
  }})
  const {page,context}=await shared.open(entry)
  try{
    for(const [i,[reason,message,allowed]] of cases.entries()){
      await page.waitForTimeout(325)
      await page.locator('#msg-input').fill('测试 '+(i+1))
      await page.locator('#send-btn').click()
      const row=page.locator('.msg-row.user[data-message-id="'+(i+1)+'"]')
      await row.waitFor()
      if(reason==='fallback'){
        const reply=page.locator('.msg-row.ai[data-message-id="30"]')
        await reply.getByText(message).waitFor()
        assert.equal(await reply.locator('.voice-listening-note').count(),1)
        assert.equal(await reply.locator('.voice-unheard,.voice-play,.voice-failure').count(),0)
      }else await row.getByText(message,{exact:false}).first().waitFor()
      const bang=row.locator('.msg-bang'), hint=row.locator('.voice-failure button')
      assert.equal(await bang.isVisible(),allowed)
      assert.equal(await hint.isVisible(),allowed)
      if(allowed){
        await page.waitForTimeout(325)
        await (i===0?hint:bang).click()
        await bang.waitFor({state:'detached'})
        assert.equal(await hint.isVisible(),false)
        assert.equal(retries.length,i+1)
        assert.equal(retries[i].group_id,'group'+(i+1))
        assert.equal(retries[i].group_version,String(i+1))
        if(i===1)await row.getByText(/重试次数已用完/).waitFor()
      }
    }
    assert.equal(seq,7)
    assert.equal(retries.length,2)
    assert.deepEqual(shared.server.errors,[])
    console.log(entry,'seven feedback states, stale target, exhausted quota, fallback and unverified passed')
  }catch(e){console.log(entry,await page.locator('#chat-messages').innerText(),shared.server.errors);throw e}
  finally{await context.close();await shared.server.close()}
}
;(async()=>{for(const entry of ['shell','standalone'])await run(entry)})().catch(e=>{console.error(e);process.exitCode=1})
