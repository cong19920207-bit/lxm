// Isolated AppShell entry. All identities, timeline items and API responses are synthetic.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { setup } = require('./appshell_browser_helpers.cjs');
const timing = {
  text_business_deadline_ms:180000, text_status_poll_interval_ms:2000,
  text_status_poll_max_interval_ms:10000, text_status_poll_backoff_factor:2,
  text_status_probe_timeout_ms:3000, text_status_reconcile_margin_ms:60000,
  text_admission_reconcile_window_ms:240000, text_status_max_inflight_per_target:1,
  text_status_max_inflight_per_page:2, text_local_submission_retention_seconds:604800,
  text_client_transport_margin_ms:20000
};
const token = id => 'e30.'+Buffer.from(JSON.stringify({user_id:id})).toString('base64url')+'.fixture';
const msg = (id, source, content, extra={}) => ({
  id, source, content, sort_seq:String(id), created_at:new Date(Date.now()-60000+id*1000).toISOString(),
  ...(source==='user' ? {delivery_status:'delivered'} : {is_read:true}), ...extra
});
function history() {
  return Array.from({length:20},(_,i)=>msg(i+1,i%3?'assistant':'user',
    ['今天终于准时下班了。','哇，今天太阳打西边出来了？','那你现在到哪儿啦？',
     '经过上次跟你说的那家小店，发现它又开门了。','卖桂花米酒的那家？','今天呢？'][i%6]));
}
const json = (res,data,code=0,status=200) => res.writeHead(status,{'Content-Type':'application/json'}).end(JSON.stringify({code,data}));
const frames = (res,...items) => items.forEach(item=>res.write('data: '+JSON.stringify(item)+'\n\n'));
const wait = ms => new Promise(resolve=>setTimeout(resolve,ms));
async function until(fn) {
  for (let i=0;i<200;i++) { if (await fn()) return; await wait(25); }
  assert.fail('Timed out: '+fn);
}
// With no argument the runner follows the approved milestone order.
const order = 's01 s02 s03 s04 s12 s06 s05 s07 s08 s09 s10 s11 s15 s16 s13 s14 s17 s18 s19 s20 s21 s22 s23 s24 s25 s26'.split(' ');
const output = process.env.CHAT_V2_EVIDENCE;
const cases = {};
async function main(step) {
  if(!order.includes(step) || !cases[step]) throw new Error('Unknown scenario: '+step);
  if(output) fs.mkdirSync(output,{recursive:true});
  const state = {rows:[], posts:[], requests:[], badge:{}, routes:{}, checks:[]};
  const app = await setup({minimalRoutes:false, hasTouch:true, async api(req,res,url) {
    let raw=''; for await(const b of req) raw+=b;
    const p=url.pathname;
    if(require('./chat_prepare_response.cjs')(req,res,url))return;
    state.requests.push(p+url.search);
    const body=raw ? JSON.parse(raw) : {};
    if (p==='/api/chat/send') state.posts.push(body);
    if (state.routes[p]) return state.routes[p](res,body,url,req);
    if (state.fallback?.(p,res,body,url,req)) return;
    const after=url.searchParams.get('after');
    const data={
      '/api/auth/login':{token:token(1)},
      '/api/chat/client-timing':timing,
      '/api/chat/timeline':{items:state.rows.filter(row=>!after||+row.sort_seq>+after),has_more:false,next_cursor:null},
      '/api/chat/unread':{count:0},
      '/api/chat/resend-eligibility':{can_resend:false,message_ids:[]},
      '/api/agent/messages':{messages:[]},
      '/api/feed/badge':state.badge,
      '/api/bgm/catalog':{catalog_version:1,tracks:[]},
    };
    json(res,data[p]||{});
  }});
  const {page,origin,errors}=app;
  page.setDefaultTimeout(9000);
  const $ = selector => page.locator(selector);
  const mounted = name=>page.waitForFunction(name=>window.AppShell?.router.current?.route.name===name &&
    AppShell.router.current.phase==='mounted',name);
  async function open(id=1, name='chat') {
    if(id) await page.addInitScript(value=>{if(!sessionStorage.getItem('testVisitor'))localStorage.setItem('token',value)},token(id));
    await page.emulateMedia({reducedMotion:'reduce'});
    await page.goto(origin+'/pages/'+name+'.html');
    await mounted(name);
    await $('#app-entry-direct').click();
    await $('#app-entry').waitFor({state:'detached'});
  }
  async function shot(label) {
    if(output) await page.screenshot({path:path.join(output,step+'-'+label+'.png')});
  }
  try {
    await cases[step]({app,page,state,$,open,shot,mounted,input:$('#msg-input'),send:$('#send-btn'),list:$('#chat-messages')});
    assert.deepEqual(errors,[]);
    const result={step,build:app.config.buildId,at:new Date().toISOString(),browser:app.browser.version(),
      env:'Isolated AppShell, headless Chrome, controlled API',checks:state.checks,posts:state.posts.length};
    if(output) fs.writeFileSync(path.join(output,step+'.json'),JSON.stringify(result,null,2)+'\n');
    console.log('PASS',JSON.stringify(result));
  } catch(e) {
    console.error(errors,state.requests.map(p=>p.split('?')[0]).slice(-9));
    throw e;
  } finally { await app.close(); }
}


async function layout(page) {
  return page.evaluate(()=>{
    const box = el=>el.getBoundingClientRect();
    const controls = [...document.querySelectorAll('.chat-top-bar button:not(.bgm-bubble-actions button),.bar-profile')].filter(el=>el.offsetWidth);
    const positions=controls.map(el=>{
      const b=box(el);
      return [b.left,b.right,el.contains(document.elementFromPoint(b.left+b.width/2,b.top+b.height/2))];
    });
    const last=box([...document.querySelectorAll('.msg-row .msg-bubble')].at(-1));
    const composer=box(document.querySelector('.input-area'));
    return {size:[innerWidth,innerHeight],positions,header:box(document.querySelector('.chat-top-bar')).bottom,
      last:[last.top,last.bottom],composer:[composer.top,composer.bottom],overflow:document.body.scrollWidth>innerWidth};
  });
}
function assertLayout(v) {
  assert.ok(v.positions.every(([x,r,hit],i)=>hit && x>=(v.positions[i-1]?.[1]||0) && r<=v.size[0]),JSON.stringify(v));
  assert.ok(!v.overflow && v.last[1]<=v.composer[0]+1 && v.last[1]>v.header && v.composer[1]<=v.size[1]+1,JSON.stringify(v));
}
cases.s01=async ({page,state,$,open,input,shot,list})=>{
  state.rows=history();
  state.rows.at(-1).content='走过熟悉的街道，今天又有新的发现。'.repeat(6);
  await open();
  await input.fill('我还多加了两勺！');
  assert.deepEqual(await $('.input-area button:visible').evaluateAll(buttons=>buttons.map(b=>b.id)),['send-btn']);
  assert.equal(await $('.input-area .chat-voice-mode[hidden],.input-area .chat-voice-hold[hidden]').count(),2);
  for (const [width,height] of [[390,844],[320,476],[844,390]]) {
    await page.setViewportSize({width,height});
    await page.evaluate(compact=>{
      document.querySelector('#agent-tip').classList.toggle('hidden',!compact);
      document.querySelector('#tip-content').textContent='有 3 条新消息';
      document.querySelector('#chat-messages').classList.toggle('has-tip',compact);
      for(const name of ['dial','disc']) {
        const slot=document.querySelector('.chat-'+name+'-slot');
        if(!slot.children.length && !document.querySelector('[data-chat-action="call"]') && compact) {
          const b=document.createElement('button'); b.className='bar-action'; b.dataset.fixture=name;
          slot.appendChild(b);
        }
      }
    },width!==390);
    await list.evaluate(el=>el.scrollTop=el.scrollHeight);
    await wait(150);
    const v=await layout(page);assertLayout(v);state.checks.push(v);
    await shot(String(width));
  }
};

