// 同一批受控接口响应在 AppShell 与独立回退页实际执行。
const assert = require('node:assert/strict')
const path = require('node:path')
const {setup} = require('./appshell_browser_helpers.cjs')
const token = 'e30.' + Buffer.from(JSON.stringify({user_id:1})).toString('base64url') + '.fixture'
const timing = {text_business_deadline_ms:180000,text_status_poll_interval_ms:2000,
  text_status_poll_max_interval_ms:10000,text_status_poll_backoff_factor:2,text_status_probe_timeout_ms:3000,
  text_status_reconcile_margin_ms:60000,text_admission_reconcile_window_ms:240000,
  text_status_max_inflight_per_target:1,text_status_max_inflight_per_page:2,
  text_local_submission_retention_seconds:604800,text_client_transport_margin_ms:20000}
const message = id => ({id,sort_seq:String(id),source:'user'})

async function main() {
  let pending, posts, checks, stale, retries
  const server = await setup({minimalRoutes:false, async api(req,res,url){
  if(require('./chat_prepare_response.cjs')(req,res,url))return;
    let raw = ''
    for await (const chunk of req) raw+=chunk
    let data={}
    switch (url.pathname) {
      case '/api/chat/client-timing': data=timing; break
      case '/api/chat/timeline':
        data={items:[1,2,3,4,5,6].map(id=>({...message(id),content:'历史 '+id,
          created_at:new Date().toISOString(),delivery_status:id===1?'failed_error':'pending_llm'})),
          has_more:false,next_cursor:null}; break
      case '/api/chat/resend-eligibility':
        checks++
        data={can_resend:stale,message_ids:stale?[1]:[],pending_message_ids:pending,
          group_id:stale?'old-group':null,group_version:stale?'18':null,
          capacity_revision:pending.length===5?'10':'11',state_origin:'lifecycle'}; break
      case '/api/chat/resend':
        retries.push(JSON.parse(raw))
        stale=false
        res.writeHead(200,{'Content-Type':'application/json'});res.end(JSON.stringify({code:10107}));return
      case '/api/chat/send': {
        const body=JSON.parse(raw)
        posts.push(body)
        const info={operation:'send',request_id:body.client_message_id,state_revision:'13',
          generation_id:'g',effective_generation_id:'g',effective_deadline_at:new Date(Date.now()+180000).toISOString(),
          source_messages:[message(7)],carried_messages:[3,4,5,6,7].map(message),pending_message_ids:[],capacity_revision:'13'}
        res.writeHead(200,{'Content-Type':'text/event-stream'})
        for (const event of [{...info,type:'meta',message_count:1},
          {...info,type:'done',round_id:'round',messages:[{id:8,sort_seq:'8',type:'text',content:'收到'}],emotion:{label:'平静'}}]) {
          res.write('data: '+JSON.stringify(event)+'\n\n')
        }
        res.end(); return
      }
      case '/api/bgm/catalog': data={catalog_version:1,tracks:[]};break
      case '/api/agent/messages': data={messages:[]};break
      case '/api/chat/unread': data={count:0};break
    }
    res.writeHead(200,{'Content-Type':'application/json'});res.end(JSON.stringify({code:0,data}))
  }})
  try {
    for (const entry of ['shell','standalone']) {
      posts=[]; checks=0; retries=[]; stale=false; pending=[2,3,4,5,6]
      const context=await server.browser.newContext({viewport:{width:390,height:844}})
      await context.addInitScript(t=>localStorage.setItem('token',t),token)
      const page=await context.newPage()
      page.setDefaultTimeout(12000)
      await page.emulateMedia({reducedMotion:'reduce'})
      page.on('pageerror',err=>server.errors.push(err.message))
      const dialogs=[]
      page.on('dialog',async d=>{dialogs.push(d.message());await d.accept()})
      await page.route('**/*',route=>{
        if (!route.request().url().startsWith(server.origin+'/')) return route.abort()
        return route.continue()
      })
      const first=page.waitForResponse(r=>r.url().endsWith('/api/chat/resend-eligibility')).catch(()=>null)
      if (entry==='standalone') {
        await page.route('**/capacity.html',route=>route.fulfill({path:path.resolve('frontend/pages/chat.html')}))
        await page.route('**/static/**',route=>route.fulfill({
          path:path.resolve('frontend','.'+decodeURIComponent(new URL(route.request().url()).pathname))
        }).catch(()=>route.abort()))
        await page.goto(server.origin+'/capacity.html')
      } else {
        await page.goto(server.origin+'/pages/chat.html')
        await page.waitForFunction(()=>window.AppShell?.router.current?.phase==='mounted').catch(async e=>{
          console.error(server.errors.slice(0,3), await page.locator('body').innerText().then(s=>s.slice(0,250)))
          throw e
        })
        await page.locator('#app-entry-direct').click()
        await page.locator('#app-entry').waitFor({state:'detached'})
      }
      await first
      await page.locator('[data-message-id="6"]').waitFor()
      await page.locator('#msg-input').fill('新问题')
      await page.locator('#send-btn').click()
      await page.waitForFunction(()=>document.querySelector('#msg-input').value==='新问题')
      for(let i=0;i<50 && !dialogs.length;i++) await page.waitForTimeout(20)
      assert.match(dialogs[0]||'',/5 条/,entry)
      assert.equal(posts.length,0)
      pending=[3,4,5,6]
      await page.locator('#send-btn').click()
      await page.locator('[data-message-id="8"]').waitFor()
      assert.equal(posts.length,1)
      assert.ok(checks>=3)
      for(const id of [3,4,5,6,7]) assert.equal(await page.locator('[data-message-id="'+id+'"]').getAttribute('data-delivery'),'delivered')
      assert.equal(await page.locator('[data-message-id="1"]').getAttribute('data-delivery'),'failed_error')
      assert.notEqual(await page.locator('[data-message-id="2"]').getAttribute('data-delivery'),'delivered')
      stale=true;pending=[]
      await page.waitForTimeout(350)
      await page.evaluate(()=>window.dispatchEvent(new Event('online')))
      const button=page.locator('[data-message-id="1"] .msg-bang')
      await button.click()
      await button.waitFor({state:'detached'})
      assert.equal(retries.length,1)
      assert.equal(retries[0].group_id,'old-group')
      assert.equal(retries[0].group_version,'18')
      assert.equal(posts.length,1)
      await context.close()
      console.log(entry,'capacity and carried messages passed')
    }
    assert.deepEqual(server.errors,[])
  } finally { await server.close() }
}
main().catch(e=>{console.error(e);process.exitCode=1})
