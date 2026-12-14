const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {setup}=require('./appshell_browser_helpers.cjs'),{tone}=require('./appshell_audio_fixtures.cjs');
(async()=>{
 let ends=0,creates=0,pendingEnd,cleanupReply=null;const pendingEnds=[];const s=await setup({api(req,res,url){res.writeHead(200,{'Content-Type':'application/json'});
  if(url.pathname==='/api/bgm/catalog')return res.end(JSON.stringify({code:0,data:{catalog_version:1,default_track_id:'a',tracks:[{id:'a',name:'A',media_version:'1',audio_url:'https://voice-fixture.invalid/a.wav',duration_seconds:2,cover_url:null,cover_version:null}]}}));
  if(url.pathname==='/api/voice/calls'){creates++;return res.end(JSON.stringify({code:0,data:{call_id:'call-original',call_ticket:'fixture-ticket'}}));}
  if(url.pathname.endsWith('/end')){ends++;if(cleanupReply!==null)return res.end(JSON.stringify({code:0,data:{cleanup_pending:cleanupReply}}));pendingEnds.push(res);pendingEnd=res;return;}
  res.end(JSON.stringify({code:0,data:{call_id:'call-original',status:'connected'}}));
 }});try{
  await s.context.route('https://voice-fixture.invalid/**',route=>route.fulfill({status:200,contentType:'audio/wav',headers:{'Access-Control-Allow-Origin':'*'},body:tone()}));
  await s.page.addInitScript(()=>{
   localStorage.setItem('token','e30.'+btoa(JSON.stringify({user_id:1}))+'.fixture');
   window.nativeMedia=[];const OriginalAudio=Audio;window.Audio=function(...args){const element=new OriginalAudio(...args);nativeMedia.push(element);return element};window.Audio.prototype=OriginalAudio.prototype;
   window.sentFrames=[];window.testSockets=[];window.intervals=new Set();const interval=window.setInterval.bind(window),clear=window.clearInterval.bind(window);
   window.setInterval=(...args)=>{const id=interval(...args);intervals.add(id);return id};window.clearInterval=id=>{intervals.delete(id);clear(id)};
   window.WebSocket=class{static OPEN=1;constructor(){this.readyState=1;testSockets.push(this);queueMicrotask(()=>this.onopen?.())}send(frame){sentFrames.push(JSON.parse(frame))}close(){this.readyState=3;queueMicrotask(()=>this.onclose?.())}};
   navigator.permissions.query=async()=>({state:'granted'});
   navigator.mediaDevices.getUserMedia=async()=>{
    window.captureBoundary={paused:nativeMedia[0]?.paused,muted:nativeMedia[0]?.muted,closed:AppShell.services.audio.player.state().closed};
    const graph=new AudioContext(),osc=graph.createOscillator(),destination=graph.createMediaStreamDestination();osc.connect(destination);osc.start();await graph.resume();
    window.captureGraph=graph;window.captureStream=destination.stream;
    if(window.delayCapture)return new Promise(resolve=>window.resolveCapture=()=>resolve(destination.stream));
    return destination.stream;
   };
  });
  await s.page.goto(s.origin+'/pages/index.html');await s.page.waitForFunction(()=>document.getElementById('app-root').dataset.build);
  await s.page.evaluate(async()=>{
   for(const name of ['voice-playback','voice-audio-transport','voice-entry'])await AppShell.shared.script('js/'+name+'.js');
   const {Router}=await import(AppShell.resources.url('js/app/router.js'));window.voiceTest={checks:[]};
   const output=AppShell.services.audio.output;AppShell.services.audio.output={...output,silenceBarrier:async options=>{try{return await output.silenceBarrier(options)}catch(error){voiceTest.barrierError={stack:error.stack,observation:error.observation};throw error}}};
   const router=new Router({root:AppShell.root,services:AppShell.services,prepare:async route=>({definition:{},dispose(){},template:route.name==='index'?'<button id="music">音乐</button><button id="call">通话</button>':'<p>聊天夹具</p>',module:{mount(context){
    if(route.name==='index'){const voice=VoiceEntry.mount(context);voiceTest.voice=voice;context.scope.listen(context.root.querySelector('#call'),'click',()=>voice.begin());context.scope.listen(context.root.querySelector('#music'),'click',()=>AppShell.services.audio.player.play('home'));}
    return{unmount(){}};
   }}})});AppShell.router=router;AppShell.services.auth.router=router;AppShell.services.ui.router=router;voiceTest.router=router;await router.start();
  });
  // The document-level visitor timer predates the call and survives routes.
  // Compare timer IDs, not just counts, so leaked voice timers cannot hide
  // behind a cleared unrelated timer.
  const originalIntervals=await s.page.evaluate(()=>[...intervals]);
  await s.page.locator('#music').click();await s.page.waitForFunction(()=>AppShell.services.audio.player.state().actual==='playing');
  await s.page.locator('#call').click();await s.page.waitForFunction(()=>testSockets.length===1||voiceTest.barrierError);assert.equal(await s.page.evaluate(()=>testSockets.length),1);
  const boundary=await s.page.evaluate(()=>captureBoundary);assert.deepEqual(boundary,{paused:true,muted:true,closed:true});
  await s.page.evaluate(()=>testSockets[0].onmessage({data:JSON.stringify({v:1,type:'state',status:'connected',reconnect_timeout_ms:5000})}));
  await s.page.waitForFunction(()=>document.querySelector('.voice-entry')?.dataset.callState==='listening');
  assert.ok(await s.page.evaluate(ids=>[...intervals].filter(id=>!ids.includes(id)).length>=2,originalIntervals),
    'heartbeat and playback progress timers must actually have started');
  assert.ok(s.requests.some(r=>r.path.endsWith('/js/voice-microphone-worklet.js')));
  await s.page.evaluate(()=>{void voiceTest.router.navigate('/pages/chat.html');});
  await s.page.getByRole('button',{name:'继续通话',exact:true}).click();assert.equal(new URL(s.page.url()).pathname,'/pages/index.html');
  await s.page.evaluate(()=>{
   const send=frame=>testSockets[0].onmessage({data:JSON.stringify({v:1,...frame})});
   send({type:'provider_event',metadata:{kind:'sentence_started',reply_id:'r'},data:{sentence_id:'s'}});
   send({type:'audio',pcm_base64:btoa(String.fromCharCode(0).repeat(240000)),metadata:{reply_id:'r'}});
   send({type:'provider_event',metadata:{kind:'sentence_finished',reply_id:'r'},data:{sentence_id:'s'}});
   send({type:'provider_event',metadata:{kind:'text_finished',reply_id:'r'},data:{}});
   send({type:'provider_event',metadata:{kind:'tts_finished',reply_id:'r'},data:{}});
  });
  await s.page.evaluate(()=>{void voiceTest.router.navigate('/pages/chat.html');});
  await s.page.getByRole('button',{name:'结束并离开',exact:true}).click();await s.page.waitForFunction(()=>location.pathname==='/pages/chat.html'&&AppShell.router.current.phase==='mounted');
  await s.page.waitForFunction(ids=>captureStream.getTracks().every(track=>track.readyState==='ended')&&
    [...intervals].every(id=>ids.includes(id)),originalIntervals);
  assert.deepEqual(await s.page.evaluate(()=>[...intervals]),originalIntervals);
  const exited=await s.page.evaluate(()=>({frames:sentFrames.map(f=>f.type),owners:AppShell.services.voice.state(),closed:AppShell.services.audio.player.state().closed,panels:document.querySelectorAll('.voice-entry').length}));
  assert.ok(pendingEnd&&!pendingEnd.writableEnded,'local stop and navigation complete while remote end has no response');
  cleanupReply=true;for(const response of pendingEnds)response.end(JSON.stringify({code:0,data:{cleanup_pending:true}}));
  assert.ok(exited.frames.includes('cancel'));assert.ok(!exited.frames.includes('client_sentence_played'));assert.ok(!exited.frames.includes('client_reply_playback_completed'));assert.equal(exited.panels,0);assert.equal(exited.closed,true);assert.equal(exited.owners.length,1);assert.equal(exited.owners[0].callId,'call-original');assert.equal(exited.owners[0].remoteCleanup,'unknown');
  await s.page.evaluate(async()=>{await captureGraph.close();await voiceTest.router.navigate('/pages/index.html');window.delayCapture=true;window.resolveCapture=null;});
  await s.page.locator('#call').click();await s.page.waitForFunction(()=>typeof resolveCapture==='function');
  await s.page.evaluate(()=>history.back());await s.page.getByRole('button',{name:'继续通话',exact:true}).click();
  await s.page.waitForFunction(()=>location.pathname==='/pages/index.html'&&!AppShell.services.history.compensation);
  await s.page.evaluate(()=>history.back());await s.page.getByRole('button',{name:'结束并离开',exact:true}).click();await s.page.waitForFunction(()=>location.pathname==='/pages/chat.html');
  assert.equal(await s.page.evaluate(()=>AppShell.services.voice.state().some(owner=>owner.pending>0)),true);
  await s.page.evaluate(()=>resolveCapture());await s.page.waitForFunction(()=>captureStream.getTracks().every(track=>track.readyState==='ended')&&AppShell.services.voice.state().every(owner=>owner.pending===0));
  await s.page.waitForFunction(()=>AppShell.services.voice.state().length===1);
  assert.deepEqual(await s.page.evaluate(()=>[...intervals]),originalIntervals);
  const late=await s.page.evaluate(()=>({owners:AppShell.services.voice.state(),tracks:captureStream.getTracks().map(t=>t.readyState),intervals:intervals.size}));assert.equal(creates,1,'late capture cannot create or redial');assert.equal(late.owners.length,1,'never-created owner releases only after late tracks stop');assert.deepEqual(s.errors,[]);
  cleanupReply=false;await s.page.evaluate(()=>AppShell.services.voice.verifyAll());await s.page.waitForFunction(()=>!AppShell.services.voice.occupied());
  assert.equal(await s.page.evaluate(()=>AppShell.services.audio.player.state().closed),true,'trusted cleanup cannot reopen music');
  await s.page.evaluate(async()=>{await captureGraph.close();voiceTest.router.dispose();});
  if(process.env.APPSHELL_EVIDENCE_DIR){fs.mkdirSync(process.env.APPSHELL_EVIDENCE_DIR,{recursive:true});fs.writeFileSync(path.join(process.env.APPSHELL_EVIDENCE_DIR,'voice-local-browser.json'),JSON.stringify({layer:'Actual Chrome AudioContext, generated MediaStream, native Worklet and real VoiceEntry/Transport/Playback code; Permissions/getUserMedia/HTTP/WebSocket controlled, no physical microphone or real call claim',build:s.config.buildId,boundary,exited,late,creates,ends},null,2)+'\n');}
  console.log('PASS actual stop-before-capture boundary, native Worklet, continue/leave D02, immediate local stop without false ACK, pending permission handoff and late track stop');
 }catch(error){console.error('VOICE_STATE',await s.page.evaluate(()=>({url:location.href,root:document.getElementById('app-root')?.innerText,panel:document.querySelector('.voice-entry')?.innerText,owners:window.AppShell?.services.voice?.state(),intervals:window.intervals?.size,sockets:window.testSockets?.length,barrierError:window.voiceTest?.barrierError,captureBoundary:window.captureBoundary})),s.errors);throw error;}finally{await s.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