const relationship = {
  level_info: { level: 2, name: '熟悉', description: '彼此熟悉的陪伴', perks: ['文字聊天', '语音通话'], next_level_name: '亲密', next_perks: ['更多故事'] },
  growth_info: { is_max_level: false, points_in_level: 42, points_needed: 100, points_to_next: 58, progress_percent: 42 },
  milestones: { known_days: 33, total_conversation_rounds: 210, consecutive_login_days: 8, silence_days: 0, first_conversation_at: '2026-10-01T10:00:00+08:00' },
  today_growth: { today_total_points: 42, today_dialog_points: 12, today_dialog_limit_reached: false, today_remaining_dialog: 88, today_voice_points: 5, today_session_points: 20, today_login_points: 5, today_reply_points: 0 },
  level_history: [{ level_name: '相识', achieved_at: '2026-10-02T12:20:00+08:00' }], ai_current_emotion: '平静'
};

function begin(res,body,id,extra={}) {
  const info={type:'meta',message_count:2,operation:'send',request_id:body.client_message_id,state_revision:'3',
    generation_id:'g'+id,effective_generation_id:'g'+id,effective_deadline_at:new Date(Date.now()+180000).toISOString(),
    source_messages:[{source:'user',id,sort_seq:String(id)}],...extra};
  res.writeHead(200,{'Content-Type':'text/event-stream'});
  frames(res,info);
  return info;
}
function finish(res,id,messages,extra={}) {
  frames(res,{type:'done',state_revision:'4',round_id:'round-'+id,messages,emotion:{label:'平静'},...extra});
  res.end();
}
async function remount(page) {
  await page.evaluate(()=>AppShell.router.navigate('/pages/chat.html',{replace:true,force:true}));
  await page.waitForFunction(()=>AppShell.router.current.phase==='mounted');
}
cases.s02=async ({state,open,page,mounted,$,input,send,shot,list})=>{
  state.rows=history();state.badge={unread_reply_count:2,new_post_count:5};
  const levels=['熟悉','知心好友'];
  Object.assign(state.routes,{
    '/api/relationship/detail':res=>json(res,relationship),
    '/api/relationship/growth-log':res=>json(res,{list:[],total:0}),
    '/api/feed/list':res=>json(res,{posts:[],next_cursor:null}),
    '/api/memory/list':res=>json(res,{list:[],total:0}),
    '/api/feed/events':res=>{res.writeHead(200,{'Content-Type':'text/event-stream'});res.write(': idle\n\n');},
    '/api/chat/send':(res,body)=>{
      const id=state.rows.length+1;
      begin(res,body,id);
      const m=msg(id+1,'assistant','今天开心吗？');
      state.rows.push(msg(id,'user',body.content),m);
      finish(res,id,[m],{leveled_up:true,new_level_name:levels.shift()});
    }
  });
  await open();
  const badge=$('#btn-feed .feed-badge.is-on');
  assert.equal(await badge.innerText(),'7');
  async function visit(selector,route,query='') {
    await $(selector).click();await mounted(route);
    if(route==='relationship') {
      // Relationship consumes the flag and shows the upgrade dialog after mount.
      await $('.levelup-overlay[aria-label="关系升级"]').waitFor();
      await $('#lu-close-btn').click();
      assert.equal(new URL(page.url()).search,'');
    } else assert.equal(new URL(page.url()).search,query);
    state.checks.push(route+query);
    await page.goBack();await mounted('chat');await $('[data-message-id="20"]').waitFor();
  }
  state.badge={unread_reply_count:0,new_post_count:3};
  await visit('#btn-feed','feed','?focus=unread_reply');
  assert.equal(await badge.innerText(),'3');
  state.badge={unread_reply_count:0,new_post_count:0};
  await visit('#btn-feed','feed');
  assert.equal(await badge.count(),0);
  state.routes['/api/feed/badge']=res=>json(res,null,500,500);
  await visit('[data-chat-action=memory]','memory');
  assert.equal(await badge.count(),0);
  for(const level of ['熟悉','知心好友']) {
    await input.fill('你好');await send.click();
    const tip=$('.levelup-tip');
    assert.ok((await tip.innerText()).includes(level));
    if(level==='熟悉') {
      const start=Date.now();await tip.waitFor({state:'detached'});
      const elapsed=Date.now()-start;assert.ok(elapsed>5600 && elapsed<6700);
      state.checks.push({elapsed});continue;
    }
    await input.fill('还没写完');await list.evaluate(el=>el.scrollTop=120);
    const anchor=()=> $('[data-message-id="5"]').evaluate(el=>el.getBoundingClientRect().top);
    const before=await anchor();await shot('level');
    await visit('.lt-btn','relationship','?just_leveled_up=true');
    await wait(200);
    const after=await anchor();assert.ok(Math.abs(after-before)<3,JSON.stringify({before,after}));
    assert.equal(await input.inputValue(),'还没写完');state.checks.push({before,after,draftRestored:true});
  }
};

cases.s03=async ({state,open,page,input,send,$,shot})=>{
  state.rows=[...history(),msg(21,'user','再试一次',{delivery_status:'failed_timeout'})];
  state.routes['/api/chat/resend-eligibility']=res=>json(res,{can_resend:true,message_ids:[21],group_id:'test-a',group_version:'1'});
  state.routes['/api/chat/send']=(res,body)=>begin(res,body,21+state.posts.length);
  await open();
  await $('.msg-bang').waitFor();
  await input.fill('  \n ');await input.press('Enter');assert.ok(await send.isDisabled());
  await input.fill('拼音');await input.dispatchEvent('compositionstart');
  await input.dispatchEvent('keydown',{key:'Enter',isComposing:true,keyCode:229});await input.dispatchEvent('compositionend');
  assert.equal(state.posts.length,0);
  await input.press('Shift+Enter');assert.equal(await input.inputValue(),'拼音\n');
  await page.setViewportSize({width:375,height:480});
  await input.fill('换行\n'.repeat(16));
  const dims=await input.evaluate(el=>[el.clientHeight,el.scrollHeight,innerHeight]);
  assert.ok(dims[0]<=dims[2]/3 && dims[0]>44 && dims[1]>dims[0]);
  await wait(150);const view=await layout(page);assertLayout(view);await shot('keyboard');
  await input.fill('按箭头');await send.click();
  assert.ok(await input.evaluate(el=>el===document.activeElement));
  await page.evaluate(()=>{
    const el=document.querySelector('#msg-input');
    el.value='等一下';el.dispatchEvent(new Event('input'));
    document.querySelector('#send-btn').click();
    document.querySelector('.msg-bang').click();
  });
  await until(()=>state.posts.length===1);await wait(350);
  assert.equal(await input.inputValue(),'等一下');
  assert.equal(state.requests.filter(p=>p==='/api/chat/resend').length,0);
  await input.fill('按回车');await input.press('Enter');
  await until(()=>state.posts.length===2);
  assert.deepEqual(state.posts.map(p=>p.content),['按箭头','按回车']);
  assert.equal(await $('.msg-row.user').count(),state.rows.filter(m=>m.source==='user').length+2);
  assert.ok(!state.requests.some(p=>p.startsWith('/api/voice/')));
  await wait(350);
  const cdp=await page.context().newCDPSession(page);
  await cdp.send('Emulation.setTouchEmulationEnabled',{enabled:true});
  await input.fill('实际触点');const b=await send.boundingBox();
  await cdp.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[{x:b.x+20,y:b.y+20}]});
  await cdp.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
  await wait(350);assert.equal(state.posts.length,3,'touch must activate send once');
  assert.ok(await input.evaluate(el=>el===document.activeElement));
  state.checks.push({dims,view,touch:1,click:1,enter:1,ime:0,debounced:2,focus:true});
};

