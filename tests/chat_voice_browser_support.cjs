// 同一批受控接口响应在 AppShell 与独立回退页实际执行。
const path = require('node:path')
const {setup} = require('./appshell_browser_helpers.cjs')
const token = 'e30.' + Buffer.from(JSON.stringify({user_id:1})).toString('base64url') + '.fixture'
const timing = {text_business_deadline_ms:180000,text_status_poll_interval_ms:2000,
  text_status_poll_max_interval_ms:10000,text_status_poll_backoff_factor:2,text_status_probe_timeout_ms:3000,
  text_status_reconcile_margin_ms:60000,text_admission_reconcile_window_ms:240000,
  text_status_max_inflight_per_target:1,text_status_max_inflight_per_page:2,
  text_local_submission_retention_seconds:604800,text_client_transport_margin_ms:20000}

async function fixture({intercept} = {}) {
  const state = {cap: {version:1,config_version:1,terminal:'desktop_chrome',can_record:true,can_reply:true,
    min_seconds:1,max_seconds:60,protocol:'chat.voice.v1',format:'pcm_s16le',rate:16000,channels:1}, queries:0, posts:[], drafts:[], deletes:[]}
  const server = await setup({minimalRoutes:false, async fault(req,res,url) {
    // AudioWorklet 自己加载模块，不经过页面的路由拦截器。独立页按源站的 /static 路径提供文件。
    if (url.pathname !== '/static/js/chat-voice-worklet.js') return false
    res.writeHead(200,{'Content-Type':'text/javascript'})
    res.end(require('node:fs').readFileSync(path.resolve('frontend/static/js/chat-voice-worklet.js')))
    return true
  }, async api(req,res,url) {
    if(intercept && await intercept(req,res,url))return
  if(require('./chat_prepare_response.cjs')(req,res,url))return;
    let raw = ''
    for await(const chunk of req) raw += chunk
    let data = {}
    switch (url.pathname) {
      case '/api/chat/client-timing': data=timing;break
      case '/api/chat/timeline': data={items:[],has_more:false,next_cursor:null};break
      case '/api/chat/resend-eligibility':
        data={can_resend:false,message_ids:[],pending_message_ids:[],capacity_revision:'1',state_origin:'lifecycle'}
        break
      case '/api/chat/voice/capabilities':
        state.queries++
        data=state.cap
        break
      case '/api/chat/voice/drafts': {
        const body=JSON.parse(raw)
        state.drafts.push(body)
        data={draft_id:'test-'+state.drafts.length,ticket:'1.fixture',max_seconds:60,state:'receiving'}
        break
      }
      case '/api/chat/send': {
        const body=JSON.parse(raw)
        state.posts.push(body)
        const id=state.posts.length * 2
        const info={operation:'send',request_id:body.client_message_id,state_revision:String(id+1),
          generation_id:'g'+id,effective_generation_id:'g'+id,effective_deadline_at:new Date(Date.now()+180000).toISOString(),
          source_messages:[{id:id-1,source:'user',sort_seq:String(id-1)}],pending_message_ids:[],capacity_revision:String(id+1)}
        res.writeHead(200,{'Content-Type':'text/event-stream'})
        for (const event of [{...info,type:'meta',message_count:1},
          {...info,type:'done',round_id:'r'+id,messages:[{id,sort_seq:String(id),type:'text',content:'收到'}],
            emotion:{label:'平静'}}]) res.write('data: '+JSON.stringify(event)+'\n\n')
        res.end()
        return
      }
      case '/api/bgm/catalog': data={catalog_version:1,tracks:[]};break
      case '/api/agent/messages':data={messages:[]};break
      case '/api/chat/unread':data={count:0};break
      default:
        if(req.method==='DELETE' && url.pathname.startsWith('/api/chat/voice/drafts/')) {
          state.deletes.push(url.pathname.split('/').pop())
          data={state:'cancelled'}
        }
    }
    res.writeHead(200,{'Content-Type':'application/json'})
    res.end(JSON.stringify({code:0,data}))
  }})
  async function open(entry,{guest=false,initialize=null,width=390,touch=false}={}) {
      const context=await server.browser.newContext({viewport:{width,height:844},hasTouch:touch})
      if(!guest) await context.addInitScript(t=>localStorage.setItem('token',t),token)
      if(initialize) await context.addInitScript(initialize)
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
      if (entry==='standalone') {
        await page.route('**/voice-entry.html',route=>route.fulfill({path:path.resolve('frontend/pages/chat.html')}))
        await page.route('**/static/**',route=>route.fulfill({
          path:path.resolve('frontend','.'+decodeURIComponent(new URL(route.request().url()).pathname))
        }).catch(()=>route.abort()))
        await page.goto(server.origin+'/voice-entry.html')
      } else {
        await page.goto(server.origin+'/pages/chat.html')
        await page.waitForFunction(()=>window.AppShell?.router.current?.phase==='mounted').catch(async e=>{
          console.error(server.errors.slice(0,3), await page.locator('body').innerText().then(s=>s.slice(0,250)))
          throw e
        })
        await page.locator('#app-entry-direct').click()
        await page.locator('#app-entry').waitFor({state:'detached'})
      }

      await page.locator('#msg-input').waitFor()
      return {context,page,dialogs}
  }
  return {state,open,server}
}
module.exports={fixture}
