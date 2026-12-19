// Exercise actual AppShell templates, VoiceEntry, Web Audio and transport.
// Only the OS microphone/permissions, network and backend are simulated.
module.exports=({cases,assert,nav,remount,json,wait,until,history,msg,call,token,begin,finish,frames,hide,wake,music,disc,panel,playing,audioInfo,layout,assertLayout,checkPanel,unreadAPI,divider})=>{
const phone='[data-chat-action=call]',homePhone='[data-home-action=quick-voice]',sheet='.voice-confirm-overlay';
const confirm=sheet+' .modal-confirm', hang='.voice-call-hangup', first='.voice-entry-primary', second='.voice-entry-secondary';
const login='#auth-login-modal.is-open', title='#voice-entry-title', desc='.voice-entry-description';
const started=(page,n=1)=>page.waitForFunction(n=>mock.sockets.length>=n,n);
const asUser=(page,id)=>page.waitForFunction(id=>AppShell.router.current.phase==='mounted'&&AppShell.router.current.context.principalId===id,id);
const switchUser=async(page,id)=>{await page.evaluate(value=>AppShell.services.auth.accept(value),token(id));await asUser(page,String(id))};
const signin=async page=>{
  await page.locator('#auth-modal-login-username').fill('tester');
  await page.locator('#auth-modal-login-password').fill('Password123');
  await page.locator('form[data-auth-modal-panel="login"]').evaluate(form=>form.requestSubmit());
  await asUser(page,'1');
};
async function mockVoice(page) {
  await page.addInitScript(()=>{
    window.mock={sockets:[],captures:[],permission:'granted',sent:[],events:[],confirmations:0,logins:0};
    new MutationObserver(records=>{
      for(const r of records)for(const n of r.addedNodes)if(n.matches?.('.voice-confirm-overlay'))mock.confirmations++;
    }).observe(document,{childList:true,subtree:true});
    window.WebSocket=class {
      static OPEN=1;
      constructor(url){this.path=url.pathname;this.readyState=1;mock.sockets.push(this);queueMicrotask(()=>this.onopen?.())}
      send(frame){if(typeof frame==='string')mock.sent.push(JSON.parse(frame).type)}
      close(){if(this.readyState===3)return;this.readyState=3;queueMicrotask(()=>this.onclose?.())}
    };
    navigator.permissions.query=async()=>{mock.events.push('permission');return {state:mock.permission}};
    navigator.mediaDevices.getUserMedia=async()=>{
      mock.events.push('microphone');
      const graph=new AudioContext(),target=graph.createMediaStreamDestination();
      const track=target.stream.getAudioTracks()[0];mock.captures.push(track);
      if(mock.delay)return new Promise(resolve=>mock.grant=()=>resolve(target.stream));
      return target.stream;
    };
    const native=window.fetch;
    window.fetch=function(url,...args){
      if(String(url).endsWith('/api/voice/calls'))mock.events.push('create');
      return native.call(this,url,...args);
    };
  });
}
async function voice(page,state) {
  await mockVoice(page);
  state.creates=[];state.ends=[];state.details=[];state.reconnect=[];
  state.routes['/api/voice/calls']=(res,body,url,req)=>{
    const key=req.headers['idempotency-key'];
    state.creates.push({body,key});
    if(state.create)return state.create(res,body);
    json(res,{call_id:'v'+state.creates.length,call_ticket:'fixture'});
  };
  state.fallback=(p,res,body,url)=>{
    if(!p.startsWith('/api/voice/calls/'))return false;
    const [,id,action]=p.match(/^\/api\/voice\/calls\/([^/]+)\/?(.*)$/);
    if(action==='end'){
      state.ends.push(id);
      if(state.end)state.end(res,id,url);
      else json(res,{call_id:id,status:'ended',cleanup_pending:false});
    } else if(action) {
      state.reconnect.push([id,action]);
      if(state.resume)state.resume(res,id,action);
      else json(res,{call_id:id,call_ticket:'fixture',status:'connected'});
    } else {
      state.details.push(id);
      if(state.detail)state.detail(res,id);
      else json(res,{call_id:id,status:'connected'});
    }
    return true;
  };
}
const counts=page=>page.evaluate(()=>({confirms:mock.confirmations,mics:mock.captures.length,sockets:mock.sockets.length,
  events:mock.events,login:!!document.querySelector('#auth-login-modal.is-open'),path:location.pathname,
  template:!!document.querySelector('[data-app-page] [data-chat-action=call],[data-app-page] [data-home-action=quick-voice]'),
  mounted:!!window.VoiceEntry?.current(),worklet:!!window.VoiceAudioTransport}));
async function dial(page) {
  await page.locator(phone).tap();await page.locator(confirm).tap();
}
const frame=(page,f,i=-1)=>page.evaluate(([f,i])=>mock.sockets.at(i).onmessage({data:JSON.stringify({v:1,type:'state',...f})}),[f,i]);
const connected=async page=>{
  await frame(page,{status:'connected',reconnect_timeout_ms:6000});
  await page.locator('[data-call-state=listening]').waitFor();
};
const waitTitle=(page,head)=>page.waitForFunction(head=>document.querySelector('#voice-entry-title')?.textContent===head,head);
cases.s17=async ({page,app,state,$,open,shot,input,list})=>{
  await music(page,state);await voice(page,state);state.rows=history();
  await open();const initial=await counts(page);assert.equal(initial.path,'/pages/chat.html');
  assert.ok(initial.template&&initial.mounted&&initial.worklet);
  assert.equal(app.requests.some(r=>r.path.endsWith('/js/pages/home.js')),false);
  await $(disc).tap();await $('.bgm-bubble-play').tap();await playing(page);await $(disc).tap();
  await input.fill('我的草稿');await list.evaluate(el=>el.scrollTop=160);
  const offset=await list.evaluate(el=>el.scrollTop);
  await $(phone).tap();await page.waitForFunction(()=>getComputedStyle(document.querySelector('.voice-confirm-overlay')).opacity==='1');await shot('confirm');
  assert.ok((await $(sheet).innerText()).includes('关闭背景音乐'));
  assert.equal(await $(sheet).count(),1);assert.ok(await $(sheet+' .modal-cancel').evaluate(el=>el===document.activeElement));
  await $(sheet+' .modal-cancel').tap();await $(phone).tap();await page.touchscreen.tap(25,80);
  await $(sheet).waitFor({state:'detached'});
  assert.equal(await input.inputValue(),'我的草稿');assert.equal(await list.evaluate(el=>el.scrollTop),offset);
  assert.ok((await audioInfo(page)).playing);assert.equal((await counts(page)).mics,0);assert.equal(state.creates.length,0);
  await $(disc).tap();await $('.bgm-bubble-close').tap();
  await $(phone).tap();assert.ok(!(await $(sheet).innerText()).includes('背景音乐'));
  await switchUser(page,2);assert.equal(await $(sheet).count(),0);assert.equal((await counts(page)).mics,0);
  for(let i=0;i<2;i++)await remount(page);
  await page.setViewportSize({width:320,height:520});
  await input.tap();await $(phone).tap();assert.equal(await $(phone).count(),1);
  await $(confirm).evaluate(btn=>{btn.click();btn.click()});await started(page);
  const c=await counts(page);
  assert.equal(c.mics,1);assert.equal(c.sockets,1);assert.equal(state.creates.length,1);
  state.checks.push({initial,cancel:2,crossAuth:0,chat:c});
  await $(hang).tap();
  // A separate, clean home context without any chat navigation.
  const ctx=await app.browser.newContext({hasTouch:true,viewport:{width:390,height:844},reducedMotion:'reduce'});
  try {
    const home=await ctx.newPage();home.setDefaultTimeout(9000);
    await mockVoice(home);await home.addInitScript(t=>localStorage.setItem('token',t),token(3));
    await home.goto(app.origin+'/pages/index.html');
    await home.locator('#app-entry-direct').tap();
    await home.locator(homePhone).tap();await started(home);
    const h=await counts(home);assert.ok(h.template&&h.mounted&&h.worklet);
    assert.equal(h.mics,1);assert.equal(h.confirms,0);assert.equal(state.creates.length,2);
    for(const {body,key} of state.creates){
      assert.ok(key&&body.device_id&&body.dial_started_at_ms);
      assert.equal(body.source,'home');assert.deepEqual(Object.keys(body).sort(),['browser_supported','device_id','dial_started_at_ms','microphone_granted','source']);
    }
    state.checks.push({home:h,creates:state.creates.length,sources:state.creates.map(c=>c.body.source)});
    await home.locator(hang).tap();
  } finally {await ctx.close()}
  await page.evaluate(()=>{localStorage.clear();sessionStorage.clear();sessionStorage.setItem('testVisitor','1')});
  state.songs=[];await open(null);
  await input.fill('访客草稿');await $(phone).tap();await $(login).waitFor();
  await $('.auth-modal-close').tap();assert.equal(await input.inputValue(),'访客草稿');
  await $(phone).tap();await signin(page);assert.equal((await counts(page)).mics,0);
  assert.equal(await $(sheet).count(),0);assert.equal(state.creates.length,2);
  state.create=res=>json(res,null,401,401);
  await $(phone).tap();assert.ok(!(await $(sheet).innerText()).includes('背景音乐'));
  await $(confirm).tap();await $(login).waitFor();
  assert.ok(!await $('.voice-entry').isVisible());await signin(page);await wait(150);
  assert.equal(state.creates.length,3);
  state.create=res=>res.writeHead(401,{'Content-Type':'application/json'}).end(JSON.stringify({detail:'账号已被禁用'}));
  await dial(page);await waitTitle(page,'暂时无法发起通话');assert.equal(await $(login).count(),0);
  await page.keyboard.press('Escape');
  let late;state.create=res=>{late=()=>json(res,null,401,401)};
  await dial(page);await until(()=>late);await switchUser(page,4);
  state.create=null;await dial(page);await started(page);
  late();await wait(250);
  assert.equal(await $(login).count(),0);assert.ok(await $(hang).isVisible());
  assert.equal(await page.evaluate(()=>AppShell.router.current.context.principalId),'4');
  state.checks.push({visitorAnd401Logins:state.requests.filter(p=>p==='/api/auth/login').length,disabled:true,late401Ignored:true,autoDial:0});
};

cases.s18=async ({page,state,$,open,shot})=>{
  await voice(page,state);await music(page,state);await open();
  const check=async(name,expected,stopped=true)=>{
    const {events}=await counts(page),s=await audioInfo(page);
    assert.deepEqual(events,expected,name+' '+events);assert.equal(s.closed,stopped);assert.equal(s.actual==='playing',!stopped);if(stopped)assert.equal(s.paused,true);
    state.checks.push({name,events,closed:s.closed,paused:s.paused,creates:state.creates.length});
    await page.evaluate(()=>mock.events=[]);
  };
  await $(disc).tap();await $('.bgm-bubble-play').tap();await playing(page);await $(disc).tap();
  await page.evaluate(()=>{
    const service=AppShell.services.audio,acquire=service.acquireCall.bind(service),output=service.output;
    service.acquireCall=id=>{if(!service.callLeases.has(id))mock.events.push('acquire');return acquire(id)};
    service.output={...output,async silenceBarrier(options){
      mock.events.push('barrier');
      if(mock.fail)throw Object.assign(new Error('test'),{code:'BGM_STOP_UNCONFIRMED'});
      const result=await output.silenceBarrier(options);
      if(testAudio.at(-1).paused && testAudio.at(-1).muted)mock.events.push('silent');
      return result;
    }};
    mock.ws=WebSocket;window.WebSocket=undefined;
  });
  await dial(page);await waitTitle(page,'换个浏览器，再和她说话');await check('unsupported',[],false);
  await $(second).tap();
  await page.evaluate(()=>{window.WebSocket=mock.ws;mock.fail=true});
  await dial(page);await waitTitle(page,'暂时无法接通');await wait(300);
  await check('stop unconfirmed',['acquire','permission','barrier']);assert.equal(state.creates.length,0);
  await page.keyboard.press('Escape');
  await page.evaluate(()=>{mock.fail=false;mock.ac=AudioContext;window.AudioContext=class{constructor(){throw Error('test')}}});
  await dial(page);await waitTitle(page,'还听不见你的声音');await check('constructor',['acquire']);
  await page.keyboard.press('Escape');
  await page.evaluate(()=>{window.AudioContext=mock.ac;mock.permission='denied'});
  await dial(page);await waitTitle(page,'还听不见你的声音');
  await $(first).tap();assert.ok(await $('.voice-entry-guide').isVisible());await shot('guide');
  await check('denied',['acquire','permission']);
  await page.evaluate(()=>mock.permission='granted');
  await $(first).tap();await started(page);
  const success=['acquire','permission','barrier','silent','microphone','create'];
  await check('recheck',success);await $(hang).tap();
  await page.evaluate(()=>mock.permission='prompt');
  await dial(page);await waitTitle(page,'打开麦克风，她才能听见你');
  assert.deepEqual((await counts(page)).events,['acquire','permission']);await shot('purpose');
  await $(first).tap();await started(page,2);await check('allow',success);await $(hang).tap();
  for(const how of ['cancel','switch']){
    await page.evaluate(()=>{mock.delay=true;mock.grant=null;mock.permission='granted'});
    await dial(page);await page.waitForFunction(()=>mock.grant);
    if(how==='cancel')await $(second).tap();else await switchUser(page,2);
    await page.evaluate(()=>mock.grant());await page.waitForFunction(()=>mock.captures.at(-1).readyState==='ended');
    await check('late after '+how,success.slice(0,-1));
  }
  assert.equal(state.creates.length,2);
};


const mic='.voice-call-mute',output='.voice-call-output',clock='.voice-call-clock',banner='.voice-crisis-banner';
async function allowOutput(page,allow=true){
  await page.evaluate(allow=>{
    navigator.mediaDevices.selectAudioOutput=allow?async()=>({deviceId:'test',label:'耳机'}):undefined;
    AudioContext.prototype.setSinkId=async function(id){Object.defineProperty(this,'sinkId',{value:id,configurable:true})};
  },allow);
}
cases.s19=async ({page,state,$,open,shot,mounted})=>{
  await voice(page,state);await open(1,'index');
  const help=expires=>({banner:'受控帮助说明',expires_at:new Date(Date.now()+expires).toISOString()});
  let crisis=help(60000);
  state.detail=(res,id)=>json(res,{call_id:id,status:state.ends.includes(id)?'ended':'connected',has_connected:true,duration_seconds:65,crisis});
  await allowOutput(page);
  for(const from of ['home','chat']){
    if(from==='home')await $(homePhone).tap();else await dial(page);
    await started(page,from==='home'?1:2);
    const labels=[];
    for(const [f,label] of [[{status:'deciding'},'正在呼叫林小梦'],[{status:'ringing'},'正在等待她接听'],[{status:'ringing',phase:'connecting'},'正在接通']]){
      await frame(page,f);await page.getByText(label,{exact:true}).waitFor();
      await frame(page,{type:'clock',duration_seconds:55});
      for(const button of [mic,output,clock])assert.ok(!await $(button).isVisible());
      assert.equal(await $(hang).innerText(),'取消');labels.push(label);
    }
    state.checks.push({from,labels,preClock:false});await shot('ring-'+from);
    if(from==='home'){await $(hang).tap();await nav(page,'chat');await mounted('chat')}
  }
  await connected(page);await $(banner).waitFor();assert.equal(await $(clock).innerText(),'00:00');
  const control=async(label,canMute,canOutput,hasHelp)=>{
    const v=[await $(mic).isEnabled(),await $(output).isEnabled(),await $(banner).isVisible()];
    assert.deepEqual(v,[canMute,canOutput,hasHelp],label);
    assert.ok(await $(clock).isVisible()&&await $(hang).isEnabled());state.checks.push({label,controls:v});
  };
  await frame(page,{type:'clock',duration_seconds:65});await frame(page,{status:'connected'});
  await control('connected',true,true,true);assert.equal(await $(clock).innerText(),'01:05');
  await $(mic).tap();assert.equal(await page.evaluate(()=>mock.captures.at(-1).enabled),false);
  await $(mic).tap();assert.equal(await page.evaluate(()=>mock.captures.at(-1).enabled),true);
  await $(output).tap();assert.equal(await $(output).innerText(),'耳机');
  await frame(page,{type:'provider_event',metadata:{kind:'asr_final'},data:{text:'不要展示这段转写'}});
  await $('.voice-entry[data-call-state=thinking]').waitFor();
  await frame(page,{type:'audio',pcm_base64:Buffer.alloc(96000).toString('base64'),metadata:{reply_id:'r'}});
  await $('.voice-entry[data-call-state=speaking]').waitFor();
  assert.ok(!(await $('.voice-entry').innerText()).includes('不要展示这段转写'));await shot('speaking');
  await frame(page,{type:'stop_playback',metadata:{reply_id:'r'}});
  await $('.voice-entry[data-call-state=listening]').waitFor();
  await page.evaluate(()=>{const t=mock.captures.at(-1);t.stop();t.dispatchEvent(new Event('ended'))});
  await control('lost mic',false,true,true);
  await $(hang).tap();await stateEnd(page,state);
  await allowOutput(page,false);await dial(page);await started(page,3);await connected(page);await $(banner).waitFor();
  await control('no device chooser',true,false,true);assert.equal(await $(output).innerText(),'设备控制');
  await $(hang).tap();await stateEnd(page,state);
  await allowOutput(page);crisis=help(-1000);
  await dial(page);await started(page,4);await connected(page);await until(()=>state.details.includes('v4'));await wait(100);
  await control('expired',true,true,false);
  const refresh=()=>frame(page,{type:'crisis_detected',call_id:'v4'});
  crisis=help(1200);await refresh();await $(banner).waitFor();await $(banner).waitFor({state:'hidden'});
  await control('elapsed',true,true,false);
  crisis=help(60000);await refresh();await $(banner).waitFor();crisis=null;await refresh();await $(banner).waitFor({state:'hidden'});
  await control('absent',true,true,false);await shot('listening');
  let late;
  state.detail=res=>{late=()=>json(res,null,401,401)};
  await refresh();await until(()=>late);
  state.detail=(res,key)=>json(res,result(key));await $(hang).tap();await stateEnd(page,state);
  await dial(page);await started(page,5);late();await wait(160);
  assert.ok(await $(hang).isVisible());assert.equal(await $(login).count(),0);
  assert.equal(await page.evaluate(()=>AppShell.router.current.context.principalId),'1');
  state.checks.push({lateHelp401:'ignored',newCallActive:true});
};
async function stateEnd(page,state) {
  // GET after /end represents a verified end, not the earlier connected GET.
  await waitTitle(page,'通话已结束');await page.keyboard.press('Escape');
}


const disconnect=page=>page.evaluate(()=>mock.sockets.at(-1).close());
const result=(id,extra={})=>({call_id:id,status:'ended',has_connected:true,duration_seconds:71,show_end_page:true,end_message:'晚安，明天见。',...extra});
cases.s20=async ({page,state,$,open,shot,mounted})=>{
  await voice(page,state);await open();
  state.detail=(res,id)=>json(res,state.ends.includes(id)?result(id):{call_id:id,status:'connected'});
  const start=async n=>{await dial(page);await started(page,n);await connected(page);await frame(page,{type:'clock',duration_seconds:70})};
  await start(1);
  let resume;
  state.resume=(res,id)=>{resume=()=>json(res,{call_id:id,call_ticket:'reconnect'})};
  await disconnect(page);await until(()=>resume);await $('.voice-entry[data-call-state=reconnecting]').waitFor();
  assert.ok(await $(hang).isEnabled());assert.equal(await $(clock).innerText(),'01:10');await shot('reconnecting');
  resume();await started(page,2);await connected(page);assert.equal(await $(clock).innerText(),'01:10');
  await frame(page,{type:'clock',duration_seconds:71});assert.equal(await $(clock).innerText(),'01:11');
  const paths=await page.evaluate(()=>mock.sockets.map(s=>s.path));
  assert.deepEqual(paths,['/api/voice/calls/v1/stream','/api/voice/calls/v1/reconnect-stream']);
  let finishEnd;state.end=(res,id)=>{finishEnd=()=>json(res,{call_id:id,cleanup_pending:false})};
  await $(hang).evaluate(b=>{b.click();b.click()});await until(()=>!!finishEnd);
  assert.equal(await $('.modal-overlay').count(),0);assert.ok(await $(hang).isDisabled());await shot('ending');
  await page.evaluate(()=>AppShell.services.voice.verifyAll());
  assert.deepEqual(state.ends,['v1']);finishEnd();await stateEnd(page,state);
  state.end=null;await start(3);resume=null;
  await disconnect(page);await until(()=>resume);await $(hang).tap();await stateEnd(page,state);
  resume();await wait(100);assert.equal((await counts(page)).sockets,3);assert.deepEqual(state.ends,['v1','v2']);
  await start(4);
  for(const stay of [true,false]){
    await page.evaluate(()=>{void AppShell.router.navigate('/pages/feed.html')});
    const btn=page.getByRole('button',{name:stay?'继续通话':'结束并离开',exact:true});
    await btn.waitFor();if(stay){await wait(240);await shot('leave')}
    await btn.tap();
    if(stay){
      await wait(200);assert.equal(new URL(page.url()).pathname,'/pages/chat.html');
      assert.equal(await page.evaluate(()=>mock.sockets.at(-1).readyState),1);assert.equal(state.ends.length,2);
    }
  }
  await mounted('feed');await until(()=>state.ends.includes('v3'));await wait(200);
  assert.equal(await $('.voice-entry').count(),0);
  assert.ok(await page.evaluate(()=>mock.captures.every(t=>t.readyState==='ended')));
  assert.deepEqual(state.ends,['v1','v2','v3']);
  state.checks.push({paths,clock:[70,70,71],reconnect:state.reconnect,ends:state.ends,leave:['chat','feed'],duplicateEnd:0});
};


const visibleButtons=page=>page.locator('.voice-entry-actions button:visible').allInnerTexts();
const denied=[
  ['K03','user_banned','当前账号暂时无法使用语音通话'],
  ['K04','not_allowlisted','这项功能还在逐步准备中'],
  ['K04','disabled','这项功能还在逐步准备中'],
  ['K05','user_busy','请先结束原来的通话'],
  ['L01','dial_cooldown','上一通刚结束'],
  ['L02','capacity_full','请稍后再试'],
  ['L03','soft_stop','暂时休息'],
  ['L04','maintenance','正在维护'],
  ['M01','provider_unavailable','通话服务暂时不可用'],
  ['M02','crisis_config_unavailable','通话服务正在准备中'],
  ['M03','other','请稍后再试，或先回聊天找她']
];
const reject=(state,reason)=>state.create=res=>json(res,{block_reason:reason},409,409);
const enter=async(page,from)=>from==='chat'?dial(page):page.locator(homePhone).tap();
const waitText=(page,part)=>page.waitForFunction(part=>document.querySelector('.voice-entry:not([hidden]) .voice-entry-description')?.innerText.includes(part),part);
cases.s21=async ({page,state,$,open,shot,mounted})=>{
  await voice(page,state);await open(1,'index');
  for(const from of ['home','chat']){
    reject(state,'quota_empty');
    for(const choice of [second,first]){
      const n=state.creates.length;await enter(page,from);await waitTitle(page,'今天先聊到这里');
      const buttons=await visibleButtons(page);
      assert.deepEqual(buttons,['回聊天找她','稍后再说']);if(from==='chat')await shot('quota');
      await $(choice).tap();await wait(100);assert.equal(state.creates.length,n+1);
      state.checks.push({from,id:'K02',buttons,choice,extraCreate:0});
      if(choice===second)assert.equal(new URL(page.url()).pathname,'/pages/'+(from==='chat'?'chat':'index')+'.html');
    }
    if(from==='home')await mounted('chat');
  }
  await remount(page);
  await page.evaluate(()=>{mock.ws=WebSocket;window.WebSocket=undefined});
  await dial(page);await waitTitle(page,'换个浏览器，再和她说话');
  assert.deepEqual(await visibleButtons(page),['回聊天找她','暂时不用']);
  await $(second).tap();await page.evaluate(()=>window.WebSocket=mock.ws);
  state.checks.push({id:'K01',redial:false});
  for(const [id,reason,copy] of denied){
    const n=state.creates.length;reject(state,reason);await dial(page);await waitText(page,copy);
    const buttons=await visibleButtons(page);assert.deepEqual(buttons.slice(0,2),['稍后重试','回聊天找她']);
    assert.ok(!(await $('.voice-entry').innerText()).includes(reason));
    await $(first).tap();await until(()=>state.creates.length>=n+2);await waitText(page,copy);
    assert.equal(state.creates.length,n+2);assert.notEqual(state.creates[n].key,state.creates[n+1].key);
    assert.equal((await counts(page)).sockets,0);
    state.checks.push({id,reason,copy,buttons,rechecks:1,sockets:0});await page.keyboard.press('Escape');
  }
};


const recheck=page=>page.locator('.voice-entry-primary:enabled').filter({hasText:'重新检查'}).waitFor();
const twice=el=>el.evaluate(btn=>{btn.click();btn.click()});
const rec=state=>({create:state.creates.length,get:state.details.length,end:state.ends.length});
const delta=(before,state)=>Object.fromEntries(Object.entries(rec(state)).map(([k,v])=>[k,v-before[k]]));
async function unknown({state,page,$},from,kind) {
  const start=rec(state),n=(await counts(page)).sockets+1;
  state.end=null;state.create=null;state.resume=null;state.detail=null;
  const id='v'+(start.create+1);
  if(kind==='L05')state.create=res=>json(res,null,503,503);
  if(kind==='M04')state.create=res=>json(res,{call_id:id});
  await enter(page,from);
  if(!['L05','M04'].includes(kind))await started(page,n);
  if(kind==='O04'){
    await frame(page,{status:'connected',reconnect_timeout_ms:1});await $('.is-in-call').waitFor();
    state.resume=res=>json(res,null,503,503);
    await disconnect(page);await waitTitle(page,'连接已中断');
    assert.deepEqual(await visibleButtons(page),['回聊天找她','暂时不用']);
  }
  if(kind==='J05'){
    state.detail=res=>json(res,null,503,503);await frame(page,{status:'ended'});
  }
  if(kind==='hang'){
    await connected(page);await until(()=>state.details.includes(id));
    state.end=res=>json(res,null,503,503);await $(hang).tap();
  }
  if(kind!=='O04')await recheck(page);
  const before=delta(start,state);
  assert.equal(before.create,1);assert.equal(before.end,kind==='hang'?1:0,kind);
  assert.equal(await $('.voice-call-row').count(),0);
  return {before,id,buttons:await visibleButtons(page)};
}
async function exerciseChecks(ctx,from){
  const {state,page,$}=ctx;
  for(const kind of ['L05','M04','J05','hang']){
    const {id,before,buttons}=await unknown(ctx,from,kind);
    let release;
    state.detail=(res,id)=>{release=()=>json(res,result(id))};
    if(kind==='L05'){
      state.create=res=>{release=()=>json(res,{call_id:id,call_ticket:'fixture'})};
    }
    if(kind==='hang'){
      state.end=res=>{release=()=>json(res,{call_id:id,cleanup_pending:false})};
      state.detail=res=>json(res,result(id));
    }
    const countsBefore=rec(state),sockets=(await counts(page)).sockets;
    await twice($(first));await until(()=>!!release);
    if(kind!=='L05')assert.ok(await $(first).isDisabled());
    await wait(60);release();
    if(kind==='L05'){
      await started(page,sockets+1);
      assert.deepEqual(state.creates.at(-1),state.creates.at(-2));
    }else await waitTitle(page,'通话已结束');
    const after=delta(countsBefore,state);
    assert.deepEqual(after,{create:kind==='L05'?1:0,get:kind==='L05'?0:1,end:kind==='hang'?1:0});
    assert.equal(new URL(page.url()).pathname,from==='chat'?'/pages/chat.html':'/pages/index.html');
    assert.ok(state.details.slice(countsBefore.get).every(value=>value===id));
    assert.ok(state.ends.slice(countsBefore.end).every(value=>value===id));
    state.checks.push({kind,from,id,buttons,before,after});
    if(kind==='L05')await $(hang).tap();else await page.keyboard.press('Escape');
  }
}
cases.s22=async ctx=>{
  const {state,page,$,open,shot}=ctx;
  await voice(page,state);await open();await exerciseChecks(ctx,'chat');
  const interrupted=await unknown(ctx,'chat','O04');await shot('unknown');
  const last=rec(state);await $(second).tap();await wait(600);assert.deepEqual(rec(state),last);
  state.checks.push({kind:'O04',...interrupted,after:delta(last,state)});
  for(const reason of ['idempotency_window_expired','IDEMPOTENCY_KEY_REUSED','idempotency_record_incomplete']){
    await unknown(ctx,'chat','L05');reject(state,reason);await $(first).tap();
    await waitTitle(page,'上次通话结果未核实');
    assert.deepEqual(state.creates.at(-1),state.creates.at(-2));const n=state.creates.length;
    await $(first).tap();await wait(100);assert.equal(state.creates.length,n);
    state.checks.push({reason,sameRequest:true,automatic:0});
  }
  await unknown(ctx,'chat','L05');const n=state.creates.length;
  await page.evaluate(()=>{mock.now=Date.now;Date.now=()=>mock.now()+86400001});
  await $(first).tap();await waitTitle(page,'上次通话结果未核实');assert.equal(state.creates.length,n);
  await page.evaluate(()=>Date.now=mock.now);
  state.checks.push({expired24h:true,replays:0});
};


const anchor=page=>page.locator('#chat-messages').evaluate(list=>{
  const top=list.getBoundingClientRect().top;
  const el=[...list.querySelectorAll('.msg-row')].find(e=>e.getBoundingClientRect().bottom>top);
  return [el?.dataset.messageId,el?.getBoundingClientRect().top-top,list.scrollTop];
});
async function sendResult(ctx,from,kind){
  const {state,page,$}=ctx;
  state.create=null;state.detail=null;state.end=null;state.resume=null;
  const socket=(await counts(page)).sockets+1;
  await enter(page,from);await started(page,socket);
  const id='v'+state.creates.length;
  if(kind==='internal'){
    state.detail=(res,key)=>json(res,{call_id:key,status:state.ends.includes(id)?'cancelled':'ringing',has_connected:false});
    await disconnect(page);await waitText(page,'通话连接未能建立');assert.equal(state.ends.at(-1),id);
    return;
  }
  if(['ended','hidden'].includes(kind))await connected(page);
  const status=kind==='hidden'?'ended':kind;
  state.detail=(res,key)=>json(res,result(key,{status,has_connected:status==='ended',show_end_page:kind!=='hidden'}));
  await frame(page,{status});
  if(kind==='cancelled'||kind==='hidden'){await $('.voice-entry').waitFor({state:'hidden'});return}
  const head={ended:'通话已结束',failed:'暂时无法接通',missed:'她这次没有接听'}[kind];
  await waitTitle(page,head);
  assert.equal(await $(desc).innerText(),'晚安，明天见。');
  assert.equal(await $(clock).isVisible(),kind==='ended');
  if(kind==='ended')assert.equal(await $(clock).innerText(),'01:11');
  if(kind==='missed')assert.ok(!(await visibleButtons(page)).includes('重新尝试'));
  if(kind==='failed')assert.equal(await $(first).innerText(),'重新尝试');
}
cases.s23=async ctx=>{
  const {page,state,$,open,mounted,input,list,shot}=ctx;
  state.rows=history();await voice(page,state);await open();
  await page.evaluate(()=>{
    mock.nav=[];const router=AppShell.router,navigate=router.navigate.bind(router);
    router.navigate=(path,...args)=>{mock.nav.push(path);return navigate(path,...args)};
  });
  const countNav=()=>page.evaluate(()=>mock.nav.length);
  const casesToTry=['ended','missed','failed','internal','hidden','cancelled','K01','K02',...denied,'L05','M04','J05','O04','hang'];
  for(const from of ['chat','home']){
    if(from==='home'){
      await nav(page,'index');await mounted('index');
      await exerciseChecks(ctx,from);
    }
    for(const spec of casesToTry){
      const kind=Array.isArray(spec)?spec[0]:spec;
      const route=from==='home'?'index':'chat';
      if(new URL(page.url()).pathname!=='/pages/'+route+'.html'){await nav(page,route);await mounted(route)}
      if(from==='chat'){
        await input.fill('未发出的草稿');await list.evaluate(el=>el.scrollTop=233);
        await page.evaluate(()=>{mock.list=document.getElementById('chat-messages')});
      }
      const a=from==='chat'?await anchor(page):null;
      const n=await countNav();state.create=null;state.detail=null;state.end=null;
      if(kind==='K01'){
        await page.evaluate(()=>{mock.ws=WebSocket;window.WebSocket=undefined});
        await enter(page,from);await waitTitle(page,'换个浏览器，再和她说话');
        await page.evaluate(()=>window.WebSocket=mock.ws);
      }else if(kind==='K02'||Array.isArray(spec)){
        reject(state,kind==='K02'?'quota_empty':spec[1]);await enter(page,from);
        if(kind==='K02')await waitTitle(page,'今天先聊到这里');else await waitText(page,spec[2]);
        if(kind==='L01'){
          const old=rec(state);await $(first).tap();await waitText(page,spec[2]);
          assert.deepEqual(delta(old,state),{create:1,get:0,end:0});
        }
      }else if(['L05','M04','J05','O04','hang'].includes(kind)){
        await unknown(ctx,from,kind);
      }else await sendResult(ctx,from,kind);
      assert.equal(await countNav(),n,kind);
      const buttons=await visibleButtons(page),before=rec(state);
      const dismissed=kind==='hidden'||kind==='cancelled';
      if(!dismissed){
        if(from==='chat')assert.ok(!buttons.includes('回到首页'));
        if(kind==='ended')await shot('result-'+from);
        const back=page.getByRole('button',{name:/^(返回聊天|回聊天找她)$/});
        await twice(back);
      }
      const navigated=from==='home'&&!dismissed;
      if(navigated)await mounted('chat');
      await $('.voice-entry').waitFor({state:'hidden'});
      const visits=await countNav()-n;
      assert.equal(visits,navigated?1:0,kind);assert.deepEqual(delta(before,state),{create:0,get:0,end:0},kind);
      if(from==='chat'){
        assert.equal(await input.inputValue(),'未发出的草稿');
        assert.deepEqual(await anchor(page),a,kind);
        assert.ok(await page.evaluate(()=>mock.list===document.getElementById('chat-messages')));
        assert.equal(await page.evaluate(()=>document.activeElement.dataset.chatAction),'call');
      }
      state.checks.push({from,kind,buttons,visits,requests:delta(before,state),anchor:a});
    }
  }
  await nav(page,'index');await mounted('index');await sendResult(ctx,'home','ended');
  await $('.voice-entry-home').tap();assert.equal(new URL(page.url()).pathname,'/pages/index.html');
  for(const from of ['home','chat']){
    if(from==='chat'){await nav(page,'chat');await mounted('chat')}
    await unknown(ctx,from,'O04');const n=await countNav(),before=rec(state);await $(second).tap();
    assert.equal(await countNav(),n);assert.deepEqual(delta(before,state),{create:0,get:0,end:0});
  }
  await $(phone).tap();await $(sheet).waitFor();state.checks.push({sourceAlternation:true,redialReady:true});
};


function holdReads(state,rows){
  const reads=[];
  for(const row of rows){
    state.routes['/api/chat/messages/'+row.source+'/'+row.id+'/read']=res=>{
      reads.push({key:row.source+':'+row.id,at:Date.now(),ack(ok=true){
        if(ok)row.is_read=true;
        json(res,{},ok?0:503,ok?200:503);
      }});
    };
  }
  return reads;
}
const dots=page=>page.locator('.msg-row[data-chat-unread="1"]').evaluateAll(rows=>rows.map(r=>r.dataset.messageSource+':'+r.dataset.messageId));
cases.s24=async ({page,state,$,open,shot,input,list})=>{
  await voice(page,state);await music(page,state);unreadAPI(state);
  const row=(seq,source,id,text)=>msg(id,source,text,{is_read:false,sort_seq:String(seq)});
  const a=row(1,'agent',1,'你路上还好吗？'),b=row(2,'assistant',1,'这是第二条。'),c=row(3,'assistant',3,'沿河走了很久，天快黑了，'.repeat(6));
  state.rows=[a,b,c];const reads=holdReads(state,state.rows);
  const snapshot=async(label,keys)=>{
    await until(async()=>JSON.stringify(await dots(page))===JSON.stringify(keys));
    await until(async()=>keys.length?await $('#tip-content').innerText()==='有 '+keys.length+' 条新消息':await $('#agent-tip').evaluate(el=>el.classList.contains('hidden')));
    const line=(await divider(page)).map(([s,id])=>s+':'+id);
    assert.deepEqual(line,keys.slice(0,1));
    state.checks.push({label,dots:keys,line,count:keys.length,reads:reads.map(r=>r.key)});
  };
  await open();await $(phone).tap();
  await wait(740);assert.equal(reads.length,0);await shot('masked');
  await $(confirm).tap();await started(page);await connected(page);await wait(740);
  assert.equal(reads.length,0);await snapshot('call',['agent:1','assistant:1','assistant:3']);
  b.is_read=true;await wake(page);await snapshot('cross-middle',['agent:1','assistant:3']);
  await frame(page,{status:'cancelled'});await $('.voice-entry').waitFor({state:'hidden'});
  await input.focus();await wait(310);await $(phone).tap();await wait(420);assert.equal(reads.length,0);
  const t=Date.now();await $(sheet+' .modal-cancel').tap();await wait(460);assert.equal(reads.length,0);
  await until(()=>reads.length===2);
  const elapsed=reads.map(r=>r.at-t);assert.ok(elapsed.every(x=>x>=650&&x<1700),String(elapsed));
  await snapshot('before-ack',['agent:1','assistant:3']);
  reads.find(r=>r.key==='agent:1').ack(false);reads.find(r=>r.key==='assistant:3').ack(false);
  await wait(120);await snapshot('failed',['agent:1','assistant:3']);
  await wake(page);await until(()=>reads.length===4);
  reads.slice(2).find(r=>r.key==='agent:1').ack();await snapshot('local-first',['assistant:3']);
  reads.slice(2).find(r=>r.key==='assistant:3').ack();await snapshot('local-all',[]);
  state.checks.push({elapsed,backgroundReceipts:0,interrupted:0});
  const group=[row(4,'agent',4,'新一批第一条'),row(5,'assistant',5,'新一批第二条'),row(6,'agent',6,'新一批第三条')];
  state.rows.push(...group);const pending=holdReads(state,group);
  await $(phone).tap();await wake(page);
  await snapshot('before-cross',['agent:4','assistant:5','agent:6']);
  group[0].is_read=true;await wake(page);await snapshot('next-cross',['assistant:5','agent:6']);
  group[1].is_read=true;group[2].is_read=true;await wake(page);await snapshot('all-cross',[]);assert.equal(pending.length,0);
  await $(sheet+' .modal-cancel').tap();
  const d=row(7,'assistant',7,'新问题');state.rows.push(d);const immediate=holdReads(state,[d]);
  await wake(page);await $('[data-sort-seq="7"]').waitFor();await input.focus();await wait(90);
  assert.equal(immediate.length,0);const start=Date.now();await input.fill('正在输入');
  await until(()=>immediate.length===1);assert.ok(immediate[0].at-start<500);immediate[0].ack();
  state.checks.push({focusedOnly:0,typeMs:immediate[0].at-start});
  await page.evaluate(()=>AppShell.services.voice.verifyAll());
  await nav(page,'index');await $('#bgm-home-entry').tap();await $('.bgm-play').tap();await playing(page);
  await page.keyboard.press('Escape');await nav(page,'chat');await input.waitFor();
  await $('[data-sort-seq="7"]').waitFor();
  // Same printed text partially covered by the actual music panel.
  const p=row(8,'assistant',8,'听到的旋律像晚风吹过。');
  state.rows.push(p,...history().map((m,i)=>({...m,id:i+10,sort_seq:String(i+10)})));
  const masked=holdReads(state,[p]);await wake(page);
  const target=$('[data-sort-seq="8"] .msg-content');await target.waitFor();
  await target.evaluate(e=>{const list=document.getElementById('chat-messages');list.scrollTop+=e.getBoundingClientRect().top-129});
  await wait(80);await $(disc).tap();await $(panel).waitFor();await wait(780);
  assert.equal(masked.length,0);await shot('music');
  await $(disc).tap();await until(()=>masked.length===1);masked[0].ack();
  await until(async()=>(await dots(page)).length===0);
  state.checks.push({musicMasked:0,afterReveal:1});
  const long=row(30,'assistant',30,'我沿着这条小路走呀走，走了很久。'.repeat(5));
  state.rows.push(long);const lines=holdReads(state,[long]);await wake(page);
  const longText=$('[data-sort-seq="30"] .msg-content');await longText.waitFor();
  await longText.evaluate(el=>{
    const list=document.getElementById('chat-messages');
    const bottom=document.querySelector('.input-area').getBoundingClientRect().top;
    list.scrollTop+=el.getBoundingClientRect().top-bottom+30;
  });
  await wait(765);assert.equal(lines.length,0);
  await list.evaluate(el=>el.scrollTop+=26);
  const reveal=Date.now();await until(()=>lines.length===1);lines[0].ack();
  assert.ok(lines[0].at-reveal>=635);
  state.checks.push({oneLineMs:765,oneLineReads:0,twoLineMs:lines[0].at-reveal});
};


const timelineIds=page=>page.locator('#chat-messages .msg-row').evaluateAll(rr=>rr.map(e=>e.dataset.messageSource?e.dataset.messageSource+':'+e.dataset.messageId:'stream'));
const expectedIds=rows=>rows.map(x=>x.source+':'+(x.source==='call'?x.call_id:x.id));
cases.s25=async ({state,page,$,open,shot,list,input,send,mounted})=>{
  await voice(page,state);state.rows=history();
  let releaseHistory,hold=true,oldReply,holdNext=false,fail=false,duplicate=false,part=false;
  const timeline=[],countsBefore=()=>state.requests.filter(p=>p==='/api/chat/unread').length;
  const t0=Date.now(),mark=()=>Date.now()-t0;
  const getRows=()=>timeline.filter(t=>t.type==='after').length;
  const cards=()=>$('.voice-call-row').count();
  const item=(seq,id,opts={})=>call(seq,{call_id:id,...opts});
  state.routes['/api/chat/timeline']=(res,b,url)=>{
    const after=url.searchParams.get('after'),pending=url.searchParams.has('pending_reload');
    const type=pending?'summary':after?'after':'initial';
    timeline.push({type,after,ms:mark()});
    const rows=state.rows.filter(r=>!after||Number(r.sort_seq)>Number(after));
    if(!after&&hold){hold=false;releaseHistory=()=>json(res,{items:rows,has_more:false});return}
    if(holdNext&&!pending){holdNext=false;oldReply=(items=[])=>json(res,{items,has_more:false});return}
    if(fail){fail=false;return json(res,null,503,503)}
    if(duplicate&&after&&!pending)return json(res,{items:[...state.rows,state.rows.at(-1)],has_more:false});
    if(part&&!pending){part=false;return json(res,{items:rows.slice(0,1),has_more:true})}
    return json(res,{items:rows,has_more:false});
  };
  const callNow=async()=>{
    const n=(await counts(page)).sockets+1;
    state.create=null;state.end=null;state.detail=null;
    await dial(page);await started(page,n);
    return 'v'+state.creates.length;
  };
  const terminal=async(id,status='ended',opt={})=>{
    const start=getRows(),unread=countsBefore(),ms=mark();
    if(!opt.detail)state.detail=(res,key)=>json(res,result(key,{status,has_connected:status==='ended',show_end_page:!opt.hidden}));
    await frame(page,{status,call_id:id});await frame(page,{status,call_id:id});
    if(opt.detail)await recheck(page);
    else if(opt.hidden||status==='cancelled')await $('.voice-entry').waitFor({state:'hidden'});
    else await waitTitle(page,{ended:'通话已结束',missed:'她这次没有接听',failed:'暂时无法接通'}[status]);
    await wait(90);
    state.checks.push({id,status,ms,after:getRows()-start,unread:countsBefore()-unread});
    return getRows()-start;
  };
  const dismiss=async()=>{const n=getRows();await page.keyboard.press('Escape');await wait(60);assert.equal(getRows(),n)};
  await open();await until(()=>releaseHistory);
  let id=await callNow();state.rows.push(item(21,id,{call_status:'missed',duration_seconds:0}));
  assert.equal(await terminal(id,'missed'),0);assert.equal(await cards(),0);
  releaseHistory();await $('[data-call-id=v1]').waitFor();assert.equal(getRows(),1);await dismiss();
  await list.evaluate(el=>el.scrollTop=el.scrollHeight);
  id=await callNow();
  const pageRow=msg(22,'user','另一端的新消息');
  const pending=item(23,id,{summary_status:'pending',call_summary:null});
  state.rows.push(pageRow,pending);part=true;
  state.detail=(res,key)=>json(res,null,503,503);
  assert.equal(await terminal(id,'ended',{detail:true}),2);
  await $('[data-call-id=v2]').waitFor();assert.equal(await cards(),2);
  assert.ok(await list.evaluate(el=>ChatUnreadView.atBottom(el)));
  assert.equal(await $('[data-call-id=v2] .voice-call-summary').innerText(),'摘要整理中');
  const when=timeline.at(-1).ms;state.detail=(res,key)=>json(res,result(key));
  await $(first).tap();await waitTitle(page,'通话已结束');assert.equal(getRows(),3);await dismiss();
  Object.assign(pending,{summary_status:'ready',call_summary:'整理完成的摘要'});
  await $('[data-call-id=v2] button').waitFor();
  const summary=timeline.filter(x=>x.type==='summary');
  assert.equal(summary.length,1);assert.ok(summary[0].ms-when>=2950);
  state.checks.push({v2SummaryMs:summary[0].ms-when,trigger:1,pages:2});await shot('cards');
  id=await callNow();holdNext=true;await wake(page);await until(()=>oldReply);
  state.rows.push(item(24,id));const count=getRows();
  assert.equal(await terminal(id,'ended',{hidden:true}),0);oldReply();oldReply=null;
  await $('[data-call-id=v3]').waitFor();assert.equal(getRows(),count+1);
  id=await callNow();assert.equal(await terminal(id,'cancelled'),0);
  id=await callNow();assert.equal(await terminal(id,'failed'),0);await dismiss();
  id=await callNow();assert.equal(await terminal(id,'ended'),1);await dismiss();assert.equal(await cards(),3);
  state.rows.push(item(25,id));await wake(page);await $('[data-call-id=v6]').waitFor();
  id=await callNow();fail=true;assert.equal(await terminal(id,'missed'),1);await dismiss();assert.equal(await cards(),4);
  id=await callNow();
  await page.evaluate(()=>Object.defineProperty(navigator,'onLine',{value:false,configurable:true}));
  assert.equal(await terminal(id),0);await dismiss();assert.equal(await cards(),4);
  await page.evaluate(()=>delete navigator.onLine);
  id=await callNow();await connected(page);await until(()=>state.details.includes(id));
  const preEnd=getRows();state.detail=res=>json(res,null,503,503);
  await $(hang).tap();await recheck(page);assert.equal(getRows(),preEnd);
  state.rows.push(item(26,id));state.detail=(res,key)=>json(res,result(key));
  await $(first).tap();await waitTitle(page,'通话已结束');await $('[data-call-id=v9]').waitFor();
  assert.equal(getRows(),preEnd+1);await dismiss();
  state.checks.push({id,endCleanupOnly:0,verifiedGet:1});
  // In-flight reply and multi-source IDs stay distinct while the user reads older messages.
  let stream;
  state.routes['/api/chat/send']=(res,body)=>{
    begin(res,body,27);state.rows.push(msg(27,'user',body.content));stream=res;
    frames(res,{type:'delta',message_index:0,content:'路过'});
  };
  await input.fill('边聊天边通话');await send.click();await page.getByText('路过',{exact:true}).waitFor();
  await list.evaluate(el=>el.scrollTop=270);await wait(80);const before=await anchor(page);
  id=await callNow();
  const agent=msg(2,'agent','新来的同号消息',{sort_seq:'28',is_read:false});
  state.rows.push(agent,item(29,id));duplicate=true;
  const beforeRead=state.requests.filter(x=>x.endsWith('/read')).length;
  assert.equal(await terminal(id),1);
  await $('[data-call-id=v10]').waitFor();
  frames(stream,{type:'delta',message_index:0,content:'那家花店'});await page.getByText('路过那家花店',{exact:true}).waitFor();
  await wait(680);assert.deepEqual(await anchor(page),before);
  assert.equal(state.requests.filter(x=>x.endsWith('/read')).length,beforeRead);
  const during=await timelineIds(page);
  assert.deepEqual(during.filter(x=>x!=='stream'),expectedIds(state.rows));
  assert.equal(during.filter(x=>x==='stream').length,1);
  const replies=[msg(30,'assistant','路过那家花店。')];state.rows.push(...replies);
  finish(stream,27,replies);await $('[data-message-id="30"]').waitFor();
  await until(async()=>!await $('[data-ai-in-flight]').count());
  await wake(page);await wait(220);
  const merged=await timelineIds(page);
  assert.deepEqual(merged,expectedIds(state.rows));assert.deepEqual(await anchor(page),before);
  assert.equal(await cards(),6);
  state.checks.push({before,after:await anchor(page),during,merged,readsWhileCovered:0});duplicate=false;
  await dismiss();
  assert.equal(timeline.filter(q=>q.type==='initial').length,1);
  assert.equal(timeline.filter(q=>q.type==='summary').length,1);
  id=await callNow();holdNext=true;await terminal(id);await until(()=>oldReply);
  const stale=oldReply;state.rows=[msg(80,'user','新账号')];await switchUser(page,2);
  await $('[data-message-id="80"]').waitFor();stale([item(31,id),msg(32,'assistant','旧身份消息')]);await wait(100);
  assert.deepEqual(await timelineIds(page),['user:80']);
  await nav(page,'index');await mounted('index');const h=getRows();
  await sendResult({page,state,$},'home','ended');await wait(150);assert.equal(getRows(),h);
  await $(first).tap();await mounted('chat');await $('[data-message-id="80"]').waitFor();
  state.checks.push({staleRows:0,homeTerminal:0,homeLoad:true,timeline});
};


cases.s26=async ({state,page,$,open,shot,list,input,send,mounted})=>{
  await voice(page,state);await music(page,state);unreadAPI(state);
  state.rows=history();state.rows[0]=msg(1,'agent','给你留了一句话',{is_read:false});
  state.rows.push(call(21),msg(22,'assistant','然后呢？'),msg(23,'user','我刚进门，正准备给你发消息。'));
  state.badge={unread_reply_count:98,new_post_count:4};
  state.routes['/api/chat/send']=(res,body)=>{
    const id=state.rows.length+1;begin(res,body,id);
    const m=msg(id+1,'assistant','那就先坐下歇会儿吧。');
    state.rows.push(msg(id,'user',body.content),m);finish(res,id,[m],{leveled_up:true,new_level_name:'好朋友'});
  };
  const viewport=async(width,height,keyboard=0)=>{
    await page.setViewportSize({width,height});
    await page.evaluate(keyboard=>{
      if(keyboard)Object.defineProperty(visualViewport,'height',{configurable:true,value:innerHeight-keyboard});
      else delete visualViewport.height;
      visualViewport.dispatchEvent(new Event('resize'));
    },keyboard);await wait(180);
  };
  const bottom=async()=>{await list.evaluate(el=>el.scrollTop=el.scrollHeight);await wait(100)};
  const inspect=async(label,keyboard=0)=>{
    const v=await layout(page);assertLayout(v);
    assert.ok(v.composer[1]<=v.size[1]-keyboard+1,label);
    assert.equal(await $(phone).count(),1);
    // No recording capability in this fixture. The only exposed control remains Send.
    assert.deepEqual(await $('.input-area button:visible').evaluateAll(nodes=>nodes.map(n=>n.id)),['send-btn']);
    assert.equal(await $('.input-area .chat-voice-mode[hidden],.input-area .chat-voice-hold[hidden]').count(),2);
    const h=await page.evaluate(()=>{
      const box=s=>document.querySelector(s)?.getBoundingClientRect();
      const tip=box('#agent-tip:not(.hidden)'),level=box('.levelup-tip'),bar=box('.chat-top-bar');
      const button=box('[data-chat-action=call]'),name=box('.bar-profile'),group=box('.bar-actions');
      const img=document.querySelector('[data-chat-action=call] img'),icon=img?.getBoundingClientRect();
      const hit=s=>{const b=box(s);return document.querySelector(s).contains(document.elementFromPoint(b.left+b.width/2,b.top+b.height/2))};
      return {tip:tip&&[tip.top,tip.bottom],level:level&&[level.top,level.bottom],
        dial:icon&&[button.width,button.height,icon.width,icon.height,icon.x-button.x,icon.y-button.y],
        voiceAsset:!!img?.naturalWidth && img.currentSrc.endsWith('/images/Index/home-window-voice.svg'),
        nameGap:button.left-name.right,
        separated:button.left>=name.right&&button.right<group.left&&(!tip||tip.top>=bar.bottom)&&(!level||level.top>=(tip||bar).bottom),
        inputHit:hit('#msg-input')&&hit('#send-btn'),disc:document.querySelectorAll('.bgm-bubble .bgm-record').length};
    });
    assert.ok(h.separated&&h.inputHit&&h.disc<=1,label+JSON.stringify(h));
    // A01 uses the gradient handset with sound waves inside the full circular button.
    assert.ok(h.voiceAsset,label);
    assert.deepEqual(h.dial,[44,44,25,25,9.5,9.5],label);
    if(v.size[0]===390)assert.equal(h.nameGap,14,label);
    if(h.level)assert.ok(h.level[1]<=v.last[0]+1,JSON.stringify({v,h}));
    state.checks.push({label,keyboard,...v,...h});await shot(label);
  };
  await open();await bottom();await input.fill('今天去了那家小店。');await inspect('direct');
  await $('#agent-tip:not(.hidden)').waitFor();await $('.feed-badge.is-on').waitFor();
  await viewport(320,568,230);await bottom();await inspect('narrow',230);
  await page.evaluate(()=>{mock.touch=[];for(const event of ['touchstart','touchend','pointerdown','pointerup','mousedown','click'])window.addEventListener(event,e=>mock.touch.push([event,e.target.id,e.defaultPrevented]))});
  await send.tap();await wait(200);
  assert.equal(state.posts.length,1,JSON.stringify(await page.evaluate(()=>mock.touch)));
  assert.ok(await input.evaluate(el=>el===document.activeElement));
  await $('.levelup-tip').waitFor();await bottom();await inspect('level-keyboard',230);
  await $(disc).tap();const box=await checkPanel(page);await inspect('panel',230);
  state.checks.push({panel:box,send:state.posts.length,calls:state.creates.length,touch:await page.evaluate(()=>mock.touch.slice(0,7))});
  await input.tap();await $(panel).waitFor({state:'hidden'});await input.fill('继续输入');
  await $(disc).tap();await list.evaluate(el=>el.scrollTop-=80);await $(panel).waitFor({state:'hidden'});
  await viewport(844,390);await bottom();await inspect('landscape');
  await viewport(390,844);await bottom();await inspect('restored');
  await $(disc).tap();await $('.bgm-bubble-close').tap();await $(disc).waitFor({state:'detached'});
  await viewport(320,490);await bottom();await inspect('closed');
  await $(phone).tap();await $(sheet+' .modal-cancel').tap();
  assert.equal(state.creates.length,0);assert.equal(await input.inputValue(),'继续输入');
  await nav(page,'index');await mounted('index');await $('#bgm-home-entry').tap();await $('.bgm-play').tap();await playing(page);
  await page.keyboard.press('Escape');await $('[data-home-action=chat]').tap();await mounted('chat');
  await $(disc).waitFor();await $('[data-message-id="25"]').waitFor();await bottom();
  await inspect('home-chat');await viewport(844,390,135);await bottom();await inspect('landscape-keyboard',135);
  await $(disc).tap();state.checks.push(await checkPanel(page));await shot('short-panel');
  await $(disc).tap();await viewport(390,844);
  await nav(page,'feed');await mounted('feed');await nav(page,'chat');await mounted('chat');
  await $('[data-message-id="25"]').waitFor();await bottom();await inspect('reentry');
  assert.equal(await $(disc).count(),1);assert.equal((await counts(page)).mics,0);
  assert.equal(state.posts.length,1);assert.equal(state.creates.length,0);
};

};