cases.s04=async ({state,page,open,input,send,$,shot})=>{
  state.rows=[msg(1,'user','今天终于准时下班了。'),msg(2,'assistant','那你现在到哪儿啦？'),msg(3,'assistant','吃饭了吗？'),
    msg(4,'user','吃了。'),msg(5,'user','还去散了步。')];
  const streams=[];
  state.routes['/api/chat/send']=(res,body)=>{
    const id=6+streams.length;
    const meta=begin(res,body,id);
    streams.push({res,meta});state.rows.push(msg(id,'user',body.content));
  };
  await open();const avatar=await $('#chat-header-avatar').getAttribute('src');
  const submit=async text=>{await input.fill(text);await send.click();await $('.thinking-bubble').waitFor()};
  await submit('路上碰到一家花店。');await until(()=>streams.length===1);
  assert.equal(await $('.loading-dots span').count(),3);
  const delta=(index,content,extra={})=>({type:'delta',message_index:index,content,...extra});
  frames(streams[0].res,delta(0,'好呀'));
  await page.getByText('好呀',{exact:true}).waitFor();
  assert.equal(await $('.thinking-bubble').count(),0);
  await wait(330);await submit('你猜我买了什么？');await until(()=>streams.length===2);
  frames(streams[0].res,delta(0,'迟到的回复'));
  const {res}=streams[1];frames(res,delta(0,'过期',{state_revision:'1'}),delta(0,'迟到',{generation_id:'g6'}),
    delta(0,'我猜'),delta(0,'猜看'),delta(1,'是雏菊？'));
  await page.getByText('是雏菊？',{exact:true}).waitFor();
  assert.deepEqual((await $('.msg-content').allTextContents()).slice(-2),['我猜猜看','是雏菊？']);
  assert.doesNotMatch(await $('#chat-messages').innerText(),/好呀|过期|迟到/);
  await shot('stream');
  await page.route('**/images/avatar/emotion_happy.png',route=>route.abort());
  const replies=[msg(8,'assistant','我猜猜看。'),msg(9,'assistant','是小雏菊吗？')];
  state.rows.push(...replies);finish(res,7,replies,{emotion:{label:'开心'}});
  await $('[data-message-id="9"]').waitFor();
  await page.waitForFunction(()=>document.querySelector('#chat-bg-image').style.backgroundImage.includes('default.png'));
  assert.equal(await $('#chat-header-avatar').getAttribute('src'),avatar);
  const snapshot=()=>$('.msg-row').evaluateAll(rows=>rows.map(row=>{
    const img=row.querySelector('img'),bubble=row.querySelector('.msg-bubble');
    return [row.dataset.messageId,!!img?.offsetWidth && getComputedStyle(img).visibility==='visible',
      bubble.textContent.trim(),Math.round(bubble.getBoundingClientRect().left),getComputedStyle(bubble).backgroundColor];
  }));
  const live=await snapshot();
  assert.deepEqual(live.map(r=>r[0]),state.rows.map(m=>String(m.id)));
  assert.deepEqual(live.map(r=>r[1]),[false,true,false,false,false,false,false,true,false]);
  assert.deepEqual(live.map(r=>r[2]),state.rows.map(m=>m.content));
  assert.ok(live[0][3]>live[1][3] && live[0][4]!==live[1][4]);
  await shot('live');await remount(page);await $('[data-message-id="9"]').waitFor();
  assert.deepEqual(await snapshot(),live);await shot('restored');
  state.checks.push({rows:live.map(([id,portrait])=>[id,portrait]),late:0,corrected:2,backgroundFallback:true});
};

cases.s12=async ({state,page,open,$,input,send,shot})=>{
  const modal=$('#auth-login-modal.is-open');
  const asUser=id=>page.waitForFunction(id=>AppShell.router.current.phase==='mounted' &&
    AppShell.router.current.context.principalId===id,id);
  state.rows=[msg(1,'assistant','本人会话'),call(2)];
  state.badge={new_post_count:6};
  await open(null);await input.fill('暂存');
  for(const action of [send,$('[data-chat-action=memory]')]) {
    await action.click();await modal.waitFor();assert.equal(await modal.count(),1);
    await $('.auth-modal-close').click();await modal.waitFor({state:'hidden'});
    assert.equal(await input.inputValue(),'暂存');
  }
  await send.click();await $('#auth-modal-login-username').fill('tester');
  await $('#auth-modal-login-password').fill('Password123');
  await $('form[data-auth-modal-panel="login"]').evaluate(form=>form.requestSubmit());
  await asUser('1');await $('.voice-call-row').waitFor();
  assert.equal(state.posts.length,0);assert.equal(await input.inputValue(),'暂存');
  let expire;
  state.routes['/api/chat/send']=res=>{expire=()=>json(res,null,401,401)};
  await send.click();await until(()=>expire);await input.fill('后写的内容');expire();
  await asUser(null);await modal.waitFor();assert.equal(await modal.count(),1);
  assert.equal(await input.inputValue(),'后写的内容');assert.equal(await $('.msg-row,.feed-badge.is-on').count(),0);
  await $('.auth-modal-close').click();
  const switchUser=async id=>{await page.evaluate(value=>AppShell.services.auth.accept(value),token(id));await asUser(String(id))};
  const late=[];
  for(const path of ['/api/chat/timeline','/api/feed/badge']) {
    state.routes[path]=res=>{late.push(()=>json(res,path.endsWith('timeline')?{items:state.rows,has_more:false}:state.badge))};
  }
  await switchUser(1);await until(()=>late.length>=2);
  state.routes['/api/chat/timeline']=res=>json(res,{items:[msg(43,'assistant','新会话')],has_more:false});
  state.routes['/api/feed/badge']=res=>json(res,{new_post_count:1});
  await switchUser(2);await $('[data-message-id="43"]').waitFor();
  late.forEach(f=>f());await wait(150);
  assert.equal(await $('.msg-row').count(),1);assert.equal(await $('.feed-badge').innerText(),'1');
  assert.equal(await input.inputValue(),'');
  state.routes['/api/feed/badge']=res=>json(res,null,401,401);
  await remount(page);await asUser(null);await wait(150);
  assert.equal(await $('.msg-row,.feed-badge.is-on,#auth-login-modal.is-open').count(),0);
  state.checks.push({cancel:2,autoSend:0,interactiveModal:1,silentModal:0,crossAccountRows:0,late:late.length});
};
function call(id,extra={}) {
  return {source:'call',call_id:'sample-'+id,sort_seq:String(id),call_status:'ended',duration_seconds:65,
    created_at:new Date(Date.now()-60000+id*1000).toISOString(),summary_status:'ready',call_summary:'合成摘要',...extra};
}

