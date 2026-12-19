const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');const{setup}=require('./appshell_browser_helpers.cjs');
const token=(id,suffix='fixture')=>'e30.'+Buffer.from(JSON.stringify({user_id:id})).toString('base64url')+'.'+suffix;
const timing={text_business_deadline_ms:180000,text_status_poll_interval_ms:2000,text_status_poll_max_interval_ms:10000,text_status_poll_backoff_factor:2,text_status_probe_timeout_ms:3000,text_status_reconcile_margin_ms:60000,text_admission_reconcile_window_ms:240000,text_status_max_inflight_per_target:1,text_status_max_inflight_per_page:2,text_local_submission_retention_seconds:604800,text_client_transport_margin_ms:20000};
(async()=>{
 const records=new Map(),requests=[],posts=[],cases=[];let mode='headers',held401=null,holdStatus=false;
 const status=(record)=>({operation:'send',request_id:record.id,admission_state:'accepted',processing_state:record.state,state_revision:record.state==='success'?'9007199254740994':'9007199254740993',effective_generation_id:'g-'+record.id,effective_deadline_at:new Date(record.at+180000).toISOString(),reconcile_until:new Date(record.at+240000).toISOString(),source_messages:[{source:'user',id:101,sort_seq:'101'}],can_resend:false,result:record.state==='success'?{round_id:'round-'+record.id,messages:[{id:201,sort_seq:'201',content:'第一条已保存回复'},{id:202,sort_seq:'202',content:'第二条已保存回复'}],emotion:{label:'平静'}}:null});
 const s=await setup({minimalRoutes:false,async api(req,res,url){
  if(require('./chat_prepare_response.cjs')(req,res,url))return;
  let raw='';for await(const bytes of req)raw+=bytes;const auth=req.headers.authorization||'',user=auth.includes(token(2))?'2':auth?'1':null;
  const request={path:url.pathname,method:req.method,user};requests.push(request);
  const json=(data,code=0,http=200)=>{res.writeHead(http,{'Content-Type':'application/json'});res.end(JSON.stringify({code,data}))};
  if(url.pathname==='/api/auth/login')return json({token:token(1)});
  if(url.pathname==='/api/chat/send'){
   const body=JSON.parse(raw),record={id:body.client_message_id,content:body.content,state:'pending',at:Date.now(),closed:false};records.set(record.id,record);posts.push(record);res.on('close',()=>record.closed=true);
   if(mode==='headers')return;
   res.writeHead(200,{'Content-Type':'text/event-stream'});res.write('data: '+JSON.stringify({...status(record),type:'meta',generation_id:'g-'+record.id,message_count:2})+'\n\n');
   if(mode==='stream'){
    res.write('data: '+JSON.stringify({type:'delta',generation_id:'g-'+record.id,state_revision:'9007199254740993',message_index:0,content:'未完成片段'})+'\n\n');
    res.write('data: '+JSON.stringify({type:'delta',generation_id:'g-'+record.id,state_revision:'9007199254740992',message_index:0,content:'不应出现的旧revision'})+'\n\n');
   }
   if(mode==='committed')record.state='success';return;
  }
  if(url.pathname.startsWith('/api/chat/submissions/')){
   const id=Buffer.from(url.pathname.split('/').at(-1).slice(4),'base64url').toString();request.id=id;
   if(holdStatus){held401=()=>json(null,401,401);return}
   const record=records.get(id);return json(record?status(record):{operation:'send',request_id:id,admission_state:'not_found',processing_state:null,source_messages:[]});
  }
  let data={};
  if(url.pathname==='/api/chat/client-timing')data=timing;
  if(url.pathname==='/api/chat/timeline')data={items:user==='1'&&posts.length?[{source:'user',id:101,sort_seq:'101',content:posts.at(-1).content,delivery_status:'pending_llm',created_at:new Date(posts.at(-1).at).toISOString()}]:[],has_more:false,next_cursor:null};
  if(url.pathname==='/api/chat/resend-eligibility')data={can_resend:false,message_ids:[]};
  if(url.pathname==='/api/agent/messages')data={messages:[]};
  if(url.pathname==='/api/feed/badge')data={unread_reply_count:0,new_post_count:0};
  if(url.pathname==='/api/bgm/catalog')data={catalog_version:1,tracks:[]};json(data);
 }});
 try{
  await s.page.addInitScript(()=>{window.pageIntervals=new Map();const interval=window.setInterval.bind(window),clear=window.clearInterval.bind(window);window.setInterval=(...args)=>{const id=interval(...args);pageIntervals.set(id,args[1]);return id};window.clearInterval=id=>{pageIntervals.delete(id);clear(id)}});
  await s.page.goto(s.origin+'/pages/chat.html');await s.page.waitForFunction(()=>window.AppShell?.router.current?.phase==='mounted');
  await s.page.locator('#app-entry-direct').click();await s.page.locator('#app-entry').waitFor({state:'detached'});
  const visitorEndpoints = ['/api/h5/visitors/open-context','/api/h5/visitors/events'];
  const publicCopy = requests.filter(r=>r.path==='/api/app/entry-copy');
  assert.deepEqual(publicCopy,[{path:'/api/app/entry-copy',method:'GET',user:null}],'entry copy is public and credential-free');
  const privateCandidates = requests.filter(r=>!publicCopy.includes(r) && !(r.user===null && r.method==='POST' && visitorEndpoints.includes(r.path)));
  assert.deepEqual([...new Set(privateCandidates.map(r=>r.path))],['/api/bgm/catalog'],'visitor must not read private APIs');
  const visitorHeartbeat = await s.page.evaluate(()=>[...pageIntervals].filter(([,delay])=>delay===15000));
  assert.equal(visitorHeartbeat.length,1);
  await s.page.locator('#msg-input').fill('登录前草稿');await s.page.locator('#send-btn').click();await s.page.locator('#auth-modal-login-username').fill('tester');await s.page.locator('#auth-modal-login-password').fill('Password123');
  await s.page.locator('form[data-auth-modal-panel="login"]').evaluate(form=>form.requestSubmit());
  await s.page.waitForFunction(()=>AppShell.router.current.context.principalId==='1'&&AppShell.router.current.phase==='mounted');await s.page.waitForTimeout(100);
  assert.equal(await s.page.locator('#msg-input').inputValue(),'登录前草稿');assert.equal(posts.length,0,'successful login cannot send the retained draft');
  await s.page.evaluate(()=>{const original=AppShell.router.prepare;AppShell.router.prepare=(route,signal)=>route.name==='settings'?Promise.resolve({definition:{},template:'<a href="/pages/chat.html">返回聊天</a>',dispose(){},module:{mount(){return{unmount(){}}}}}):original(route,signal)});
  for(const scenario of ['headers','stream','committed']){
   mode=scenario;records.clear();posts.length=0;
   await s.page.evaluate(async()=>{localStorage.removeItem('chat_submissions:1');await AppShell.router.navigate('/pages/chat.html',{replace:true,force:true})});await s.page.waitForTimeout(100);
   const content='原输入-'+scenario;await s.page.locator('#msg-input').fill(content);if(scenario==='headers')await s.page.locator('#msg-input').press('Enter');else await s.page.locator('#send-btn').click();
   await s.page.waitForFunction(()=>JSON.parse(localStorage.getItem('chat_submissions:1')||'[]').length===1);while(!posts.length)await s.page.waitForTimeout(10);
   if(scenario==='stream'){await s.page.getByText('未完成片段',{exact:true}).waitFor();assert.equal(await s.page.getByText('不应出现的旧revision',{exact:false}).count(),0)}
   const original=await s.page.evaluate(()=>JSON.parse(localStorage.getItem('chat_submissions:1'))[0]);
   const old=await s.page.evaluate(async()=>{window.previousChat=AppShell.router.current.context;await AppShell.router.navigate('/pages/settings.html');return previousChat.scope.inspect()});
   assert.equal(old.resources,0);assert.equal(old.active,false);assert.deepEqual(await s.page.evaluate(()=>[...pageIntervals]),visitorHeartbeat);
   await s.page.waitForTimeout(50);assert.equal(posts[0].closed,true,'leave cancels response header/body waiting');posts[0].state='success';
   await s.page.getByText('返回聊天',{exact:true}).click();await s.page.waitForSelector('[data-message-id="202"]');
   const messages=await s.page.locator('.msg-row[data-message-id]').evaluateAll(rows=>rows.map(row=>({source:row.dataset.messageSource,id:row.dataset.messageId,text:(row.querySelector('.msg-content') || row.querySelector('.msg-bubble'))?.textContent})));
   assert.deepEqual(messages,[{source:'user',id:'101',text:content},{source:'assistant',id:'201',text:'第一条已保存回复'},{source:'assistant',id:'202',text:'第二条已保存回复'}]);
   assert.equal(posts.length,1);assert.ok(requests.some(r=>r.path.includes('/submissions/')&&r.id===original.request_id));
   assert.equal(await s.page.evaluate(()=>pageIntervals.size),visitorHeartbeat.length+1);cases.push({scenario,requestId:original.request_id,originalUntil:original.until,messages,oldScope:old});
  }
  await s.page.locator('#msg-input').fill('同账号新凭据草稿');await s.page.evaluate(value=>AppShell.services.auth.accept(value),token(1,'renewed'));await s.page.waitForFunction(()=>AppShell.router.current.phase==='mounted');
  assert.equal(await s.page.locator('#msg-input').inputValue(),'同账号新凭据草稿');
  const index={operation:'send',request_id:'expired-original',submitted_at:Date.now()-250000,until:Date.now()-1000,exhausted:true,source_messages:[]};
  records.clear();posts.length=0;await s.page.evaluate(async index=>{localStorage.setItem('chat_submissions:1',JSON.stringify([index]));await AppShell.router.navigate('/pages/chat.html',{replace:true,force:true})},index);
  await s.page.waitForTimeout(100);const readCount=()=>requests.filter(r=>r.id===index.request_id).length,initial=readCount();assert.equal(initial,1);await s.page.waitForTimeout(2200);assert.equal(readCount(),initial);
  await s.page.evaluate(()=>window.dispatchEvent(new Event('online')));await s.page.waitForTimeout(100);assert.equal(readCount(),initial+1);assert.equal(posts.length,0);
  const restored=await s.page.evaluate(()=>JSON.parse(localStorage.getItem('chat_submissions:1'))[0]);assert.equal(restored.until,index.until);assert.equal(restored.exhausted,true);
  holdStatus=true;await s.page.evaluate(()=>window.dispatchEvent(new Event('online')));while(!held401)await s.page.waitForTimeout(10);
  await s.page.evaluate(async value=>{await AppShell.router.navigate('/pages/settings.html');AppShell.services.auth.accept(value)},token(2));held401();holdStatus=false;
  await s.page.waitForTimeout(100);assert.equal(await s.page.evaluate(()=>sessionStorage.getItem('chat_draft')),null,'cross-account cleanup also runs while Chat is unmounted');
  await s.page.evaluate(()=>AppShell.router.navigate('/pages/chat.html'));await s.page.waitForFunction(()=>AppShell.router.current.context.principalId==='2'&&AppShell.router.current.phase==='mounted');
  assert.equal(await s.page.locator('#msg-input').inputValue(),'');assert.equal(await s.page.locator('.msg-row').count(),0);assert.ok(!requests.some(r=>r.user==='2'&&r.path.includes('/submissions/')));assert.deepEqual(s.errors,[]);
  if(process.env.APPSHELL_EVIDENCE_DIR){fs.mkdirSync(process.env.APPSHELL_EVIDENCE_DIR,{recursive:true});fs.writeFileSync(path.join(process.env.APPSHELL_EVIDENCE_DIR,'chat-browser.json'),JSON.stringify({layer:'Actual migrated Chat, native fetch/SSE/Abort/DOM in Chrome; HTTP/provider/status and destination Settings controlled, no actual business-service or phone claim',build:s.config.buildId,cases,exhausted:{original:index,restored,reads:readCount()},requests},null,2)+'\n');await s.page.screenshot({path:path.join(process.env.APPSHELL_EVIDENCE_DIR,'chat.png')});}
  console.log('PASS visitor/login draft without send, three leave/reentry transport boundaries, exact durable IDs/content/order, one POST, cleanup, fixed exhaustion, credential renewal and cross-account late401 isolation');
 }catch(error){console.error('CHAT',await s.page.evaluate(()=>({url:location.href,body:document.body.innerText,phase:window.AppShell?.router?.current?.phase,error:window.AppShell?.router?.current?.error?.stack,intervals:window.pageIntervals?.size})),s.errors,requests.slice(-12));throw error}finally{await s.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
