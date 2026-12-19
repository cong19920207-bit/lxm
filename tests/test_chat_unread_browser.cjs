const assert = require('node:assert/strict');
const path = require('node:path');
const { setup } = require('./appshell_browser_helpers.cjs');
const { exerciseBoundaries } = require('./chat_unread_boundary_cases.cjs');
const { exerciseSessionCases } = require('./chat_unread_session_cases.cjs');
const { exerciseChatComposer } = require('./chat_composer_browser_cases.cjs');
const { exerciseInitialTimeline } = require('./chat_initial_timeline_cases.cjs');
const token = 'e30.' + Buffer.from(JSON.stringify({user_id:71})).toString('base64url') + '.fixture';
const timing = {text_business_deadline_ms:180000,text_status_poll_interval_ms:2000,text_status_poll_max_interval_ms:10000,
  text_status_poll_backoff_factor:2,text_status_probe_timeout_ms:3000,text_status_reconcile_margin_ms:60000,
  text_admission_reconcile_window_ms:240000,text_status_max_inflight_per_target:1,text_status_max_inflight_per_page:2,
  text_local_submission_retention_seconds:604800,text_client_transport_margin_ms:20000,text_server_wait_margin_ms:10000};
const message = (source,id,seq,content) => ({source,id,sort_seq:seq,content,created_at:new Date(1700000000000+seq*1000).toISOString(),
  is_read:source==='user'?null:false,delivery_status:source==='user'?'delivered':null});
