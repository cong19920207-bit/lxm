const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');const{setup}=require('./appshell_browser_helpers.cjs');
(async()=>{
 const apiRequests=[];let starEnabled=true,holdA=false,waitingA=[],unauthorized=false;
 const s=await setup({minimalRoutes:false,api(req,res,url){
  const token=req.headers.authorization||'',user=token.includes('eyJ1c2VyX2lkIjoxfQ')?'A':'B';apiRequests.push({path:url.pathname,user});
  if(unauthorized&&token&&url.pathname.startsWith('/api/relationship/')){res.writeHead(401,{'Content-Type':'application/json'});res.end(JSON.stringify({code:401}));return}
  let data={};
  if(url.pathname==='/api/daily-star/scope')data={enabled:starEnabled,zodiac:true,date:'2026-12-09',default_sign:'sagittarius'};
  if(url.pathname==='/api/daily-star/today')data={available:true,date:'2026-12-09',sign:'sagittarius',version:1,source:'formal',content:{overview:'今天来读星语。'}};
  if(url.pathname==='/api/bgm/catalog') {res.writeHead(503,{'Content-Type':'application/json'});res.end(JSON.stringify({code:503}));return}
  if(url.pathname==='/api/feed/list')data={posts:[]};
  if(url.pathname==='/api/feed/badge')data={unread_reply_count:user==='A'?8:2,new_post_count:0,has_new:false};
  if(url.pathname==='/api/relationship/status')data={level:2,level_name:user+'的关系',ai_current_emotion:'开心',current_growth:250,next_threshold:400,progress_percent:62.5};
  if(url.pathname==='/api/relationship/detail')data={milestones:{known_days:3}};
  if(url.pathname==='/api/diary/list')data={items:[]};if(url.pathname==='/api/chat/unread')data={count:user==='A'?8:2};
  const send=()=>{res.writeHead(200,{'Content-Type':'application/json'});res.end(JSON.stringify({code:0,data}))};if(holdA&&user==='A'&&url.pathname!=='/api/feed/list')waitingA.push(send);else send();
 }});
 try{
  // Exercise all five optional layers in the rainy Beijing evening.
  await s.page.clock.install({time:new Date('2026-12-15T21:15:00+08:00')});
  await s.page.goto(s.origin+'/pages/index.html');await s.page.locator('#app-entry-direct').click();
  await s.page.waitForFunction(()=>!document.getElementById('app-entry')&&window.HomeStartup?.phase==='ready'&&window.HomeScene?.motion?.inspect().loaded.length===5);
  const cold=await s.page.evaluate(()=>({loader:{elapsed:HomeStartup.releasedAt-HomeStartup.startedAt,forced:HomeStartup.forced,releases:HomeStartup.releases},scene:HomeScene.current.inspect(),quality:HomeScene.quality.inspect(),build:AppShell.buildId}));
  assert.ok(cold.loader.elapsed<=8000);assert.equal(cold.loader.releases,1);assert.equal(cold.scene.running,true);assert.equal(cold.quality.calibrated,false);
  await s.page.locator('[data-star-entry][data-state=ready]').waitFor();
  const common=['/api/app/entry-copy','/api/bgm/catalog','/api/daily-star/scope','/api/feed/list','/api/h5/visitors/events','/api/h5/visitors/open-context'];
  assert.deepEqual([...new Set(apiRequests.map(r=>r.path))].sort(),[...common,'/api/daily-star/today'].sort());
  starEnabled=false;apiRequests.length=0;
  await s.page.reload();await s.page.locator('#app-entry-direct').click();
  await s.page.waitForFunction(()=>document.querySelector('[data-star-entry]')?.hidden && window.HomeStartup?.phase==='ready');
  assert.deepEqual([...new Set(apiRequests.map(r=>r.path))].sort(),common);

  await s.page.getByRole('button',{name:'语音通话',exact:true}).click();await s.page.waitForFunction(()=>document.querySelector('#auth-login-modal')?.classList.contains('is-open'));
  assert.equal(await s.page.evaluate(()=>HomeScene.current.running),false);await s.page.evaluate(()=>AppShell.services.ui.closeLogin());
  await s.page.locator('#bgm-home-entry').click();await s.page.waitForFunction(()=>BgmHome.current().isOpen());await s.page.goBack();await s.page.waitForFunction(()=>!BgmHome.current().isOpen());
  await s.page.evaluate(()=>{
   const original=AppShell.router.prepare;AppShell.router.prepare=async(route,signal)=>route.name==='chat'?{definition:{},template:'<a href="/pages/index.html">回主页</a>',dispose(){},module:{mount(){return{unmount(){}}}}}:original(route,signal);
  });
  const cycles=[];
  for(let i=0;i<3;i++){
   const old=await s.page.evaluate(async()=>{window.previousScene=HomeScene.current;const id=previousScene.id;await AppShell.router.navigate('/pages/chat.html');return{id,inspect:previousScene.inspect(),startup:!!window.HomeStartup}});
   assert.equal(old.inspect.disposed,true);assert.equal(old.inspect.raf,false);assert.equal(old.inspect.subscriptions,0);assert.equal(old.inspect.timers,0);assert.equal(old.inspect.effects,0);assert.equal(old.startup,false);
   await s.page.getByText('回主页',{exact:true}).click();await s.page.waitForFunction(()=>window.HomeStartup?.phase==='ready'&&HomeScene.motion?.inspect().loaded.length===5);
   const reentry=await s.page.evaluate(()=>({id:HomeScene.current.id,elapsed:HomeStartup.releasedAt-HomeStartup.startedAt,scene:HomeScene.current.inspect(),panels:document.querySelectorAll('#bgm-panel').length,adapters:AppShell.services.audio.adapters.size}));
   assert.ok(reentry.id>old.id);assert.ok(reentry.elapsed<1000);assert.equal(reentry.panels,1);assert.equal(reentry.adapters,1);cycles.push({old,reentry});
  }
  holdA=true;await s.page.evaluate(()=>AppShell.services.auth.accept('e30.'+btoa(JSON.stringify({user_id:1}))+'.fixture'));
  await s.page.waitForFunction(()=>AppShell.router.current.context.principalId==='1'&&AppShell.router.current.phase==='mounted');
  await s.page.evaluate(()=>AppShell.services.auth.accept('e30.'+btoa(JSON.stringify({user_id:2}))+'.fixture'));
  await s.page.waitForFunction(()=>document.getElementById('relationship-level-name')?.textContent==='B的关系');for(const send of waitingA)send();await s.page.waitForTimeout(100);
  assert.equal(await s.page.locator('#relationship-level-name').innerText(),'B的关系');assert.equal(await s.page.locator('#unread-badge').innerText(),'2');
  await s.page.reload();await s.page.locator('#app-entry-direct').waitFor();
  assert.equal(await s.page.locator('#app-entry').isVisible(),true,'true reload requires a fresh opening choice');
  await s.page.locator('#app-entry-direct').click();await s.page.waitForFunction(()=>!document.getElementById('app-entry')&&window.HomeStartup?.phase==='ready');
  unauthorized=true;await s.page.evaluate(()=>AppShell.router.navigate('/pages/index.html',{replace:true,force:true}));
  await s.page.waitForFunction(()=>document.querySelector('#known-days')?.textContent==='故事从今天开始'&&AppShell.router.current.phase==='mounted');
  assert.equal(await s.page.evaluate(()=>AppShell.services.auth.snapshot().authenticated),false);assert.equal(await s.page.locator('#auth-login-modal.is-open').count(),0,'silent home 401 restores a usable guest view');
  assert.deepEqual(s.errors,[]);
  if(process.env.APPSHELL_EVIDENCE_DIR){fs.mkdirSync(process.env.APPSHELL_EVIDENCE_DIR,{recursive:true});fs.writeFileSync(path.join(process.env.APPSHELL_EVIDENCE_DIR,'home-browser.json'),JSON.stringify({layer:'Actual migrated Home and native scene/images/audio controls in Chrome; API controlled, Chat is explicitly a destination fixture',build:s.config.buildId,cold,cycles,apiRequests},null,2)+'\n');await s.page.screenshot({path:path.join(process.env.APPSHELL_EVIDENCE_DIR,'home.png'),fullPage:true});}
  console.log('PASS actual Home opening/reload choice, music failure independence, visitor private-request gate, login scene pause, panel Back, three complete scene reentries and A-to-B stale-response isolation');
 }catch(error){console.error('HOME',await s.page.evaluate(()=>({url:location.href,body:document.body.innerText,scene:window.HomeScene?.current?.inspect(),startup:window.HomeStartup&&{phase:HomeStartup.phase,disposed:HomeStartup.disposed},router:window.AppShell?.router?.current?.phase})),s.errors);throw error}finally{await s.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