function dialogs(page) {
  const seen=[];
  page.on('dialog', async d=>{seen.push(d.message());await d.accept()});
  return seen;
}
cases.s06=async ({state,open,page,input,send,$,shot})=>{
  const notices=dialogs(page);
  let release;
  state.routes['/api/chat/client-timing']=res=>{release=()=>json(res,timing)};
  state.routes['/api/chat/send']=(res,body)=>{begin(res,body,1);finish(res,1,[msg(2,'assistant','收到了')])};
  await open();await input.fill('一');assert.ok(await send.isEnabled());await send.click();
  await until(()=>notices.length);
  assert.deepEqual(notices,['聊天连接准备中，请稍后再试']);
  assert.equal(await input.inputValue(),'');assert.equal(state.posts.length,0);
  assert.equal(await $('.msg-row').count(),0);
  state.checks.push({case:'E04',posts:0,rows:0,cleared:true,notices});
  delete state.routes['/api/chat/client-timing'];release();
  await until(()=>state.requests.some(p=>p.startsWith('/api/chat/timeline')));
  for(const mode of ['E03','E05']) {
    if(mode==='E05') {
      state.routes['/api/chat/timeline']=res=>json(res,null,500,503);
      await remount(page);
      await until(()=>state.requests.filter(p=>p.startsWith('/api/chat/timeline?limit=20')).length>=2);
    }
    await wait(150);
    assert.equal(await $('.msg-row,#chat-messages button,.agent-tip:not(.hidden)').count(),0);
    assert.ok(await send.isDisabled());await input.fill(mode);assert.ok(await send.isEnabled());await shot(mode);
    await send.click();await $('[data-message-id="2"]').waitFor();
    assert.equal(state.posts.at(-1).content,mode);assert.equal(await input.inputValue(),'');
    state.checks.push({case:mode,initialRows:0,posts:1});
  }
  assert.equal(state.posts.length,2);
};

cases.s05=async ({state,page,open,$,input,send,shot})=>{
  const seen=dialogs(page);
  const pending=id=>msg(id,'user','待处理 '+id,{delivery_status:'pending_llm'});
  state.rows=[pending(1),msg(2,'assistant','收到'),pending(3),pending(4),msg(5,'agent','吃饭了吗？'),pending(6),pending(7)];
  let capacity=[3,4,6,7]
  state.routes['/api/chat/resend-eligibility']=res=>json(res,{can_resend:false,message_ids:[],
    pending_message_ids:capacity,capacity_revision:String(capacity.length)})
  state.routes['/api/chat/send']=(res,body)=>{
    capacity=[3,4,6,7,8]
    begin(res,body,8,{pending_message_ids:capacity,capacity_revision:'5'})
  };
  await open();await input.fill('第五条');await send.click();await $('[data-message-id="8"]').waitFor();
  await wait(330);await input.fill('再一条');await send.click();await until(()=>seen.length);
  assert.match(seen[0],/待处理消息过多/);assert.equal(await input.inputValue(),'再一条');
  assert.equal(await page.evaluate(()=>sessionStorage.getItem('chat_draft')),'再一条');
  assert.equal(await $('.user.msg-row').count(),6);assert.equal(state.posts.length,1);await shot('full');
  state.checks.push({pending:4,allowed:1,atFive:0,retained:true});
  for(const reason of ['failed_error','failed_timeout']) {
    await page.evaluate(()=>localStorage.removeItem('chat_submissions:1'));
    capacity=[3,4,6,7]
    state.rows=[...state.rows.slice(0,7),msg(8,'user','上次未成功',{delivery_status:reason})];
    await remount(page);await $('[data-message-id="8"]').waitFor();
    const before=state.posts.length;await input.fill('继续');await send.click();
    await until(()=>state.posts.length===before+1);assert.equal(await input.inputValue(),'');
    state.checks.push({pending:5,reason,posts:1});
  }
  assert.equal(seen.length,1);
};

cases.s07=async ({page,open,state,input,send,$})=>{
  const seen=dialogs(page);let current;
  state.rows=[msg(1,'user','旧消息')];
  state.routes['/api/chat/send']=(res,body)=>{current={res,body}};
  await open();
  const codes=[10100,10101,10104,10105,10107,10109];
  for(const [index,code] of codes.entries()) {
    current=null;await input.fill('这一次');await send.click();await until(()=>current);
    assert.equal(await $('.msg-row.user').count(),2);
    assert.equal(await $('.thinking-bubble').count(),0,'请求尚未受理，不显示小梦的回复提示');
    assert.equal(await $('.msg-row.user .chat-queue-state').textContent(),'发送中');
    const next=index%2?'新内容':'';
    if(next) await input.fill(next);
    const message=index%3===0?'请稍候':undefined;
    current.res.writeHead(200,{'Content-Type':'application/json'}).end(JSON.stringify({code,message}));
    // v1.7 §7.2 keeps a local rejected bubble until cancellation or successful manual retry.
    const local=$('.msg-row.user[data-request-id]:not([data-message-id])');
    const status=local.locator('.chat-queue-state');
    await status.getByRole('button',{name:'取消'}).waitFor();
    assert.equal(await status.evaluate(el=>el.firstChild.textContent),message||'请求未被接受');
    const permanent=[10100,10101,10109].includes(code);
    assert.equal(await status.getByText('重试发送').count(),permanent?0:1);
    assert.equal(await local.getAttribute('data-queue'),permanent?'rejected':'failed');
    const saved=await page.evaluate(()=>JSON.parse(sessionStorage.getItem('chat_send_queue:v1')).items);
    assert.equal(saved.length,1);
    assert.equal(saved[0].id,current.body.client_message_id);
    assert.equal(saved[0].content,permanent?null:'这一次');
    assert.equal(await $('.thinking-bubble,.msg-bang').count(),0);
    assert.equal(await $('.msg-row[data-message-id]').count(),1);
    assert.equal(await input.inputValue(),next);
    await status.getByRole('button',{name:'取消'}).click();
    assert.equal(await $('.msg-row').count(),1);
    assert.equal(await $('.msg-row').getAttribute('data-message-id'),'1');
    state.checks.push({code,newInput:!!next,remaining:1,fallback:!message});
    await wait(320);
  }
  for(const kind of ['accepted','lost']) {
    current=null;await input.fill(kind);await send.click();await until(()=>current);
    if(kind==='lost') {
      // Make interruption unambiguous even on a reused Chrome keep-alive connection.
      current.res.writeHead(200,{'Content-Type':'text/event-stream'});
      current.res.write(': connected\n\n',()=>current.res.destroy());
    }
    else json(current.res,{operation:'send',request_id:current.body.client_message_id,
      admission_state:'accepted',processing_state:'unverified',state_revision:'5',
      source_messages:[{source:'user',id:2,sort_seq:'2'}]},10100);
    await until(async()=>await $('.msg-sync-status').count()>0);
    await wait(350);assert.equal(seen.length,0);
    assert.equal(await $('.chat-queue-state button,.msg-bang').count(),0);
    assert.equal(await $('.msg-row.user').count(),kind==='lost'?3:2);
    state.checks.push({kind,rejections:0});
  }
  assert.equal(state.posts.length,8);
};