const rows = Array.from({length:24},(_,i)=>message('user',100+i,i+1,'之前的聊天 '+i));
const receipts = [], lookups = [];
const timelineQueries = [], heldReads = new Map();
let heldSend, failedReads = false, requestID, stream;
const event = (res,data) => res.write('data: '+JSON.stringify(data)+'\n\n');
const ref = m => m ? {source:m.source,id:m.id,sort_seq:String(m.sort_seq)} : null;
const unread = () => rows.filter(m=>m.is_read===false);
const json = (res,data) => res.writeHead(200,{'Content-Type':'application/json'}).end(JSON.stringify({code:0,data}));
(async()=>{
 const s=await setup({minimalRoutes:false,async api(req,res,url){
  if(require('./chat_prepare_response.cjs')(req,res,url))return;
  const p=url.pathname;
  if(p==='/api/chat/send'){
    let body='';for await(const b of req)body+=b;
    requestID=JSON.parse(body).client_message_id;
    if(stream){
      rows.push(message('user',301,101,'流式测试'),message('assistant',302,102,'第一条完整回复'),message('assistant',303,103,'第二条回复'));
      stream.response=res;res.writeHead(200,{'Content-Type':'text/event-stream','Cache-Control':'no-store'});
      event(res,{type:'meta',message_count:2,operation:'send',request_id:requestID,state_revision:'3',
        effective_generation_id:'stream',effective_deadline_at:new Date(Date.now()+180000).toISOString(),
        source_messages:[{source:'user',id:301,sort_seq:'101'}]});
      event(res,{type:'delta',message_index:0,generation_id:'stream',state_revision:'3',content:'第一条'});
      return;
    }
    rows.push(message('user',124,25,'我先出去一下'));
    heldSend=res;return;
  }
  if(p==='/api/chat/client-timing')return json(res,timing);
  if(p==='/api/chat/resend-eligibility')return json(res,{can_resend:false,message_ids:[]});
  if(p.includes('/submissions/')) {
    if(stream)return json(res,{operation:'send',request_id:requestID,admission_state:'accepted',
      processing_state:'pending',state_revision:'3',effective_generation_id:'stream',
      source_messages:[{source:'user',id:301,sort_seq:'101'}]});
    const reply=rows.find(m=>m.source==='assistant');
    return json(res,{operation:'send',request_id:requestID,admission_state:'accepted',processing_state:reply?'success':'pending',
      state_revision:reply?'3':'1',source_messages:[{source:'user',id:124,sort_seq:'25'}],effective_generation_id:'fixture-gen',
      result:reply?{round_id:'round',messages:rows.filter(m=>m.source==='assistant'&&m.id<=2),emotion:{label:'平静'}}:null});
  }
  if(p==='/api/chat/timeline'){
    timelineQueries.push(url.search);
    const after=url.searchParams.get('after'),before=url.searchParams.get('cursor'),limit=Number(url.searchParams.get('limit'))||20;
    const eligible=rows.filter(m=>(!before||m.sort_seq<Number(before))&&(after===null||m.sort_seq>Number(after)));
    const items=after===null?eligible.slice(-limit):eligible.slice(0,limit);
    return json(res,{items,has_more:eligible.length>items.length,next_cursor:eligible.length>items.length?(after===null?items[0]:items.at(-1)).sort_seq:null});
  }
  if(p==='/api/chat/unread'){
    lookups.push(p);const m=unread();return json(res,{count:m.length,first_unread:ref(m[0]),latest_unread:ref(m.at(-1))});
  }
  if(p==='/api/chat/unread/status'){
    const keys = new Set([...url.searchParams].map(([name,id]) => name.replace('_id','')+':'+id));
    return json(res,{unread:unread().filter(m=>keys.has(m.source+':'+m.id)).map(m=>({source:m.source,id:m.id}))});
  }
  const mark=p.match(/^\/api\/chat\/messages\/(assistant|agent)\/(\d+)\/read$/);
  if(mark){
    const key=mark[1]+':'+mark[2];
    receipts.push(key);
    if(heldReads.has(key)){heldReads.get(key).push(res);return;}
    if(failedReads)return res.writeHead(503,{'Content-Type':'application/json'}).end(JSON.stringify({code:-1}));
    rows.find(m=>m.source===mark[1]&&m.id===Number(mark[2])).is_read=true;
    return json(res,{source:mark[1],id:Number(mark[2]),is_read:true});
  }
  if(p==='/api/bgm/catalog')return json(res,{catalog_version:1,tracks:[]});
  if(p==='/api/feed/list'||p==='/api/feed/pins')return json(res,{posts:[],total:0,next_cursor:null});
  if(p==='/api/feed/badge')return json(res,{unread_reply_count:0,new_post_count:0});
  if(p==='/api/relationship/status')return json(res,{level:1,current_points:0});
  if(p==='/api/relationship/detail')return json(res,{milestones:{}});
  if(p==='/api/diary/list')return json(res,{items:[],total:0});
  return json(res,{});
 }});
 const page=s.page;
 const nav=name=>page.evaluate(name=>AppShell.router.navigate('/pages/'+name+'.html'),name);
 try{
  await page.addInitScript(token=>localStorage.setItem('token',token),token);
  await page.goto(s.origin+'/pages/chat.html');
  await page.locator('#app-entry-direct').click({timeout:18000});await page.locator('#app-entry').waitFor({state:'detached'});
  await page.locator('#msg-input').fill('我先出去一下');
  await Promise.all([page.waitForRequest(r=>r.url().includes('/api/chat/send')),page.locator('#send-btn').click()]);
  for (let i=0;!heldSend && i<50;i++) await page.waitForTimeout(20);
  assert.ok(heldSend);await nav('index');
  // The backend finishes after leaving. Separate the three incoming rows with older visible history.
  rows.push(message('assistant',1,26,'回复一'),message('assistant',2,27,'回复二'));
  rows[rows.length-2].content='回复一。'.repeat(390);
  rows[rows.length-1].content='回复二。'.repeat(390);
  rows.push(message('agent',1,28,'小梦主动问候'));
  await page.evaluate(()=>window.dispatchEvent(new Event('online')));
  await page.waitForFunction(()=>document.getElementById('unread-badge')?.textContent==='3',null,{timeout:6000});
  assert.equal(receipts.length,0);
  await page.locator('[data-home-action="chat"]').click();
  const first=page.locator('.msg-row[data-message-source="assistant"][data-message-id="1"]');
  await first.waitFor();
  await page.waitForFunction(()=>!document.querySelector('.msg-row[data-message-source="assistant"][data-message-id="1"] .msg-unread-tag'),null,{timeout:5000});
  assert.deepEqual(receipts,['assistant:1']);
  await nav('index');await page.waitForFunction(()=>document.getElementById('unread-badge')?.textContent==='2');
  await nav('feed');await page.waitForFunction(()=>document.getElementById('msg-badge')?.textContent==='2');
  await nav('chat');
  await page.locator('.msg-row[data-message-source="agent"][data-message-id="1"]').waitFor();
  await page.waitForFunction(()=>document.querySelector('#tip-content')?.textContent==='有 2 条新消息');
  await page.locator('#chat-messages').evaluate(el=>{el.scrollTop=0});
  const before=receipts.length;
  await page.locator('#tip-close').click();await page.waitForTimeout(750);
  assert.equal(receipts.length,before,'closing the tip never marks the hidden target read');
  rows.push(message('agent',5,29,'保持打开时来的消息'));
  const position=await page.locator('#chat-messages').evaluate(el=>el.scrollTop);
  await page.evaluate(()=>window.dispatchEvent(new Event('online')));
  await page.locator('.msg-row[data-message-source="agent"][data-message-id="5"]').waitFor();
  const current=await page.locator('#chat-messages').evaluate(el=>el.scrollTop);
  assert.ok(Math.abs(position-current)<4,'new arrivals preserve historical scroll position');
  failedReads=true;
  await page.locator('.msg-row[data-message-source="agent"][data-message-id="5"]').evaluate(el=>el.scrollIntoView({block:'center'}));
  await page.waitForTimeout(850);
  assert.ok(receipts.includes('agent:5'));assert.ok(unread().some(m=>m.id===5));
  assert.equal(await page.locator('[data-message-id="5"] .msg-unread-tag').count(),1);
  failedReads=false;await nav('index');
  await page.waitForFunction(()=>!Object.keys(localStorage).some(k=>k.startsWith('lxm.chat.read.pending:')));
  await page.reload();await page.locator('#app-entry-direct').click({timeout:18000});
  await page.waitForFunction(n=>document.getElementById('unread-badge')?.textContent===String(n),unread().length);

  // The independent HTML entry must locate a message older than its first 20 rows.
  for(const m of unread())m.is_read=true;
  rows.push(message('agent',50,30,'最早的未读消息'));
  for(let i=0;i<35;i++)rows.push(message('user',200+i,31+i,'历史 '+i));
  rows.push(message('assistant',52,66,'另一条未读回复'));
  await page.evaluate(()=>window.dispatchEvent(new Event('online')));
  await page.waitForFunction(()=>document.querySelector('#unread-badge')?.textContent==='2');
  const standalone=await s.context.newPage();
  standalone.on('pageerror',e=>s.errors.push(e.message));
  await standalone.route('**/standalone-chat.html*',r=>r.fulfill({path:path.resolve('frontend/pages/chat.html')}));
  await standalone.route('**/static/**',r=>{
    const resource=decodeURIComponent(new URL(r.request().url()).pathname);
    return r.fulfill({path:path.resolve('frontend','.'+resource)}).catch(()=>r.abort());
  });
  await standalone.goto(s.origin+'/standalone-chat.html?focus=unread');
  await standalone.locator('[data-message-source="agent"][data-message-id="50"]').waitFor();
  await standalone.waitForFunction(()=>document.querySelector('[data-message-source="agent"][data-message-id="50"]')?.dataset.chatUnread==='0');
  assert.deepEqual(unread().map(m=>m.id),[52]);
  await page.bringToFront();
  await page.waitForFunction(()=>document.querySelector('#unread-badge')?.textContent==='1',null,{timeout:5000});
  await standalone.bringToFront();
  await standalone.waitForFunction(()=>document.querySelector('#tip-content')?.textContent==='有 1 条新消息');
  await standalone.evaluate(()=>{
    const overlay=document.createElement('div');overlay.id='test-chat-cover';
    overlay.style.cssText='position:fixed;inset:116px 0 0;z-index:9999;background:#fff';
    document.body.append(overlay);
  });
  await standalone.locator('#tip-content').click();
  await standalone.waitForTimeout(800);
  assert.deepEqual(unread().map(m=>m.id),[52],'a bubble behind an overlay stays unread');
  await standalone.locator('#test-chat-cover').evaluate(el=>el.remove());
  await standalone.waitForFunction(()=>document.querySelector('[data-message-id="52"]')?.dataset.chatUnread==='0');

  // The model has finished on the server but its second bubble has not reached the screen.
  stream={};const beforeStream=receipts.length;
  await standalone.locator('#msg-input').fill('流式测试');await standalone.locator('#send-btn').click();
  await standalone.getByText('第一条',{exact:true}).waitFor();
  await standalone.locator('#msg-input').fill('我边看边写下一句');
  await standalone.waitForTimeout(750);
  assert.equal(receipts.length,beforeStream,'partial streamed text never produces a receipt');
  rows.push(message('agent',305,104,'回复过程中到达的主动消息'));
  await standalone.evaluate(()=>window.dispatchEvent(new Event('online')));
  await standalone.waitForFunction(()=>document.querySelector('[data-message-id="305"]')?.dataset.chatUnread==='0',null,{timeout:5000});
  assert.deepEqual(receipts.slice(beforeStream),['agent:305'],'a concurrent proactive message can be read while a reply is still streaming');
  event(stream.response,{type:'delta',message_index:0,state_revision:'3',generation_id:'stream',content:'完整回复',
    completed_message:{id:302,sort_seq:'102'}});
  await standalone.waitForFunction(()=>document.querySelector('[data-message-id="302"]')?.dataset.chatUnread==='0');
  event(stream.response,{type:'delta',message_index:1,state_revision:'3',generation_id:'stream',content:'第二'});
  await standalone.getByText('第二',{exact:true}).waitFor();
  await standalone.close();
  assert.deepEqual(receipts.slice(beforeStream),['agent:305','assistant:302']);
  assert.deepEqual(unread().map(m=>m.id),[303]);
  await page.bringToFront();
  await page.evaluate(()=>window.dispatchEvent(new Event('online')));
  await page.waitForFunction(()=>document.querySelector('#unread-badge')?.textContent==='1');
  await page.waitForTimeout(300);
  rows.push(message('agent',304,105,'停留首页时收到的主动消息'));
  await page.waitForFunction(()=>document.querySelector('#unread-badge')?.textContent==='2',null,{timeout:37000});
  await exerciseBoundaries(s,{rows,message,receipts,heldReads,lookups,timelineQueries,token,unread});
  await exerciseSessionCases(s,{rows,message,token});
  await exerciseChatComposer(s,{rows,message,token});
  await exerciseInitialTimeline(s,{rows,message,token,receipts});
  assert.deepEqual(s.errors,[]);
  console.log('PASS AppShell and standalone chat: send/leave, mixed counts, individual reads, historical pagination, occlusion, cross-tab badges, offline recovery, reload, multi-bubble streaming and foreground polling');
 }catch(error){
  console.error('Unread state at failure', JSON.stringify({receipts, summaries:lookups.length, errors:s.errors, view:await page.evaluate(()=>{
    const list=document.querySelector('#chat-messages');
    const rect=el=>{const r=el?.getBoundingClientRect();return r && [r.top,r.bottom,r.height]};
    return {url:location.pathname+location.search,focused:document.hasFocus(),top:list?.scrollTop,chat:rect(list),
      tip:document.querySelector('#agent-tip')?.innerText,tipBox:rect(document.querySelector('#agent-tip')),
      rows:[...(list?.querySelectorAll('.msg-row[data-chat-unread="1"]')||[])].map(r=>[r.dataset.messageSource,r.dataset.messageId,rect(r.querySelector('.msg-content'))])};
  })}));throw error;
 }finally{
   if(heldSend&&!heldSend.destroyed)heldSend.end();
   if(stream?.response&&!stream.response.destroyed)stream.response.end();
   for(const requests of heldReads.values()) for(const res of requests) if(!res.destroyed)res.end();
   await s.close();
 }
})().catch(e=>{console.error(e);process.exitCode=1;});
