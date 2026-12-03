const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {setup}=require('./appshell_browser_helpers.cjs');
const {tone}=require('./appshell_audio_fixtures.cjs');
const token=id=>'e30.'+Buffer.from(JSON.stringify({user_id:id})).toString('base64url')+'.fixture';
(async()=>{
 const requests=[],reads=[],confirmed=new Set();let mode='normal',relationReply,lateReply,failMore=false,newTop=false;
 const diary=id=>({id,content:id===1?'第一段，保留真实正文。\n\n'+('第二段的长文。'.repeat(300)):'日记正文 '+id+'\n<这不是HTML>',relationship_level_at_creation:0,is_read:confirmed.has(id),covers_beijing_date:id===8?null:`2026-10-${id===7?20:26-id}`,created_at:id===8?'2024-02-29T03:04:05Z':'2026-10-26T03:04:05Z'});
 const s=await setup({minimalRoutes:false,async api(req,res,url){
  for await(const _ of req){}const user=(req.headers.authorization||'').includes(token(2))?'2':req.headers.authorization?'1':null;requests.push({path:url.pathname,query:url.search,user,method:req.method});
  const json=(data,code=0)=>res.writeHead(200,{'Content-Type':'application/json'}).end(JSON.stringify({code,data,message:code?'受控加载失败':undefined}));
  if(url.pathname==='/api/relationship/status'){if(mode==='normal'){relationReply=()=>json({level:0});return}return json({level:mode==='empty-active'?1:0})}
  if(url.pathname==='/api/diary/list'){
   if(mode==='late'&&user==='1'){lateReply=()=>json({items:[diary(999)],total:1,page_size:50});return}
   if(mode==='failure')return json(null,500);
   if(mode.startsWith('empty'))return json({items:[],total:0,page_size:50});
   if(user==='2')return json({items:[{...diary(200),content:'账号B日记'}],total:1,page_size:50});
   const page=Number(url.searchParams.get('page'));
   if(page>1&&failMore)return json(null,500);
   return json({items:page===1?[...(newTop?[{...diary(99),covers_beijing_date:'2026-11-01'}]:[]),diary(1),diary(2)]:[diary(2),...Array.from({length:6},(_,i)=>diary(i+3))],total:newTop?9:8,page_size:2});
  }
  if(/^\/api\/diary\/\d+\/read$/.test(url.pathname)){const id=Number(url.pathname.split('/')[3]);reads.push(id);if(id===2)return json(null,500);confirmed.add(id);return json(null)}
  if(url.pathname==='/api/bgm/catalog')return json({catalog_version:1,default_track_id:'diary-tone',tracks:[{id:'diary-tone',name:'验收音频',audio_url:'https://diary-tone.invalid/tone.wav',media_version:'1',duration_seconds:2,cover_url:null,cover_version:null}]});
  if(url.pathname==='/api/feed/header')return json({});if(url.pathname==='/api/feed/posts')return json({items:[]});json({});
 }});
 const action=name=>s.page.locator(`[data-diary-action="${name}"]`);
 const selected=async id=>{await s.page.waitForFunction(id=>document.querySelector('#diary-paper')?.dataset.diaryId===String(id)&&document.querySelector('#diary-reader')?.getAttribute('aria-busy')!=='true',id)};
 try{
  await s.page.route('https://diary-tone.invalid/tone.wav',route=>route.fulfill({status:200,contentType:'audio/wav',headers:{'Access-Control-Allow-Origin':'*'},body:tone()}));
  await s.page.addInitScript(value=>localStorage.setItem('token',value),token(1));await s.page.goto(s.origin+'/pages/diary.html');
  await s.page.waitForSelector('[data-app-page="diary"]');
  await s.page.waitForFunction(()=>document.querySelector('#diary-reader')?.getAttribute('aria-busy')==='false');
  assert.deepEqual(reads,[], '开场遮罩未退出时不标已读');
  await s.page.locator('#app-entry-primary').click();await s.page.waitForFunction(()=>!document.querySelector('#app-entry'));
  assert.equal(await s.page.locator('.painted-paper').count(),1,'单篇原画信纸替代折叠列表');
  await s.page.waitForFunction(()=>AppShell.services.audio.state().actual==='playing');
  await selected(1);assert.ok(relationReply,'关系请求不阻塞日记');relationReply();mode='ready';
  assert.equal(await s.page.locator('#diary-letter').textContent(),diary(1).content);
  assert.equal(await s.page.locator('#diary-paper').getAttribute('data-paper'),'calm');
  assert.equal(await s.page.locator('#diary-date').getAttribute('datetime'),'2026-10-25');
  assert.equal(await s.page.locator('#diary-letter').evaluate(el=>getComputedStyle(el).webkitLineClamp),'none');
  assert.ok(!/今天的心情|平静|开心|想念|困倦/.test(await s.page.locator('[data-app-page="diary"]').innerText()));
  assert.deepEqual(reads,[1],'只标实际打开的篇目');assert.equal(await action('next').isDisabled(),true);
  assert.equal(await s.page.locator('#diary-previous-date').textContent(),'10月24日','底部日期省去年份');
  assert.equal(await s.page.locator('#diary-page-count').count(),0,'中间页码替换为定位入口');
  const out=process.env.APPSHELL_EVIDENCE_DIR || 'docs/superpowers/plans/execution/evidence/diary-ui-20261103';
  fs.mkdirSync(out,{recursive:true});
  const backGeometry = () => action('back').evaluate(el => {
    const box = el.getBoundingClientRect(), icon = el.querySelector('img').getBoundingClientRect();
    return {hit: box.width, height: box.height, icon: icon.width, left: box.left, top: box.top};
  });
  const backBefore = await backGeometry();
  assert.deepEqual(backBefore, {hit:44,height:44,icon:20,left:15,top:10}, '日记通用顶栏的返回按钮尺寸与位置');
  const imageBefore=await s.page.locator('.diary-hero-image').boundingBox();
  const cdp=await s.context.newCDPSession(s.page);await cdp.send('Emulation.setSafeAreaInsetsOverride',{insets:{top:44,bottom:34,left:0,right:0}});
  const backWithInset=await backGeometry();assert.equal(backWithInset.top-backBefore.top,44,'顶部安全区44px时返回按钮整体下移44px');
  assert.equal((await action('calendar').boundingBox()).y,backWithInset.top,'日历按钮同步适配安全区');
  const imageWithInset=await s.page.locator('.diary-hero-image').boundingBox();assert.equal(imageWithInset.y-imageBefore.y,44,'头图同步避开安全区，按钮不挤压原文位置');assert.equal(imageWithInset.width,imageBefore.width);assert.equal(imageWithInset.height,imageBefore.height);
  await s.page.screenshot({path:path.join(out,'diary-safe-area.png')});await cdp.send('Emulation.setSafeAreaInsetsOverride',{insets:{top:0,bottom:0,left:0,right:0}});await cdp.detach();
  const bar=()=>s.page.locator('#diary-pagination').boundingBox();
  const initialBar=await bar();assert.ok(initialBar.y+initialBar.height<=845&&initialBar.y>700,'翻页栏在视口底部');
  await s.page.evaluate(()=>window.scrollTo(0,900));assert.ok(Math.abs((await bar()).y-initialBar.y)<1,'长文滚动不移动底部翻页栏');
  await s.page.evaluate(()=>window.scrollTo(0,0));
  assert.ok(await s.page.locator('.diary-week-day .diary-mood-art').first().evaluate(el=>el.getBoundingClientRect().width<=38),'周栏图标留出间隔');
  const fold=async(trigger,id,direction,file)=>{
    // Hold a real rendered fold frame for assertions/screenshots, then release
    // the browser's normal animation clock. No application animation is mocked.
    await s.page.evaluate(()=>{const raf=window.requestAnimationFrame;let held;window.requestAnimationFrame=cb=>raf(t=>{if(Number(document.querySelector('.diary-turn')?.dataset.progress)>=.4)held??=t;cb(held??t)});window.releaseDiaryFrame=()=>{window.requestAnimationFrame=raf;delete window.releaseDiaryFrame;};});
    const y=await s.page.evaluate(()=>scrollY), nav=await bar();await trigger();
    await s.page.waitForFunction(()=>Number(document.querySelector('.diary-turn')?.dataset.progress)>=.4,undefined,{polling:20});
    assert.equal(await s.page.locator('.diary-turn').getAttribute('data-direction'),direction);
    const visual=await s.page.locator('.diary-turn').evaluate(el=>({position:getComputedStyle(el).position,height:el.getBoundingClientRect().height,top:el.getBoundingClientRect().top,front:el.querySelector('.diary-turn-front').style.clipPath,back:el.querySelector('.diary-turn-back').style.clipPath,opacity:getComputedStyle(el.querySelector('.diary-turn-front')).opacity,transform:getComputedStyle(document.querySelector('#diary-paper')).transform}));
    assert.equal(visual.position,'fixed');assert.ok(visual.height>100&&visual.top>=0&&visual.top<844,'折页层实际覆盖视口内信纸');
    assert.match(visual.front,/polygon/);assert.match(visual.back,/polygon/);assert.equal(visual.opacity,'1','旧纸沿折线揭开，不整体淡出');assert.equal(visual.transform,'none','正文不整张旋转');
    assert.ok(Math.abs((await bar()).y-nav.y)<1,'动画不带动底部按钮');assert.equal(await s.page.evaluate(()=>scrollY),y,'在顶部切换不回滚正文');
    if(id===2&&file){await s.page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));assert.equal(reads.includes(2),false,'纸张未揭开前不提前提交新日记已读');}
    if(file)await s.page.screenshot({path:path.join(out,file)});
    await s.page.evaluate(()=>window.releaseDiaryFrame());
    await selected(id);assert.equal(await s.page.locator('.diary-turn').count(),0,'折页结束清除镜像层');
  };
  await fold(()=>s.page.locator('[data-week-date="2026-10-24"]').click(),2,'right','diary-fold-right.png');
  await fold(()=>s.page.locator('[data-week-date="2026-10-25"]').click(),1,'left','diary-fold-left.png');
  await s.page.locator('[data-week-date="2026-10-25"]').click();assert.equal(await s.page.locator('.diary-turn').count(),0,'同一天不重复翻页');
  const readsBeforeCalendar=[...reads];failMore=true;await action('calendar').click();await s.page.locator('#diary-calendar-error').waitFor({state:'visible'});
  assert.equal(await s.page.locator('[data-calendar-date="2026-10-20"]').getAttribute('data-status'),'unknown');
  assert.deepEqual(reads,readsBeforeCalendar,'日历预取不标已读');
  failMore=false;await action('retry-calendar').click();await s.page.waitForFunction(()=>document.querySelector('[data-calendar-date="2026-10-20"]')?.dataset.status==='available');
  await action('close-calendar').click();assert.equal(await action('calendar').evaluate(el=>el===document.activeElement),true);
  assert.equal(requests.filter(r=>r.path==='/api/diary/list').length,3,'首屏、后续失败和重试各一次');
  await s.page.evaluate(()=>{document.querySelector('[data-diary-action="previous"]').click();document.querySelector('[data-diary-action="calendar"]').click();});await selected(2);
  if(await s.page.locator('#diary-calendar').isVisible())await action('close-calendar').click();await s.page.waitForTimeout(100);
  assert.equal(reads.filter(id=>id===2).length,1,'翻页中打开/关闭日历后当前篇仍完成一次已读');await action('next').click();await selected(1);
  const papers=['calm','happy','curious','missing','worry','shy','sleepy','calm'];
  for(let id=2;id<=8;id++){await action('previous').click();await selected(id);assert.equal(await s.page.locator('#diary-paper').getAttribute('data-paper'),papers[id-1]);assert.equal(await s.page.locator('#diary-letter').textContent(),diary(id).content)}
  assert.equal(await action('previous').isDisabled(),true);assert.equal(await s.page.locator('#diary-date').getAttribute('datetime'),'2024-02-29');
  await action('calendar').click();assert.equal(await s.page.locator('[data-calendar-date]').count(),29);
  await s.page.locator('[data-calendar-date="2024-02-01"]').click();await s.page.locator('#empty-date').waitFor({state:'visible'});assert.equal(await s.page.locator('#diary-paper').isVisible(),false);
  await action('calendar').click();await s.page.locator('[data-calendar-date="2024-02-29"]').click();await selected(8);
  const loads=requests.filter(r=>r.path==='/api/diary/list').length;await action('calendar').click();await action('month-next').click();assert.equal(await s.page.locator('[data-calendar-date]').count(),31);for(let n=0;n<3;n++)await action('month-previous').click();assert.equal(await s.page.locator('#diary-calendar-month').textContent(),'2023年12月');await s.page.keyboard.press('Escape');assert.equal(requests.filter(r=>r.path==='/api/diary/list').length,loads);
  await s.page.evaluate(()=>{const b=document.querySelector('[data-diary-action="next"]');b.click();b.click();});await selected(7);
  for(let id=6;id>=1;id--){await action('next').click();await selected(id)}
  assert.equal(reads.filter(id=>id===2).length,1,'失败已读在本实例不自动重试');
  await action('calendar').click();await fold(()=>s.page.locator('[data-calendar-date="2026-10-20"]').click(),6,'right');
  for(let id=5;id>=1;id--){await action('next').click();await selected(id)}
  const setToday=async value=>s.page.evaluate(value=>{window.diaryOriginalDate??=window.Date;const RealDate=window.diaryOriginalDate;window.Date=class extends RealDate {constructor(...args){super(...(args.length?args:[value]));}static now(){return new RealDate(value).getTime();}};},value);
  await setToday('2026-10-24T12:00:00');await action('calendar').click();await s.page.locator('[data-calendar-date="2026-10-24"]').click();await selected(2);
  assert.equal(await s.page.locator('#diary-date').getAttribute('datetime'),'2026-10-24','日历仍可准确选择今天');
  await setToday('2026-10-26T12:00:00');await action('latest').click();await selected(1);
  assert.equal(await s.page.locator('#empty-date').isVisible(),false,'今天无日记时定位最新已有篇');
  const readsBeforeToday=[...reads];await action('calendar').click();await s.page.locator('[data-calendar-date="2026-10-26"]').click();await s.page.locator('#empty-date').waitFor({state:'visible'});
  assert.match(await s.page.locator('#empty-date').textContent(),/2026年10月26日/);assert.equal(await s.page.locator('#diary-pagination').isVisible(),true,'今天空态仍保留日期导航');
  assert.equal(await s.page.locator('#diary-previous-date').textContent(),'10月25日');assert.equal(await action('next').isDisabled(),true);assert.deepEqual(reads,readsBeforeToday,'无日记的今天不误标旧篇');
  await action('latest').click();await selected(1);
  await s.page.evaluate(()=>{window.Date=window.diaryOriginalDate;delete window.diaryOriginalDate;});
  await s.page.evaluate(()=>window.scrollTo(0,900));await action('previous').click();await selected(2);
  assert.ok(Math.abs((await bar()).y-initialBar.y)<1,'长文换短文底栏仍固定');
  assert.ok(await s.page.locator('#diary-paper').evaluate(el=>el.getBoundingClientRect().top>=0&&el.getBoundingClientRect().top<=20),'长文切换后新信纸从顶部可读');
  await action('next').click();await selected(1);
  await s.page.emulateMedia({reducedMotion:'reduce'});await action('previous').click();await selected(2);assert.equal(await s.page.locator('.diary-turn').count(),0);await action('next').click();await selected(1);
  await s.page.evaluate(()=>window.scrollTo(0,900));const before=await s.page.evaluate(()=>window.scrollY);
  await s.page.evaluate(()=>{const original=AppShell.router.prepare;AppShell.router.prepare=(route,signal)=>route.name==='settings'?Promise.resolve({definition:{},template:'<div>目的页</div>',dispose(){},module:{mount(){return{unmount(){}}}}}):original(route,signal)});
  await s.page.evaluate(async()=>{window.diaryAudio=AppShell.services.audio.player;window.oldDiary=AppShell.router.current.context;await AppShell.router.navigate('/pages/settings.html')});
  assert.equal(await s.page.evaluate(()=>oldDiary.scope.inspect().resources),0);assert.equal(await s.page.evaluate(()=>document.body.classList.contains('diary-page')),false);
  confirmed.clear();await s.page.goBack();await selected(1);await s.page.waitForTimeout(150);
  assert.ok(Math.abs(before-await s.page.evaluate(()=>window.scrollY))<3,'返回恢复长文阅读位置');assert.equal(reads.filter(id=>id===1).length,1,'成功已读不被旧列表回滚');
  assert.equal(await s.page.evaluate(()=>diaryAudio===AppShell.services.audio.player),true,'切页返回保持同一播放器');await s.page.waitForFunction(()=>AppShell.services.audio.state().actual==='playing');
  const state=await s.page.evaluate(()=>AppShell.router.current.instance.captureState());assert.equal(state.selectedId,'1');assert.equal(state.items,undefined);assert.ok(JSON.stringify(state).length<10000);
  await action('previous').click();await selected(2);await s.page.waitForTimeout(100);const failedBeforeReturn=reads.filter(id=>id===2).length;
  await s.page.evaluate(()=>AppShell.router.navigate('/pages/settings.html'));await s.page.goBack();await selected(2);await s.page.waitForTimeout(100);
  assert.equal(reads.filter(id=>id===2).length,failedBeforeReturn+1,'新实例返回实际阅读时允许补记上次失败的已读');
  await s.page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));await s.page.waitForTimeout(50);
  assert.equal(reads.filter(id=>id===2).length,failedBeforeReturn+1,'返回后同一实例不循环重试失败已读');
  await action('next').click();await selected(1);assert.equal(reads.filter(id=>id===1).length,1,'已成功的已读仍不重复提交');
  for(const width of [320,390,430,1280]){await s.page.setViewportSize({width,height:844});await action('calendar').focus();await s.page.keyboard.press('Escape');await s.page.evaluate(()=>window.scrollTo(0,0));await s.page.waitForTimeout(100);assert.ok(await s.page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));if(out){fs.mkdirSync(out,{recursive:true});await s.page.screenshot({path:path.join(out,`diary-${width}.png`)});if(width===390){await s.page.locator('#diary-letter').scrollIntoViewIfNeeded();await s.page.screenshot({path:path.join(out,'diary-long-text.png')});await s.page.locator('.diary-signature').scrollIntoViewIfNeeded();await s.page.screenshot({path:path.join(out,'diary-bottom.png')})}}}
  await action('calendar').click();await s.page.locator('[data-calendar-date="2026-10-01"]').click();await s.page.locator('#empty-date').waitFor({state:'visible'});
  await s.page.evaluate(()=>AppShell.router.navigate('/pages/settings.html'));newTop=true;await s.page.goBack();await s.page.locator('#empty-date').waitFor({state:'visible'});
  assert.equal(reads.includes(99),false,'返回空日期不应误标刚新增的首篇');
  mode='failure';await s.page.evaluate(()=>AppShell.router.navigate('/pages/diary.html',{force:true,replace:true}));await s.page.locator('#empty-error').waitFor({state:'visible'});
  mode='empty-new';await action('retry').click();await s.page.locator('#empty-new').waitFor({state:'visible'});assert.equal(await s.page.locator('#empty-error').isVisible(),false);
  mode='empty-active';await s.page.evaluate(()=>AppShell.router.navigate('/pages/diary.html',{force:true,replace:true}));await s.page.locator('#empty-active').waitFor({state:'visible'});
  mode='late';await s.page.evaluate(()=>AppShell.router.navigate('/pages/diary.html',{force:true,replace:true}));while(!lateReply)await s.page.waitForTimeout(10);
  await s.page.evaluate(value=>AppShell.services.auth.accept(value),token(2));await selected(200);lateReply();await s.page.waitForTimeout(100);assert.equal(await s.page.locator('#diary-letter').textContent(),'账号B日记');
  const privateBefore=requests.filter(r=>r.path==='/api/diary/list').length;
  await s.page.evaluate(async()=>{AppShell.services.auth.clear();await AppShell.services.auth.restoration;await AppShell.router.navigate('/pages/diary.html')});
  await s.page.waitForFunction(()=>AppShell.router.current.route.name==='index'&&AppShell.router.current.phase==='mounted');assert.equal(requests.filter(r=>r.path==='/api/diary/list').length,privateBefore);assert.equal(await s.page.locator('#auth-login-modal').count(),1);assert.deepEqual(s.errors,[]);
  mode='ready';newTop=false;const withoutArt=await s.context.newPage();
  await withoutArt.route('**/images/diary/paper/*.webp',route=>route.abort());
  await withoutArt.addInitScript(value=>localStorage.setItem('token',value),token(1));await withoutArt.goto(s.origin+'/pages/diary.html');await withoutArt.locator('#app-entry-direct').click();await withoutArt.waitForFunction(()=>!document.querySelector('#app-entry'));
  assert.equal(await withoutArt.locator('#diary-letter').textContent(),diary(1).content,'原画请求失败仍能完整阅读');await withoutArt.locator('[data-diary-action="previous"]').click();await withoutArt.waitForFunction(()=>document.querySelector('#diary-paper')?.dataset.diaryId==='2');assert.equal(await withoutArt.locator('#diary-letter').textContent(),diary(2).content);await withoutArt.close();
  if(out)fs.writeFileSync(path.join(out,'diary-browser.json'),JSON.stringify({layer:'Actual AppShell in Chrome; controlled HTTP APIs; no phone/production claim',build:s.config.buildId,reads,requests,status:'PASS'},null,2)+'\n');
  console.log('PASS diary single-reader/art/date/calendar/pagination/flip/read/history/retry/auth/viewport');
 }finally{await s.close()}
})().catch(error=>{console.error(error);process.exitCode=1});