cases.s08=async ({page,state,open,input,send,$,shot})=>{
  let query,meta;
  state.routes['/api/chat/send']=(res,body)=>{
    meta=begin(res,body,37);
    frames(res,{type:'delta',message_index:0,content:'先等'});
    res.end();
  };
  state.fallback=(p,res)=>{
    if(!p.includes('/submissions/')) return false;
    query={p,res};return true;
  };
  await open();await input.fill('今天天气如何');await send.click();
  await $('.msg-sync-status').waitFor();await until(()=>query);
  assert.equal(await $('[data-message-id="37"] .msg-sync-status').innerText(),'待核实');
  assert.equal(await $('.msg-bang').count(),0);await shot('pending');
  const original=state.posts[0].client_message_id;
  const path=query.p;assert.match(path,/submissions\/send\//);
  assert.equal(Buffer.from(path.split('/').at(-1).slice(4),'base64url').toString(),original);
  json(query.res,{...meta,state_revision:'1',admission_state:'accepted',processing_state:'failed',can_resend:true});
  query=null;await wait(80);assert.equal(await $('.msg-bang').count(),0);
  await page.evaluate(()=>window.dispatchEvent(new Event('online')));
  await until(()=>query);assert.equal(query.p,path);
  json(query.res,{...meta,state_revision:'8',admission_state:'accepted',processing_state:'success',
    result:{round_id:'round',messages:[msg(38,'assistant','是晴天。')]}});
  await $('[data-message-id="38"]').waitFor();assert.equal(await $('.msg-sync-status,.msg-bang').count(),0);
  assert.equal(await $('[data-message-id="37"]').getAttribute('data-delivery'),'delivered');
  await page.evaluate(()=>{
    localStorage.setItem('chat_submissions:1',JSON.stringify([{operation:'send',request_id:'no-row',
      submitted_at:Date.now()-300000,until:Date.now()-1,exhausted:true,source_messages:[]}]));
  });
  query=null;await remount(page);await until(()=>query);
  json(query.res,{operation:'send',request_id:'no-row',admission_state:'not_found',source_messages:[]});
  await $('#chat-sync-note').waitFor();assert.equal(await $('.msg-bang,.msg-row').count(),0);
  await shot('missing');assert.equal(state.posts.length,1);
  state.checks.push({sameOperationAndId:true,staleRejected:true,verifiedRows:[37,38],missing:'top',resends:0});
};

cases.s09=async ({page,open,state,input,send,$,shot})=>{
  state.rows=[msg(1,'user','第一句',{delivery_status:'failed_timeout'}),msg(2,'user','第二句',{delivery_status:'failed_error'}),
    msg(3,'user','已送达')];
  let eligible=[1,2], terminal;
  const resend=[];
  state.routes['/api/chat/resend-eligibility']=res=>json(res,{can_resend:eligible.length>0,message_ids:eligible,group_id:'group-a',group_version:'12'});
  state.routes['/api/chat/resend']=(res,body,url,req)=>{
    resend.push({body,key:req.headers['idempotency-key']});
    begin(res,body,1,{operation:'resend',request_id:body.client_resend_id,source_messages:eligible.map(id=>({source:'user',id,sort_seq:String(id)}))});
    finish(res,1,[msg(4,'assistant','重试成功')]);
  };
  await open();
  const ids=()=>$('.msg-row.user').evaluateAll(rows=>rows.map(r=>r.dataset.messageId));
  for (const id of [1,2]) {
    if(id===2) await remount(page);
    await input.fill('新的草稿');
    await $('[data-message-id="2"] .msg-bang').waitFor();
    const enabled=await $('.msg-bang').evaluateAll(nodes=>nodes.map(b=>Number(b.closest('.msg-row').dataset.messageId)));
    assert.deepEqual(enabled,eligible);if(id===1)await shot('batch');
    const before=await ids();assert.deepEqual(before,['1','2','3']);
    await page.evaluate(id=>{
      const choices=document.querySelectorAll('.msg-bang');
      choices[id-1].click();choices[2-id].click();
    },id);
    await $('[data-message-id="4"]').waitFor();
    assert.equal(resend.length,id);
    assert.deepEqual(Object.keys(resend.at(-1).body).sort(),['client_resend_id','group_id','group_version','voice_capability']);
    assert.deepEqual(resend.at(-1).body.voice_capability,{version:1,can_play:false});
    assert.equal(resend.at(-1).body.group_id,'group-a');assert.equal(resend.at(-1).body.group_version,'12');
    assert.equal(resend.at(-1).key,resend.at(-1).body.client_resend_id);
    assert.deepEqual(await ids(),before);assert.equal(await input.inputValue(),'新的草稿');
    assert.deepEqual(await $('.msg-row.user[data-processing=success]').evaluateAll(rr=>rr.map(r=>+r.dataset.messageId)),[1,2]);
    state.checks.push({clicked:id,enabled,ids:before,retained:true,oneResend:true});
  }
  eligible=[];await remount(page);await $('[data-message-id="2"]').waitFor();
  await wait(120);assert.equal(await $('.msg-bang,.msg-sync-status').count(),0);
  state.routes['/api/chat/send']=(res,b)=>json(res,{operation:'send',request_id:b.client_message_id,state_revision:'2',
    admission_state:'accepted',processing_state:terminal[0],status_reason:terminal[1],can_resend:false,
    source_messages:[{source:'user',id:state.posts.length+10,sort_seq:String(state.posts.length+10)}]});
  for(terminal of [['superseded',null,'已作废'],['failed','content_blocked','内容未通过安全检查'],['failed','deadline_exceeded','回复失败'],[null,null,'待核实']]) {
    await input.fill('另一条');await send.click();
    await page.getByText(terminal[2],{exact:true}).waitFor();
    assert.equal(await $('.msg-bang').count(),0);state.checks.push(terminal[2]);await wait(325);
  }
  assert.equal(resend.length,2);await shot('status');
};

cases.s10=async ({open,state,page,$,input,list,shot})=>{
  const top=()=>list.evaluate(el=>el.scrollTop=0);
  const base=Date.parse('2026-12-09T23:47:00+08:00');
  const rows=Array.from({length:60},(_,i)=>msg(i+1, i===19||i===20?'assistant':'user','历史 '+(i+1),
    {created_at:new Date(base+([0,5,11,13][i]??13)*60000).toISOString()}));
  const requests=[];let failing=true;
  state.routes['/api/chat/timeline']=(res,body,url)=>{
    const c=Number(url.searchParams.get('cursor')||61);
    if(url.searchParams.has('after'))return json(res,{items:[],has_more:false});
    requests.push(c);
    if(c===41 && failing) return json(res,null,500,503);
    return json(res,{items:rows.slice(c-21,c),next_cursor:c-20,has_more:c>21});
  };
  await open();await input.fill('继续看');
  const pos=async id=>$('[data-message-id="'+id+'"]').evaluate(el=>el.getBoundingClientRect().top);
  await top();const start=await pos(41);await until(()=>requests.includes(41));await wait(100);
  assert.equal(await pos(41),start);assert.equal(await $('.msg-row').count(),20);
  assert.equal(await input.inputValue(),'继续看');assert.equal(await $('#chat-messages button').count(),0);
  state.checks.push({failed:41,start,preserved:true});failing=false;
  for(const id of [41,21]) {
    await list.evaluate(el=>el.scrollTop=300);await wait(100);await top();
    await $('[data-message-id="'+(id-20)+'"]').waitFor();
    const after=await pos(id);assert.ok(Math.abs(after-start)<2,JSON.stringify({id,start,after}));
    state.checks.push({id,start,after});
  }
  await top();await wait(150);
  assert.deepEqual(requests,[61,41,41,21]);
  assert.deepEqual(await $('.msg-row').evaluateAll(rr=>rr.map(r=>+r.dataset.messageId)),rows.map(m=>m.id));
  assert.deepEqual(await $('.msg-time-divider').evaluateAll(rr=>rr.map(r=>+r.nextElementSibling.dataset.messageId)),[1,3,4]);
  assert.ok(await $('[data-message-id="21"] img').isHidden());
  assert.ok(!state.requests.some(p=>p.includes('cursor=')&&p.includes('after=')));
  state.checks.push({requests,dividers:[1,3,4],rows:60});await shot('history');
};

const wake=page=>page.evaluate(()=>window.dispatchEvent(new Event('online')));
const nav=(page,name)=>page.evaluate(name=>AppShell.router.navigate('/pages/'+name+'.html'),name);
const divider=page=>page.locator('.msg-row[data-chat-unread="1"]').evaluateAll(rr=>rr
  .filter(el=>getComputedStyle(el,'::before').content.includes('新消息'))
  .map(el=>[el.dataset.messageSource,el.dataset.messageId,Math.round(el.getBoundingClientRect().top)]));
function unreadAPI(state) {
  const ref=m=>m?{source:m.source,id:m.id,sort_seq:m.sort_seq}:null;
  const unread=()=>state.rows.filter(r=>r.is_read===false);
  state.routes['/api/chat/unread']=res=>{
    const rows=unread();json(res,{count:rows.length,first_unread:ref(rows[0]),latest_unread:ref(rows.at(-1))});
  };
  state.routes['/api/chat/unread/status']=res=>json(res,{unread:unread().map(ref)});
  state.routes['/api/feed/list']=res=>json(res,{posts:[],next_cursor:null});
  state.routes['/api/relationship/status']=res=>json(res,{level:1,current_points:0});
}
cases.s11=async ({page,state,open,$,shot,mounted,app})=>{
  unreadAPI(state);
  const item=(id,source,seq)=>msg(id,source,'未读的问候 '+seq,{is_read:false,sort_seq:String(seq)});
  const first=item(101,'agent',3),second=item(101,'assistant',5);
  state.rows=[msg(1,'user','开始'),msg(2,'user','之前'),first,call(4),second,
    msg(6,'user','超时',{delivery_status:'failed_timeout'}),...Array.from({length:28},(_,i)=>msg(i+7,'user','后续消息 '+i))];
  state.routes['/api/chat/timeline']=(res,b,url)=>{
    const c=url.searchParams.get('cursor'),after=url.searchParams.get('after');
    const items=state.rows.filter(m=>(!c||+m.sort_seq<+c)&&(!after||+m.sort_seq>+after));
    json(res,{items:after?items:items.slice(-20),next_cursor:!after&&items.length>20?items.at(-20).sort_seq:null,has_more:!after&&items.length>20});
  };
  await open(1,'index');
  await page.evaluate(()=>{const t=performance.now();Object.defineProperty(performance,'now',{value:()=>t})});
  for(const route of ['index','feed']) {
    if(route==='feed')await nav(page,'feed');
    const badge=$(route==='index'?'#unread-badge':'#msg-badge');
    await badge.waitFor();assert.equal(await badge.innerText(),'2');await badge.click();
    await mounted('chat');await $('[data-message-source="agent"][data-message-id="101"]').waitFor();
    await until(async()=>!page.url().includes('focus='));
    const line=await divider(page);
    assert.equal(line.length,1);assert.deepEqual(line[0].slice(0,2),['agent','101']);
    assert.ok(line[0][2]>=64&&line[0][2]<150,JSON.stringify(line));
    assert.equal(await $('.msg-unread-tag').count(),2);
    assert.equal(await $('.agent .msg-bubble').evaluate(e=>getComputedStyle(e).borderLeftWidth),'4px');
    state.checks.push({route,line});await wait(320);await shot('first');
  }
  await $('#tip-close').click();assert.ok(await $('#agent-tip').evaluate(e=>e.classList.contains('hidden')));
  await remount(page);await $('[data-message-id="34"]').waitFor();
  assert.ok(await $('#agent-tip').evaluate(e=>e.classList.contains('hidden')));
  const other=await app.context.newPage();await other.emulateMedia({reducedMotion:'reduce'});
  await other.goto(app.origin+'/pages/chat.html');await other.locator('#agent-tip:not(.hidden)').waitFor();
  await other.close();await page.bringToFront();
  await page.mouse.move(180,360);await page.mouse.wheel(0,150);await wait(100);
  await $('#chat-messages').evaluate(e=>e.scrollTop=240);await wait(100);
  const position=()=>$('#chat-messages').evaluate(e=>{
    const row=[...e.querySelectorAll('.msg-row')].find(r=>r.getBoundingClientRect().top>=150);
    return {id:row.dataset.messageId,y:row.getBoundingClientRect().top,scrollTop:e.scrollTop};
  });
  const before=await position();
  state.rows.push(item(102,'assistant',35));await wake(page);
  await $('[data-message-id="102"]').waitFor();await $('#agent-tip:not(.hidden)').waitFor();
  assert.equal(await $('#tip-content').innerText(),'有 3 条新消息');
  const after=await position();
  assert.ok(after.id===before.id && Math.abs(after.y-before.y)<4,JSON.stringify({before,after}));
  await $('#tip-content').click();await until(async()=> (await divider(page))[0]?.[1]==='101');
  assert.equal((await divider(page)).length,1);await $('#tip-close').click();
  await page.evaluate(t=>AppShell.services.auth.accept(t),token(2));
  await $('#agent-tip:not(.hidden)').waitFor();
  state.checks.push({sameIdDifferentSources:2,reopened:3,perTab:true,perAccount:true,priorPosition:before});
};

cases.s15=async ({page,state,open,$,shot})=>{
  const long='沿着河岸走回家，路边的树已经开满了花。'.repeat(6);
  const card=$('[data-call-id=sample-1] button'),summary=card.locator('.voice-call-summary');
  const pending=call(6,{summary_status:'pending',call_summary:null});
  state.rows=[call(1,{call_summary:long}),...['failed','expired','not_applicable','ready'].map((summary_status,i)=>
    call(i+2,{summary_status,call_summary:i===3?'   ':null})),pending];
  let first,failed=false,repeat,release;
  const hold=new Promise(resolve=>release=resolve);
  const checks=[];
  state.routes['/api/chat/timeline']=(res,b,url)=>{
    if(url.searchParams.has('pending_reload')) {
      checks.push(Date.now()-first);
      return failed?json(res,null,500,503):json(res,{items:[call(6)],has_more:false});
    }
    if(url.searchParams.has('after'))return json(res,{items:repeat?[repeat]:[],has_more:false});
    return hold.then(()=>{first=Date.now();json(res,{items:state.rows,has_more:false})});
  };
  await open();release();await card.waitFor();
  assert.equal(await card.locator('.voice-call-title').innerText(),'语音通话 · 01:05');
  const height=()=>summary.evaluate(el=>el.clientHeight/parseFloat(getComputedStyle(el).lineHeight));
  assert.ok(Math.abs(await height()-2)<.05);
  assert.equal(await $('article.voice-call-card').count(),5);
  assert.deepEqual(await $('article .voice-call-summary').allInnerTexts(),[...Array(4).fill('刚刚聊了一会儿'),'摘要整理中']);
  await shot('collapsed');await card.click();assert.ok(await height()>2);assert.equal(await summary.textContent(),long);
  await shot('expanded');await card.click();assert.equal(await card.getAttribute('aria-expanded'),'false');
  repeat=pending;await wake(page);
  await $('[data-call-id=sample-6] button').waitFor();
  assert.ok(checks[0]>=2950&&checks[0]<3900);
  await card.click();await card.evaluate(el=>window.firstCard=el);
  repeat=call(1,{call_summary:'新摘要'});await wake(page);await page.getByText('新摘要',{exact:true}).waitFor();
  assert.ok(await card.evaluate(el=>el===window.firstCard && el.getAttribute('aria-expanded')==='true'));
  assert.equal(await $('.voice-call-row').count(),6);
  assert.equal(state.requests.filter(p=>p==='/api/voice/calls').length,0);
  failed=true;repeat=pending;await remount(page);await $('.voice-call-row').first().waitFor();
  await wake(page);await until(()=>checks.length===2);await wake(page);await wait(3200);
  assert.equal(checks.length,2);assert.equal(await $('[data-call-id=sample-6]').count(),1);
  assert.equal(await $('[data-call-id=sample-6] .voice-call-summary').innerText(),'摘要整理中');
  state.checks.push({refreshMs:checks,static:4,collapsed:2,updatedInPlace:true,noRetry:true});
};

async function hide(page,value) {
  await page.evaluate(hidden=>{
    Object.defineProperty(document,'hidden',{configurable:true,value:hidden});
    Object.defineProperty(document,'visibilityState',{configurable:true,value:hidden?'hidden':'visible'});
    document.dispatchEvent(new Event('visibilitychange'));
  },value);
}
cases.s16=async ({page,app,state,open,$,mounted})=>{
  const resource=ms=>({resource:'合成测试',expires_at:new Date(Date.now()+ms).toISOString()});
  const connected=call(1,{crisis_resource:resource(60000)});
  const missed=(id,time)=>call(id,{call_status:'missed',created_at:time,crisis_resource:resource(id===2?60000:-100)});
  state.rows=[connected,missed(2,'2026-12-12T10:10:10Z'),missed(3,null),missed(4,'invalid')];
  const area=$('[data-call-id=sample-1]'),help=area.locator('.voice-crisis-resource');
  const check=async (where,shown)=>{
    await area.waitFor();
    await help.waitFor({state:shown?'visible':'detached'});
    assert.equal(await area.locator('.voice-call-title').innerText(),'语音通话 · 01:05');
    assert.equal(await area.locator('button .voice-call-summary').innerText(),'合成摘要');
    state.checks.push({where,shown,call:1,duration:65,summary:true});
  };
  await open();await check('online',true);
  assert.equal(await $('.voice-crisis-resource').count(),2);
  assert.equal(await $('.voice-call-card .voice-crisis-resource,.is-missed .voice-call-summary,button.is-missed').count(),0);
  assert.equal(await $('.is-missed time').count(),1);
  assert.equal(await $('.is-missed time').getAttribute('datetime'),'2026-12-12T10:10:10.000Z');
  assert.deepEqual(await $('.is-missed .voice-call-title').allInnerTexts(),Array(3).fill('语音通话 · 未接听'));
  await area.locator('button').click();assert.equal(await area.locator('button').getAttribute('aria-expanded'),'true');
  let valid=600,late,hold=false;
  state.routes['/api/voice/calls/sample-1']=res=>{
    if(hold)late=()=>json(res,{crisis:resource(60000)});
    else json(res,{crisis:resource(valid)});
  };
  await wake(page);await until(async()=>Date.parse(await help.getAttribute('data-expires-at'))<Date.now()+900);
  await check('expiry',false);
  for(valid of [60000,-100]){
    await app.context.setOffline(true);await check('offline',false);
    await app.context.setOffline(false);await until(()=>state.requests.filter(p=>p==='/api/voice/calls/sample-1').length>=(valid>0?2:3));
    await wait(150);await check('online'+valid,valid>0);
  }
  for(const kind of ['valid','expired','late']) {
    connected.crisis_resource=resource(60000);await remount(page);await check('before '+kind,true);
    if(kind==='late'){hold=true;await wake(page);await until(()=>late);hold=false}
    await hide(page,true);assert.equal(await $('.voice-crisis-resource').count(),0);
    if(kind!=='valid')connected.crisis_resource=resource(-50);
    await hide(page,false);await mounted('chat');await area.waitFor();
    late?.();await wait(160);await check('resume '+kind,kind==='valid');
  }
  assert.equal(state.requests.filter(p=>p==='/api/voice/calls').length,0);
};

async function music(page,state,number=2) {
  // A silent, seekable WAV decoded by Chrome, never an external media request.
  const wav=Buffer.alloc(44+8000*2*60);
  wav.write('RIFF'); wav.writeUInt32LE(wav.length-8,4); wav.write('WAVEfmt ',8);
  [16,0x10001,8000,16000,0x100002].forEach((x,i)=>wav.writeUInt32LE(x,16+4*i));
  wav.write('data',36); wav.writeUInt32LE(wav.length-44,40);
  await page.addInitScript(()=>{
    window.testAudio=[];
    const play=HTMLMediaElement.prototype.play;
    HTMLMediaElement.prototype.play=function(...args) {
      if(this.src.startsWith('https://media.invalid/')) {
        if(!testAudio.includes(this)) testAudio.push(this);
        if(window.blockPlay) return Promise.reject(new DOMException('gesture','NotAllowedError'));
      }
      return play.apply(this,args);
    };
  });
  await page.route('https://media.invalid/**',async route=>{
    const url=route.request().url();
    const headers={'access-control-allow-origin':'*'};
    if(url.endsWith('.svg')){
      if(state.cover && await state.cover(url,route))return;
      return route.fulfill({headers,contentType:'image/svg+xml',body:'<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20"><circle cx="10" cy="10" r="10" fill="#c88899"/></svg>'});
    }
    return route.fulfill({headers,contentType:'audio/wav',body:wav});
  });
  state.songs=Array.from({length:number},(_,i)=>({id:'track-'+i,name:['桂花小巷','星光来信','晚风'][i],
    media_version:'v1',audio_url:'https://media.invalid/'+i+'.wav',duration_seconds:60,
    cover_url:'https://media.invalid/'+i+'.svg',cover_version:'v1'}));
  state.routes['/api/bgm/catalog']=res=>json(res,{catalog_version:1,tracks:state.songs,default_track_id:state.songs[0]?.id??null});
}
const disc='.bgm-bubble .bgm-record',panel='.bgm-bubble-actions';
const audioInfo=page=>page.evaluate(()=>{
  const s=AppShell.services.audio.state(),d=document.querySelector('.bgm-bubble .bgm-record'),
    m=testAudio.at(-1),r=d?.querySelector('.bgm-record-disc')?.getAnimations()[0];
  return {actual:s.actual,paused:m?.paused,muted:m?.muted,time:m?.currentTime,closed:s.closed,
    dock:s.bubble,track:s.track?.name,status:s.catalogStatus,blocked:s.recoveryRequired,
    cover:d?.dataset.cover,image:d?.querySelector('.bgm-record-cover')?.getAttribute('src')?.split('/').at(-1),
    playing:d?.classList.contains('is-playing'),motion:d?.classList.contains('is-motion-active'),
    duration:r?.effect.getTiming().duration,angle:r?.currentTime,rotation:r?.playState};
});
const playing=page=>page.waitForFunction(()=>AppShell.services.audio.state().actual==='playing'&&testAudio.some(a=>!a.paused && a.currentTime>0));
async function checkPanel(page) {
  const r=await page.locator(disc).boundingBox(), a=await page.locator(panel).boundingBox();
  assert.ok(r&&a&&a.y>=r.y+r.height&&Math.abs(a.x+a.width-r.x-r.width)<1&&a.x>=0&&a.y+a.height<=page.viewportSize().height,JSON.stringify({r,a}));
  const hit=await page.locator(panel+' button').evaluateAll(btns=>btns.every(el=>{
    const b=el.getBoundingClientRect();return el.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2));
  }));
  assert.ok(hit);return {r,a};
}
cases.s13=async ({page,state,$,open,input,list,shot,mounted})=>{
  await music(page,state);state.rows=history();
  await open(1,'feed');
  await $(disc).press('ArrowLeft');await $(disc).press('ArrowDown');
  const dock=(await audioInfo(page)).dock;
  assert.equal(dock.x,0);
  await nav(page,'chat');await mounted('chat');
  assert.equal(await $(disc).count(),1);assert.equal(await $('.chat-disc-slot .bgm-bubble').count(),1);
  await $(disc).tap();state.checks.push(await checkPanel(page));
  await $('.bgm-bubble-play').tap();await playing(page);
  await shot('music');
  for (const how of ['disc','collapse','input','scroll','escape']) {
    if(!await $(panel).isVisible())await $(disc).tap();
    assert.ok(await $(panel).isVisible());
    if(how==='disc')await $(disc).tap();
    if(how==='collapse')await $('.bgm-bubble-collapse').tap();
    if(how==='input')await input.tap();
    if(how==='scroll')await list.evaluate(el=>el.scrollTop-=200);
    if(how==='escape')await page.keyboard.press('Escape');
    await $(panel).waitFor({state:'hidden'});
    const s=await audioInfo(page);
    assert.ok(s.playing&&!s.paused);state.checks.push({how,time:s.time,paused:s.paused});
  }
  await input.focus();await page.setViewportSize({width:320,height:280});
  const before=await $(disc).boundingBox();
  await page.mouse.move(before.x+15,before.y+20);await page.mouse.down();await page.mouse.move(20,180,{steps:5});await page.mouse.up();
  assert.deepEqual(await $(disc).boundingBox(),before);
  await $(disc).press('ArrowRight');assert.deepEqual((await audioInfo(page)).dock,dock);
  await $(disc).tap();state.checks.push(await checkPanel(page));await shot('short');
  await page.setViewportSize({width:390,height:844});await nav(page,'feed');await mounted('feed');
  await $(disc).waitFor();const after=(await audioInfo(page)).dock;assert.deepEqual(after,dock);
  await nav(page,'chat');await mounted('chat');assert.equal(await $(disc).count(),1);
  await $(disc).tap();await $('.bgm-bubble-close').tap();
  await $(disc).waitFor({state:'detached'});
  await until(async()=>(await audioInfo(page)).paused);
  const s=await audioInfo(page);assert.ok(s.closed);assert.equal(await $('.chat-disc-slot').isVisible(),false);
  state.checks.push({dock,after,closed:s.closed,paused:s.paused});
};


