const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {setup}=require('./appshell_browser_helpers.cjs');
const token='e30.'+Buffer.from(JSON.stringify({user_id:1})).toString('base64url')+'.fixture';
const timing={text_business_deadline_ms:180000,text_status_poll_interval_ms:2000,text_status_poll_max_interval_ms:10000,text_status_poll_backoff_factor:2,text_status_probe_timeout_ms:3000,text_status_reconcile_margin_ms:60000,text_admission_reconcile_window_ms:240000,text_status_max_inflight_per_target:1,text_status_max_inflight_per_page:2,text_local_submission_retention_seconds:604800,text_client_transport_margin_ms:20000};
(async()=>{
 let mode='history',posts=0;const requests=[];
 const message=id=>({source:'user',id,sort_seq:String(id),content:'历史正文 '+id,delivery_status:'delivered',created_at:new Date(1600000000000+id*1000).toISOString()});
 const call=ready=>({source:'call',call_id:'call-original',sort_seq:'31',duration_seconds:65,call_status:'ended',summary_status:ready?'ready':'pending',call_summary:ready?'原通话摘要':null,created_at:'2026-10-22T10:00:00Z'});
 const s=await setup({minimalRoutes:false,async api(req,res,url){
  if(require('./chat_prepare_response.cjs')(req,res,url))return;
  for await(const _ of req){}requests.push(url.pathname+url.search);let data={};
  if(url.pathname==='/api/chat/client-timing')data=timing;
  if(url.pathname==='/api/chat/timeline')data=url.searchParams.has('pending_reload')?{items:[call(true)],has_more:false}:url.searchParams.has('cursor')?{items:[...Array.from({length:11},(_,i)=>message(i+1)),message(11)],has_more:false,next_cursor:null}:{items:[...Array.from({length:20},(_,i)=>message(i+11)),call(false)],has_more:true,next_cursor:'older'};
  if(url.pathname==='/api/chat/resend-eligibility')data={can_resend:false,message_ids:[]};
  if(url.pathname==='/api/agent/messages')data={messages:[]};
  if(url.pathname==='/api/bgm/catalog')data={catalog_version:1,tracks:[]};
  if(url.pathname==='/api/chat/send'){posts++;if(mode==='401'){res.writeHead(401,{'Content-Type':'application/json'}).end(JSON.stringify({code:401}));return}res.writeHead(503).end();return}
  res.writeHead(200,{'Content-Type':'application/json'}).end(JSON.stringify({code:0,data}));
 }});
 try{
  await s.page.addInitScript(token=>localStorage.setItem('token',token),token);
  await s.page.goto(s.origin+'/pages/chat.html');
  await s.page.locator('#app-entry-direct').click();await s.page.locator('#app-entry').waitFor({state:'detached'});
  await s.page.waitForSelector('[data-message-id="30"]');
  await s.page.waitForFunction(()=>document.querySelector('#chat-messages').scrollTop>0);
  await s.page.locator('#chat-messages').evaluate(el=>{el.scrollTop=0});await s.page.waitForSelector('[data-message-id="1"]');
  const messages=await s.page.locator('.msg-row[data-message-source="user"]').evaluateAll(rows=>rows.map(row=>({id:row.dataset.messageId,text:row.querySelector('.msg-bubble').textContent})));
  assert.deepEqual(messages,Array.from({length:30},(_,i)=>({id:String(i+1),text:'历史正文 '+(i+1)})));
  await s.page.getByText('原通话摘要',{exact:true}).waitFor();await s.page.locator('.voice-call-card').click();assert.equal(await s.page.locator('.voice-call-card').getAttribute('aria-expanded'),'true');
  assert.equal(await s.page.locator('.voice-call-title').textContent(),'语音通话 · 01:05');
  assert.equal(requests.filter(p=>p.includes('pending_reload=true')).length,1);
  const count=requests.filter(p=>p.startsWith('/api/chat/timeline?')).length;
  await s.page.locator('#chat-messages').evaluate(el=>{el.scrollTop=100;el.scrollTop=0});await s.page.waitForTimeout(100);assert.equal(requests.filter(p=>p.startsWith('/api/chat/timeline?')).length,count,'noMore suppresses further pagination');
  await s.page.evaluate(()=>{
   const original=AppShell.router.prepare;AppShell.router.prepare=(route,signal)=>route.name==='settings'?Promise.resolve({definition:{},template:'<div>受控目的页</div>',dispose(){},module:{mount(){return{unmount(){}}}}}):original(route,signal);
   const container=document.querySelector('#chat-messages'),anchor=document.querySelector('[data-message-id="5"]');container.scrollTop+=anchor.getBoundingClientRect().top-container.getBoundingClientRect().top;
  });
  const before=await s.page.locator('[data-message-id="5"]').evaluate(el=>el.getBoundingClientRect().top);
  await s.page.evaluate(async()=>{window.oldInputArea=document.querySelector('.input-area');window.oldBottom=oldInputArea.style.bottom;window.oldChatContext=AppShell.router.current.context;await AppShell.router.navigate('/pages/settings.html')});
  await s.page.setViewportSize({width:844,height:390});await s.page.waitForTimeout(100);
  assert.equal(await s.page.evaluate(()=>oldInputArea.style.bottom),await s.page.evaluate(()=>oldBottom),'old viewport listener cannot mutate detached page');
  assert.equal(await s.page.evaluate(()=>oldChatContext.scope.inspect().resources),0);
  await s.page.setViewportSize({width:390,height:844});await s.page.goBack();await s.page.waitForSelector('[data-message-id="5"]');await s.page.waitForTimeout(150);
  const after=await s.page.locator('[data-message-id="5"]').evaluate(el=>el.getBoundingClientRect().top);assert.ok(Math.abs(after-before)<3,JSON.stringify({before,after}));
  if(process.env.APPSHELL_EVIDENCE_DIR)await s.page.screenshot({path:path.join(process.env.APPSHELL_EVIDENCE_DIR,'chat-populated.png')});
  await s.page.locator('#msg-input').fill('当前401仍保留的草稿');mode='401';await s.page.locator('#send-btn').click();
  await s.page.waitForFunction(()=>AppShell.router.current.phase==='mounted'&&AppShell.router.current.context.principalId===null);
  await s.page.locator('#auth-modal-login-username').waitFor();assert.equal(await s.page.locator('#msg-input').inputValue(),'当前401仍保留的草稿');assert.equal(posts,1);
  assert.equal(await s.page.locator('.msg-row').count(),0);assert.deepEqual(s.errors,[]);
  if(process.env.APPSHELL_EVIDENCE_DIR){fs.mkdirSync(process.env.APPSHELL_EVIDENCE_DIR,{recursive:true});fs.writeFileSync(path.join(process.env.APPSHELL_EVIDENCE_DIR,'chat-history.json'),JSON.stringify({layer:'Actual migrated Chat in Chrome; controlled HTTP timeline/401 and viewport, not a real mobile keyboard',build:s.config.buildId,messages,anchor:{before,after},posts,requests},null,2)+'\n')}
  console.log('PASS stable-ID pagination/dedup/content/order, bounded call refresh/expand, noMore, historical anchor return, detached viewport isolation, interactive 401 rollback');
 }catch(error){console.error(await s.page.evaluate(()=>({body:document.body.innerText,phase:window.AppShell?.router.current?.phase})),s.errors,requests);throw error}finally{await s.close()}
})().catch(error=>{console.error(error);process.exitCode=1});
