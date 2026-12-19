const assert=require('node:assert/strict')
const {fixture}=require('./chat_voice_browser_support.cjs')
const {simulate,processor}=require('./test_chat_voice_record.cjs')

async function run(entry,shared) {
  const {page,context}=await shared.open(entry,{initialize:'('+simulate.toString()+')();\n'+processor})
  const prepared=[], posts=[], abandon=[], drafts=new Map()
  let mode='accepted', manual='unverified', windowMs=240000
  const response=(route,data,code=0)=>route.fulfill({json:{code,data}})
  const receipt=id=>({operation:'send',request_id:id,admission_state:'accepted',processing_state:'pending',
    state_revision:'15',source_messages:[{source:'user',id:posts.findIndex(p=>p.client_message_id===id)+901,sort_seq:'901'}],
    effective_generation_id:'g-'+id,effective_deadline_at:new Date(Date.now()+180000).toISOString()})
  await page.route('**/api/chat/submissions/send/**',async route=>{
    const req=route.request()
    const [,key,action]=new URL(req.url()).pathname.match(/send\/b64\.([\w-]+)(?:\/(\w+))?$/)
    const id=Buffer.from(key,'base64url').toString('utf8')
    if (action==='prepare') {
      prepared.push([id,req.postDataJSON()])
      return response(route,{request_id:id,operation:'send',prepared_at:new Date().toISOString(),
        window_until:new Date(Date.now()+windowMs).toISOString()})
    }
    if (action==='abandon') {
      abandon.push([id,req.method()])
      if (req.method()==='POST' && manual==='lost') return route.abort()
      return response(route,{abandon_state:manual,accepted_generation_id:manual==='accepted'?'old':undefined})
    }
    if (mode==='confirmed') return response(route,receipt(id))
    return response(route,{operation:'send',request_id:id,admission_state:'not_found',processing_state:null})
  })
  await page.route('**/api/chat/send',async route=>{
    const body=route.request().postDataJSON()
    posts.push(body)
    if(mode==='unknown' || mode==='confirmed') return route.abort()
    if(mode==='rejected') {mode='accepted';return response(route,null,10104)}
    return response(route,receipt(body.client_message_id))
  })
  await page.route('**/api/chat/voice/drafts/*',async route=>{
    const req=route.request(),id=req.url().split('/').at(-1)
    if(req.method()==='DELETE'){drafts.set(id,'cancelled');return response(route,{draft_id:id,state:'cancelled'})}
    const state=drafts.get(id)||'ready'
    return response(route,{draft_id:id,state,can_submit:state==='ready',expires_at:new Date(Date.now()+600000).toISOString()})
  })
  await page.route('**/api/chat/voice/drafts/*/retry',async route=>{
    const id=route.request().url().split('/').at(-2)
    assert.equal(drafts.get(id),'retryable')
    return response(route,{draft_id:id,state:'receiving',ticket:'1.fixture'})
  })
  let lastText=0
  const send=async text=>{
    await page.waitForTimeout(Math.max(0,340-(Date.now()-lastText)))
    await page.locator('#msg-input').fill(text)
    await page.locator('#send-btn').click()
    lastText=Date.now()
  }
  const click=label=>page.getByRole('button',{name:label,exact:true}).first().click()
  const row=text=>page.locator('.msg-row.user').filter({hasText:text}).first()
  const waitId=async text=>row(text).locator('.chat-queue-state').waitFor({state:'detached'})
  const waitPosts=async n=>{
    for(let k=0;k<120 && posts.length<n;k++) await page.waitForTimeout(25)
    assert.equal(posts.length,n)
  }
  const hold=async ()=>{
    await page.locator('.chat-voice-mode').click()
    if (await page.locator('.chat-mic-notice').isVisible()) await click('继续')
    const box=await page.locator('.chat-voice-hold').boundingBox()
    const n=await page.evaluate(()=>{sim.defer=true;return sim.sockets.length})
    await page.mouse.move(box.x+20,box.y+15)
    await page.mouse.down()
    await page.waitForFunction(n=>sim.sockets.length===n+1 && sim.ws.readyState===1,n)
    await page.evaluate(()=>sim.push(16043))
    await page.mouse.up()
    await page.waitForFunction(()=>sim.ws.record.controls.at(-1)?.type==='end')
    await page.locator('.chat-voice-mode').click()
    return shared.state.drafts.at(-1).client_message_id
  }
  try {
    const voice=await hold()
    await send('B 排队')
    await send('C 取消')
    await row('C 取消').getByRole('button',{name:'取消'}).click()
    assert.equal(await row('C 取消').count(),0)
    assert.match(await row('B 排队').innerText(),/等待发送/)
    assert.equal(posts.length,0)
    assert.equal(prepared.length,0)
    await page.evaluate(()=>sim.ws.reply())
    await waitPosts(2)
    await waitId('B 排队')
    assert.equal(posts[0].client_message_id,voice)
    assert.equal(posts[0].content,undefined)
    assert(posts[0].voice_draft_id)
    assert.equal(posts[1].content,'B 排队')
    assert.deepEqual(prepared,[[voice,{voice_draft_id:posts[0].voice_draft_id}],[posts[1].client_message_id,{}]])
    assert.equal(await page.locator('.msg-row.user[data-message-id]').count(),2)
    mode='unknown'
    await send('窗口内确认')
    await send('不用等回复')
    await waitPosts(3)
    mode='confirmed'
    await page.evaluate(()=>window.dispatchEvent(new Event('online')))
    await waitPosts(4)
    mode='accepted'
    await page.evaluate(()=>window.dispatchEvent(new Event('online')))
    // Restore confirmation for the last pre-meta disconnect, then reject a new head explicitly.
    mode='confirmed'
    await page.evaluate(()=>window.dispatchEvent(new Event('online')))
    await page.locator('[data-message-id="904"]').waitFor()
    mode='rejected'
    await send('容量拒绝')
    await send('正常放行')
    await waitPosts(6)
    await row('容量拒绝').getByText('重试发送').click()
    await waitPosts(7)
    assert.equal(posts[4].client_message_id,posts[6].client_message_id)
    assert.equal(await row('容量拒绝').count(),1)
    await page.locator('[data-message-id="905"]').waitFor()
    mode='unknown';windowMs=450
    await send('待核实甲')
    await send('暂停乙')
    await waitPosts(8)
    const id=posts[7].client_message_id
    await click('放弃本次发送')
    await page.locator('dialog[open]').getByText('返回',{exact:true}).click()
    assert.equal(abandon.length,0)
    await click('再次核实')
    await send('暂停丙')
    await click('放弃本次发送')
    manual='lost'
    await click('确认放弃')
    await page.getByText(/暂时无法确认是否已发送/).first().waitFor()
    assert.deepEqual(abandon,[[id,'POST']])
    assert.equal(posts.length,8)
    assert.match(await row('暂停乙').innerText(),/待本人确认/)
    manual='abandoned'
    await page.reload()
    if (entry==='shell') {
      await page.locator('#app-entry-skip-animation').click({timeout:2200}).catch(()=>{})
      await page.locator('#app-entry-direct').click({timeout:3000}).catch(()=>{})
    }
    await page.getByText('已放弃发送',{exact:true}).first().waitFor()
    assert.deepEqual(abandon,[[id,'POST'],[id,'GET']])
    await page.evaluate(()=>window.dispatchEvent(new Event('online')))
    await page.waitForTimeout(120)
    assert.equal(posts.length,8)
    mode='accepted';windowMs=240000
    await click('继续发送')
    await waitPosts(10)
    assert.deepEqual(posts.slice(8).map(p=>p.content),['暂停乙','暂停丙'])
    assert.equal(posts.filter(p=>p.client_message_id===id).length,1)
    console.log(entry,'voice → text, queue cancel, rejection retry, pending release, fixed cutoff, lost abandon and manual continuation passed')
    const original=await hold()
    const end=await page.evaluate(()=>sim.ws.record.controls.at(-1))
    const did=await page.evaluate(()=>sim.ws.record.url.split('/').at(-2))
    drafts.set(did,'retryable')
    await page.evaluate(draft_id=>{
      sim.ws.onmessage({data:JSON.stringify({draft_id,state:'retryable',can_submit:false})})
      sim.defer=false
      window.dispatchEvent(new Event('online'))
    },did)
    await page.locator('[data-queue=failed]').waitFor()
    assert.equal(posts.length,10)
    await click('重试发送')
    await waitPosts(11)
    assert.equal(posts[10].client_message_id,original)
    assert.equal(posts[10].voice_draft_id,did)
    assert.deepEqual(await page.evaluate(()=>sim.ws.record.controls.at(-1)),end)
    await hold()
    const staleId=await page.evaluate(()=>sim.ws.record.url.split('/').at(-2))
    drafts.set(staleId,'expired')
    await page.evaluate(()=>sim.ws.onclose())
    await click('重试发送')
    await page.locator('[data-queue=rerecord]').waitFor()
    assert.equal(posts.length,11)
    await page.locator('[data-queue=rerecord] button').click()
    if (entry==='shell') {
      const pending=await hold()
      await page.evaluate(async()=>{
        const original=AppShell.router.prepare
        AppShell.router.prepare=(route,signal)=>route.name==='settings'
          ? Promise.resolve({definition:{},template:'<p>离开聊天页</p>',dispose(){},module:{mount(){return{unmount(){}}}}})
          : original(route,signal)
        await AppShell.router.navigate('/pages/settings.html')
        sim.ws.reply()
      })
      await waitPosts(12)
      assert.equal(posts[11].client_message_id,pending)
      assert.equal(await page.evaluate(()=>sim.live),0)
    }
    console.log(entry,'explicit retry same identity/PCM, expired voice and applicable navigation checks passed')
  } catch(err) {
    console.error(entry,await page.locator('#chat-messages').innerText(),{posts:posts.map(p=>p.content||'voice'),abandon})
    throw err
  } finally {await context.close()}
}
;(async()=>{
  const f=await fixture()
  try {
    for(const entry of ['shell','standalone']) await run(entry,f)
    assert.deepEqual(f.server.errors,[])
  } finally {await f.server.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