cases.s14=async ({page,state,$,open,mounted,shot})=>{
  await music(page,state,3);
  const snap=async(label,expected)=>{
    const s=await audioInfo(page);state.checks.push({label,...s});
    for(const [key,val] of Object.entries(expected))assert.equal(s[key],val,label+' '+key+' '+JSON.stringify(s));
    if(s.track&&await $(disc).count())assert.equal(await $('.bgm-bubble-title-text').textContent(),s.track);
    return s;
  };
  let release;
  const gate=new Promise(resolve=>release=resolve);
  state.cover=async(url,route)=>{
    if(url.endsWith('2.svg')){await route.fulfill({status:404});return true;}
    if(url.endsWith('1.svg'))await gate;
  };
  await open();
  await page.emulateMedia({reducedMotion:'no-preference'});
  await $(disc).tap();await $('.bgm-bubble-play').tap();await playing(page);
  await $(disc+'[data-cover=custom]').waitFor();
  await snap('start',{image:'0.svg',playing:true,motion:true,duration:12000,rotation:'running',paused:false});
  await $('.bgm-bubble-play').tap();await until(async()=>(await audioInfo(page)).paused);
  await wait(100);
  const pause=await snap('pause',{paused:true,motion:false,rotation:'paused'});
  await wait(150);assert.equal((await audioInfo(page)).angle,pause.angle);
  await $('.bgm-bubble-next').tap();await until(async()=>(await audioInfo(page)).track==='星光来信');
  await snap('next',{paused:true,playing:false,track:'星光来信'});
  await $('.bgm-bubble-next').tap();await $(disc+'[data-cover=fallback]').waitFor();release();await wait(120);
  await snap('stale',{track:'晚风',image:undefined,cover:'fallback',paused:true});
  await $('.bgm-bubble-next').tap();await $(disc+'[data-cover=custom]').waitFor();
  await page.evaluate(()=>window.blockPlay=true);
  await $('.bgm-bubble-play').tap();await until(async()=>(await audioInfo(page)).blocked);
  await snap('denied',{playing:false,blocked:true});assert.ok(await $('.bgm-bubble-next').isDisabled());
  await page.evaluate(()=>window.blockPlay=false);await $('.bgm-bubble-play').tap();await playing(page);
  await page.evaluate(()=>BgmOutput.setVolume(0));await wait(150);
  await snap('manual-muted',{playing:true,paused:false,motion:true,muted:true,blocked:false});
  await page.emulateMedia({reducedMotion:'reduce'});await wait(100);
  await snap('reduce',{playing:true,motion:false,rotation:'paused'});await shot('reduce');
  await $('.bgm-bubble-close').tap();await $(disc).waitFor({state:'detached'});
  await nav(page,'index');await mounted('index');await $('#bgm-home-entry').tap();
  await $('.bgm-play').tap();await playing(page);await page.keyboard.press('Escape');
  await nav(page,'chat');await mounted('chat');await $(disc).waitFor();
  await snap('reopen',{closed:false,playing:true});
  assert.equal(state.requests.filter(x=>x.startsWith('/api/bgm/catalog')).length,1);
  async function fresh() {
    await page.evaluate(()=>{localStorage.clear();sessionStorage.clear()});
    await open();
  }
  state.songs.length=1;await fresh();await $(disc).tap();
  assert.ok(await $('.bgm-bubble-next').isDisabled());assert.ok(await $('.bgm-bubble-play').isEnabled());
  await snap('single',{track:'桂花小巷'});
  state.songs.length=0;
  const catalog=state.routes['/api/bgm/catalog'];
  state.routes['/api/bgm/catalog']=res=>json(res,null,503,503);
  await fresh();await $(disc).waitFor();
  assert.ok(!['empty','ready'].includes((await snap('unknown',{})).status));
  state.routes['/api/bgm/catalog']=catalog;await fresh();
  await $(disc).waitFor({state:'detached'});await snap('empty',{status:'empty'});
  assert.ok(await $('#btn-feed').isVisible());
};


require('./chat_v2_voice_cases.cjs')({cases,assert,nav,remount,json,wait,until,history,msg,call,token,begin,finish,frames,hide,wake,music,disc,panel,playing,audioInfo,layout,assertLayout,checkPanel,unreadAPI,divider});

async function runScenarios(selected) {
  for (const step of selected.length ? selected : order) await main(step);
}
if(require.main===module) runScenarios(process.argv.slice(2)).catch(e=>{console.error(e);process.exitCode=1;});
