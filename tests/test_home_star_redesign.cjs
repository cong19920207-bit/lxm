// Exercise the production pages with controlled, time-varying API results.
// The fixture server must serve the current AppShell and standalone sources.
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require(process.env.HOME_PLAYWRIGHT_PATH || 'playwright');
const { assert, visit, modes, login } = require('./daily_star_browser.cjs');
const output = process.env.STAR_EVIDENCE_DIR;
const token = id => 'e30.' + Buffer.from(JSON.stringify({user_id:id})).toString('base64url') + '.fixture';
function fixture() {
  return {scope:{enabled:true,zodiac:true,tarot:true,wish:true,date:'2026-12-09',default_sign:'sagittarius'},
    source:'formal', version:1, available:true, accounts:{1:'libra',2:'aries'}, read:new Set(), top:101,
    number:7, color:'雾紫', text:'给好奇心留一点时间。', keyword:'好奇', generation:1};
}
async function run(browser, mode, origin) {
  const context = await browser.newContext({viewport:{width:390,height:844},hasTouch:true,reducedMotion:'reduce'});
  const page = await context.newPage();
  page.setDefaultTimeout(8000);
  const f = fixture(), trace = [], checks = [], errors = [];
  let accountDelay, accountStarted;
  page.on('pageerror', e => errors.push(e.message));
  await context.addInitScript(() => {
    try { sessionStorage.setItem('lxm_home_loader_done','1'); } catch {}
    window.restores = [];
    window.addEventListener('pageshow', e => window.restores.push([e.persisted,e.isTrusted]));
  });
  async function serveFixture(r) {
    const url = new URL(r.request().url()), p = url.pathname, method = r.request().method();
    const user = [1,2].find(id=>r.request().headers().authorization==='Bearer '+token(id));
    const row = {ms: Math.round(performance.now()),method,path:p+url.search,user:user || 'visitor'};
    trace.push(row);
    let data = {}, status = 200, code = 0;
    if (p.endsWith('/scope')) { data = {...f.scope}; row.reply = {...data}; if(f.rollover){Object.assign(f.scope,f.rollover); f.rollover=null;} if (f.scopeFailure) code = -1; }
    else if (p.endsWith('/today')) {
      const sign = url.searchParams.get('sign') || f.scope.default_sign;
      data = {date:f.scope.date,sign,default_sign:f.scope.default_sign,available:f.available,
        ...(f.available && {version:f.version,source:f.source,
          ...(f.source==='fallback' && {source_label:'今日生活灵感'}),
          content:f.short ? {text:f.text} : {overview:f.text+'把当下的小事记下来。',keyword:f.keyword,number:f.number,color_hex:'#ab85c6',color_name:f.color}})};
      row.reply={date:data.date,sign,version:data.version,source:data.source,available:data.available};
      if(f.closeDuringToday){Object.assign(f.scope,f.closeDuringToday);f.closeDuringToday=null;code=10900;}
      if(f.todayFailure) code=-1;
    } else if(p.endsWith('/me/sign')) {
      if(method==='PUT') {
        if(f.saveFailure) code=500; else f.accounts[user]=r.request().postDataJSON().sign;
      }
      data={account_id:user,generation:f.generation,sign:f.accounts[user]};
      if(method==='GET' && user===1 && accountDelay) {
        const hold = accountDelay; accountStarted?.(); await hold;
      }
      status=user===1 && f.signFailure || 200; if(status!==200) code=status;
    } else if(p.endsWith('/me/cleanup')) {data={account_id:user,generation:f.generation};if(f.bindingFails)code=500;}
    else if(p.endsWith('/me/greeting')) data={state:'ready',greeting:'账号'+user+'的私人寄语'};
    else if(p.endsWith('/me/tarot')) data={state:'undrawn',can_draw:true,available:false};
    else if(p.endsWith('/me/wishes')) data={list:[],items:[],total:0,summary:{pending:0,realized:0}};
    else if(p==='/api/daily-star/history' && f.historyDay) data={list:[{date:f.historyDay,available:true,keyword:'历史',summary:'当时的记录。'}],total:1};
    else if(f.historyDay && p==='/api/daily-star/history/'+f.historyDay) data={date:f.historyDay,sign:url.searchParams.get('sign'),available:true,version:2,source:'fallback',source_label:'今日生活灵感',content:{text:'历史短文。'}};
    else if(p.endsWith('/history')) data={list:[],total:0};
    else if(p.endsWith('/diary/list')) {
      const item = id=>({id,is_read:f.read.has(id),content:'日记正文 '+id,relationship_level_at_creation:0,covers_beijing_date:'2026-12-08',created_at:'2026-12-09T04:00:00Z'});
      data={items:f.noDiary?[]:[item(f.top)],total:f.noDiary?0:1,page_size:50};
      if(f.separateDiary) data.items[0].is_read = user===2;
      row.first=data.items.map(i=>[i.id,i.is_read]); if(f.diaryFailure)code=500;
    } else if (/\/diary\/\d+\/read$/.test(p)) {
      if(f.readFailure)code=500;else f.read.add(+p.split('/').at(-2));
    } else if(p.endsWith('/auth/login')) data={token:token(1)};
    else if(p.endsWith('/relationship/status')) data={level:0,current_growth:0,next_threshold:200};
    else if(p.endsWith('/relationship/detail')) data={milestones:{known_days:1}};
    else if(p.endsWith('/chat/unread')) data={count:0};
    else if(p.endsWith('/feed/list')) data={posts:[]};
    else if(p.endsWith('/feed/badge')) data={unread_reply_count:0,new_post_count:0};
    else if(p.endsWith('/catalog')) data={tracks:[],catalog_version:1};
    else if(p.includes('/visitors/')) {
      const body=r.request().postDataJSON();row.event=[body.entry,body.kind,body.action];data={received:true};
    }
    if(f.holdToday && p.endsWith('/today')) {
      const hold=f.holdToday;f.holdToday=null;f.todayStarted?.();await hold;
    }
    if(user===1 && f.holdPrivate && (p.endsWith('/me/greeting') || p.endsWith('/diary/list'))) {
      f.privateStarted?.(); await f.holdPrivate;
    }
    row.status=status;row.code=code;
    await r.fulfill({status,json:{code,data,message:code?'受控读取失败':'success'}}).catch(()=>{});
  }
  await context.route('**/api/**', serveFixture);
  const goto = async file=>visit(page,mode,origin,file);
  const card = page.locator('[data-star-entry]');
  const btn = name=>page.getByRole('button',{name,exact:true});
  const textIs = (selector,part)=>page.waitForFunction(([selector,part])=>document.querySelector(selector)?.innerText.includes(part),[selector,part]);
  const home = async()=>{await goto('index.html');await card.waitFor();};
  const shot = async name=>{
    if(!output)return;
    const imageSelector=name==='home'?'.home-star-art':'.z-summary .z-scene';
    await page.waitForFunction(selector=>{
      const image=document.querySelector(selector);return image?.complete && image.naturalWidth>0;
    },imageSelector,{timeout:18000});
    await page.screenshot({path:path.join(output,mode+'-'+name+'.png'),timeout:10000});
  };
  const stable = async()=>{await page.locator('.home-real-content').waitFor();await page.waitForFunction(()=>window.HomeStartup?.phase==='ready'&&!document.querySelector('#app-entry'));};
  const choose = async name=>{await btn('选择我的星座').click();await btn(name).click();};
  const reads = ()=>trace.filter(r=>/^\/api\/daily-star\/(scope|today)(\?|$)/.test(r.path)).length;
  const confirm = name=>{checks.push({name,requests:trace.length});console.log(mode,name);};
  async function nativeRestore(selector,contains) {
    const before = reads();
    await page.goto(origin+'/static/images/Index/home-diary-quick.png');
    await page.goBack({waitUntil:'commit'});
    await textIs(selector,contains);
    const observed=await page.evaluate(()=>({shows:window.restores,stages:window.AppShell?.lifecycle?.inspect().stages}));
    assert(observed.shows.some(([persisted,trusted])=>persisted && trusted),'native BFCache');
    if(mode==='shell')assert(observed.stages.some(s=>s.name==='view'));
    assert.equal(reads(),before,'restoring a live reading must not refresh the horoscope');
    checks.push({name:'浏览器后退恢复 '+selector,before,after:reads(),observed});
  }
  async function signInModal() {
    const loginPanel = page.locator('#auth-login-modal.is-open [data-auth-modal-panel=login].is-active');
    await page.waitForFunction(() => document.activeElement?.id === 'auth-modal-login-username');
    await loginPanel.locator('#auth-modal-login-username').fill('fixtureuser');
    await loginPanel.locator('#auth-modal-login-password').fill('Fixture123');
    await loginPanel.locator('[type=submit]').click();
  }
  async function storageCases() {
    for (const policy of ['legacy','session','none']) {
      const actor=await browser.newContext({viewport:{width:390,height:844}});
      await actor.route('**/api/**', serveFixture);
      // Install the earlier client value once, exactly as an upgraded tab would see it.
      const tab=await actor.newPage();
      await tab.addInitScript(policy=>{
        const key='daily-star:';
        const get=Storage.prototype.getItem, set=Storage.prototype.setItem;
        if(policy==='legacy'&&!sessionStorage.getItem('v1-seeded')){
          sessionStorage.setItem('v1-seeded','1');sessionStorage.setItem(key+'guest-sign','pisces');
        }
        if(policy!=='legacy'){
          const blocked=store=>store===localStorage || policy==='none';
          Storage.prototype.setItem=function(k,value){if(k.startsWith(key)&&blocked(this))throw Error('storage unavailable');return set.call(this,k,value);};
          Storage.prototype.getItem=function(k){if(k.startsWith(key)&&blocked(this))throw Error('storage unavailable');return get.call(this,k);};
        }
      },policy);
      try {
        const open=async()=>visit(tab,mode,origin,'xingyu.html');
        await open();
        const initial=policy==='legacy'?'双鱼座':'射手座';
        await tab.locator('.star-sign-name').filter({hasText:initial}).waitFor();
        if(policy==='legacy'){
          assert.equal(await tab.evaluate(()=>localStorage.getItem('daily-star:preferred-sign')),null);
          const fresh=await actor.newPage();
          await visit(fresh,mode,origin,'xingyu.html');
          await fresh.locator('.star-sign-name').filter({hasText:'射手座'}).waitFor();
          assert.equal(await fresh.evaluate(()=>sessionStorage.getItem('daily-star:guest-sign')),null);
          await fresh.close();
        }
        await tab.getByRole('button',{name:'选择我的星座'}).click();
        const pick=policy==='legacy'?'双鱼座':'天秤座';
        await tab.getByRole('button',{name:pick}).click();
        await tab.locator('.star-sign-name').filter({hasText:pick}).waitFor();
        await tab.getByRole('button',{name:'查看完整星运'}).click();await tab.getByRole('heading',{name:pick,exact:true}).waitFor();
        await tab.getByRole('button',{name:'返回星语首页'}).click();
        await tab.locator('.star-sign-name').filter({hasText:pick}).waitFor();
        if(policy!=='none') {
          await open();await tab.locator('.star-sign-name').filter({hasText:pick}).waitFor();
          if(policy==='legacy')assert.equal(await tab.evaluate(()=>localStorage.getItem('daily-star:preferred-sign')),'pisces');
        }
        const stored=await tab.evaluate(()=>{
          const value=(store,key)=>{try{return window[store].getItem(key);}catch{return '读取受限';}};
          return {local:value('localStorage','daily-star:preferred-sign'),session:value('sessionStorage','daily-star:choice-override'),legacy:value('sessionStorage','daily-star:guest-sign'),shown:document.querySelector('.star-sign-name')?.innerText};
        });
        checks.push({name:'存储读回',policy,...stored});
        confirm('游客存储与阅读 '+policy);
      }finally{await actor.close();}
    }
  }
  async function fallbackRaceCases() {
    f.source='fallback';
    await home();await stable();await login(page,token(1));await textIs('[data-star-entry]','天秤座');
    for(const short of [true,false]) {
      f.short=short;f.text=short?'迟到响应前看到的短文。':'迟到响应前看到的结构化灵感。';
      let release;accountDelay=new Promise(done=>release=done);
      await home();await textIs('[data-star-entry]',f.text);await textIs('[data-star-entry]','射手座');
      await card.click();release();accountDelay=null;await textIs('.z-summary',f.text);
      await textIs('.star-sign-name','射手座');await btn('查看完整星运').click();await textIs('[data-star-content]',f.text);
      assert((await page.locator('[data-star-content]').innerText()).includes('今日生活灵感'));
      await btn('返回星语首页').click();await textIs('.star-sign-name','射手座');await btn('返回 LXM 主页').click();
      await textIs('[data-star-entry]','天秤座');
      const signReads=trace.filter(r=>r.path.startsWith('/api/daily-star/today?sign=sagittarius')&&r.reply?.source==='fallback');
      assert(signReads.length>=2);assert(!trace.some(r=>r.method==='PUT' && r.path.endsWith('/me/sign')));
    }
    confirm('两种备用稿在账号选择迟到时保留点击所见星座');
  }
  async function visualCases() {
    await home();await stable();await textIs('[data-star-entry]',f.text);
    const symbol=card.locator('.home-star-badge img');
    assert.equal(await symbol.count(),1);
    assert.match(await symbol.getAttribute('src'),/sign-sagittarius\.svg$/);
    await page.waitForFunction(()=>document.querySelector('.home-star-badge img')?.naturalWidth>0);
    await card.locator('.home-star-art').evaluate(image=>image.decode());
    await page.locator('.home-diary-slot img').evaluate(image=>image.decode());
    await shot('home');
    const art=await card.locator('.home-star-art').evaluate(el=>({file:el.currentSrc.split('/').pop(),naturalWidth:el.naturalWidth,
      naturalHeight:el.naturalHeight,width:el.getBoundingClientRect().width,height:el.getBoundingClientRect().height}));
    const badge=await symbol.evaluate(el=>{
      const frame=el.closest('.home-star-badge').getBoundingClientRect();
      const illustration=el.parentElement.previousElementSibling.getBoundingClientRect();
      return {width:frame.width,right:illustration.right-frame.right,bottom:illustration.bottom-frame.bottom,alt:el.alt};
    });
    assert.deepEqual(badge,{width:20,right:2,bottom:2,alt:''});
    const icon=await page.locator('.home-diary-slot img').evaluate(el=>({naturalWidth:el.naturalWidth,width:el.getBoundingClientRect().width}));
    assert(art.naturalWidth>0 && art.naturalHeight>0);assert.equal(icon.width,26);assert.equal(icon.naturalWidth,44);
    await card.click();await textIs('.z-summary-text',f.text);await shot('panel');
    checks.push({name:'设计稿图标与对应星座原画、角标已解码',art,badge,icon});
  }
  async function touchCases() {
    await home();await stable();await textIs('[data-star-entry]',f.text);
    const bounds=await card.boundingBox();
    const icon=page.locator('.home-diary-slot img');
    await icon.tap();await page.locator('#auth-login-modal.is-open').waitFor();await page.locator('.auth-modal-close').tap();
    await card.locator('.home-card-chevron').tap();await textIs('.star-sign-name','射手座');await btn('返回 LXM 主页').tap();
    await textIs('[data-star-entry]',f.text);await card.locator('.home-star-badge img').tap();await textIs('.star-sign-name','射手座');
    checks.push({name:'图标和箭头触摸入口',bounds,maxTouchPoints:await page.evaluate(()=>navigator.maxTouchPoints)});
  }
  async function reopenCases() {
    await goto('xingyu.html');await choose('天秤座');await textIs('.star-sign-name','天秤座');
    await choose('双鱼座');await textIs('.star-sign-name','双鱼座');
    await btn('返回 LXM 主页').click();await textIs('[data-star-entry]','双鱼座');
    const priorArt=await card.locator('.home-star-art').getAttribute('src');assert(priorArt.includes('zodiac/pisces.'));
    assert.match(await card.locator('.home-star-badge img').getAttribute('src'),/sign-pisces\.svg$/);
    const next=await context.newPage();await page.close();
    f.scope.date='2026-12-22';f.scope.default_sign='capricorn';f.text='读一页新书。';f.number=0;f.color='湖蓝';f.version++;
    await visit(next,mode,origin,'index.html');const updated=next.locator('[data-star-entry]');
    await next.waitForFunction(()=>document.querySelector('[data-star-entry]')?.innerText.includes('湖蓝'));
    assert((await updated.innerText()).includes('双鱼座'));assert((await updated.innerText()).includes('幸运数字 0'));
    assert.equal(await updated.locator('.home-star-art').getAttribute('src'),priorArt);
    assert.match(await updated.locator('.home-star-badge img').getAttribute('src'),/sign-pisces\.svg$/);
    await updated.click();
    await next.locator('.z-summary-text').filter({hasText:f.text}).waitFor();
    await next.getByRole('button',{name:'选择我的星座'}).click();await next.getByRole('button',{name:'跟随当前日期'}).click();
    await next.locator('.star-sign-name').filter({hasText:'摩羯座'}).waitFor();
    f.number=9;f.color='淡绿';f.scope.date='2027-01-20';f.scope.default_sign='aquarius';f.text='去见一位老友。';f.version++;
    await visit(next,mode,origin,'index.html');
    await next.waitForFunction(()=>document.querySelector('[data-star-entry]')?.innerText.includes('淡绿'));
    const final=await updated.innerText();
    for(const field of ['水瓶座',f.text,'幸运数字 9','淡绿'])assert(final.includes(field));
    assert((await updated.locator('.home-star-art').getAttribute('src')).includes('zodiac/aquarius.'));
    assert.match(await updated.locator('.home-star-badge img').getAttribute('src'),/sign-aquarius\.svg$/);
    await updated.click();await next.locator('.star-sign-name').filter({hasText:'水瓶座'}).waitFor();
    confirm('主动两次选座、关页隔日重开与跟随区间整组换稿');
  }
  async function raceCases() {
    f.separateDiary=true;
    await home();await stable();await login(page,token(1));await page.locator('.home-diary-dot').waitFor();
    for(const target of ['index.html','xingyu.html']){
      let release;f.holdPrivate=new Promise(done=>release=done);
      const pending=new Promise(done=>f.privateStarted=done);await goto(target);await pending;
      await login(page,token(2));const onHome=target==='index.html';
      if(onHome){await textIs('[data-star-entry]','白羊座');await page.waitForFunction(()=>document.querySelector('[data-home-module=diary]')?.dataset.state==='success');}
      else await textIs('.z-personal','账号2的私人寄语');
      release();f.holdPrivate=null;await page.waitForTimeout(120);
      if(onHome){assert(!(await page.locator('.home-diary-dot').isVisible()));await login(page,token(1));await textIs('[data-star-entry]','天秤座');}
      else {assert(!(await page.locator('body').innerText()).includes('账号1的私人寄语'));}
    }
    confirm('A 的迟到未读和私人寄语均不覆盖 B');
  }
  async function edgeCases() {
    // Start with temporarily unreadable identity storage, then confirm the subject.
    await page.addInitScript(()=>{
      const read=Storage.prototype.getItem;
      Storage.prototype.getItem=function(key){if(key==='token' && !sessionStorage.getItem('identity-known'))throw Error('身份待确认');return read.call(this,key);};
    });
    await home();await stable();await page.locator('.home-diary-slot button').first().click();
    assert.equal(await page.locator('#auth-login-modal.is-open').count(),0);
    await page.evaluate(()=>{sessionStorage.setItem('identity-known','1');localStorage.setItem('token','e30.'+btoa(JSON.stringify({user_id:1}))+'.fixture');window.dispatchEvent(new StorageEvent('storage',{key:'token'}));});
    await page.waitForURL('**/pages/diary.html');
    await login(page,null);await home();await textIs('[data-star-entry]','射手座');
    f.closeDuringToday={zodiac:false};await home();await textIs('[data-star-entry]','进入每日星语');f.scope.zodiac=true;
    f.closeDuringToday={enabled:false};await goto('index.html');await page.waitForFunction(()=>document.querySelector('[data-star-entry]')?.hidden);f.scope.enabled=true;
    f.historyDay='2026-12-08';await home();await card.click();await textIs('.z-summary',f.text);
    await nativeRestore('.z-summary',f.text);
    await btn('历史').click();await page.getByLabel('历史星座').selectOption('leo');await btn('查看 '+f.historyDay).click();
    await textIs('.z-fallback-card','历史短文。');await btn('返回星语历史列表').click();
    assert.equal(await page.getByLabel('历史星座').inputValue(),'leo');await btn('返回星语首页').click();await textIs('.star-sign-name','射手座');
    await choose('天秤座');await textIs('.star-sign-name','天秤座');
    assert(trace.some(r=>r.event?.[0]==='main/xingyu' && r.event[1]==='star_guest_pick'));
    await login(page,token(1));f.bindingFails=true;await goto('xingyu.html');await textIs('.z-summary',f.text);
    await btn('重试账号星座').waitFor();assert.equal(await btn('将天秤座设为我的星座').count(),0);f.bindingFails=false;await btn('重试账号星座').click();
    await textIs('.star-sign-name','天秤座');
    f.accounts[1]=null;await home();await textIs('[data-star-entry]','射手座');
    await card.click();await btn('将天秤座设为我的星座').click();await textIs('.star-sign-name','天秤座');
    const read=trace.filter(r=>r.method==='PUT' && r.path.endsWith('/me/sign'));assert.equal(read.length,1);
    await btn('返回 LXM 主页').click();await textIs('[data-star-entry]','天秤座');
    f.number=0;f.color='雨后山间的浅雾紫';await home();await textIs('[data-star-entry]',f.color);await stable();
    for (const [width,height,label,expected] of [[358,82,'full','幸运色'],[250,82,'number','幸运数字 0'],[358,62,'two-lines',f.text]]) {
      await card.evaluate((el,[w,h])=>{el.style.width=w+'px';el.style.height=h+'px';},[width,height]);
      await page.waitForFunction(([label,expected])=>{const t=document.querySelector('[data-star-entry]').innerText;return t.includes(expected)&&(label!=='number'||!t.includes('幸运色'))&&(label!=='two-lines'||!t.includes('幸运数字'));},[label,expected]);
      if(output)await card.screenshot({path:path.join(output,mode+'-card-'+label+'.png')});
    }
    f.text='把注意力放在自己真正在意的事情上，今天从身边的一个细节开始慢慢整理思绪，然后再去完成下一件重要的小事。';
    await home();await textIs('[data-star-entry]','今日关键词');
    confirm('待确认日记点击、开关竞态、面板恢复、历史详情、采用、关键词与三档截图');
  }
  async function timeCases() {
    f.rollover={date:'2026-12-22',default_sign:'capricorn'};f.text='跨区间的新稿。';
    await home();await textIs('[data-star-entry]','摩羯座');
    assert(!trace.find(r=>r.path.startsWith('/api/daily-star/today')).path.includes('?sign='));
    f.scope.date='2026-12-23';f.available=false;const before=reads();
    await page.waitForTimeout(31000);await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
    await nativeRestore('[data-star-entry]','跨区间的新稿。');assert.equal(reads(),before);
    await home();await textIs('[data-star-entry]','今天的星语还在准备中');
    f.available=true;
    await page.evaluate(()=>sessionStorage.setItem('daily-star:guest-sign','pisces'));
    f.scope.date='2026-12-24';await home();await textIs('[data-star-entry]','双鱼座');
    assert.equal(await page.evaluate(()=>localStorage.getItem('daily-star:preferred-sign')),null);
    f.scope.date='2026-12-25';f.text='旧会话里的新稿。';await home();await textIs('[data-star-entry]',f.text);
    assert((await card.innerText()).includes('双鱼座'));
    let release;f.holdToday=new Promise(done=>release=done);
    const started=new Promise(done=>f.todayStarted=done);
    await goto('index.html');await started;f.text='同座替换的新稿。';f.version++;await home();await textIs('[data-star-entry]',f.text);
    release();await page.waitForTimeout(100);assert((await card.innerText()).includes(f.text));
    await login(page,token(1));await textIs('[data-star-entry]','天秤座');
    for(const sample of ['empty','failure','read','older','unread']){
      f.noDiary=sample==='empty';f.diaryFailure=sample==='failure';f.read=new Set(['read','older'].includes(sample)?[101]:[]);
      await home();await textIs('[data-star-entry]','天秤座');
      await page.waitForFunction(()=>['success','error'].includes(document.querySelector('[data-home-module=diary]')?.dataset.state));
      assert.equal(await page.locator('.home-diary-dot').isVisible(),sample==='unread');
    }
    for(const fail of [true,false]){
      f.readFailure=fail;const writes=trace.filter(r=>r.path==='/api/diary/101/read').length;
      const response=page.waitForResponse(r=>r.url().endsWith('/api/diary/101/read'));
      await page.locator('.home-diary-slot button').first().click();
      if(mode==='legacy'){await page.locator('.diary-card').first().waitFor();assert.equal(trace.filter(r=>r.path==='/api/diary/101/read').length,writes);await page.locator('.diary-card').first().click();}
      await response;await page.goBack({waitUntil:'commit'});
      await page.waitForFunction(expected=>{const dot=document.querySelector('.home-diary-dot');return dot && dot.hidden===expected;},!fail);
    }
    confirm('跨日、同座迟到稿、停留31秒和日记读回执边界');
  }
  async function identityCases() {
    await goto('xingyu.html');await textIs('.star-sign-name','射手座');await choose('双鱼座');await textIs('.star-sign-name','双鱼座');
    for(const target of ['tarot','tarot-history','wishes']){
      await goto('xingyu.html');
      if(target==='tarot'){await btn('查看今日塔罗').click();await btn('抽取今日卡牌').click();}
      else if(target==='tarot-history')await btn('塔罗历史').click();
      else await btn('进入心愿簿').click();
      await page.locator('#auth-login-modal.is-open').waitFor();
      const before=trace.length;
      await signInModal();await page.waitForFunction(target=>document.querySelector('[data-star-root]')?.dataset.view===target,target);
      if(target==='tarot')await btn('抽取今日卡牌').waitFor();
      else await page.locator(target==='wishes'?'.wish-book':'.tarot-history,.tarot-screen').first().waitFor();
      assert(!trace.slice(before).some(r=>r.method==='POST'&&/me\/(tarot|wishes)$/.test(r.path)));
      await login(page,null);confirm('登录恢复 '+target);
    }
    await home();await textIs('[data-star-entry]','双鱼座');
    let unblock;const started=new Promise(done=>accountStarted=done);
    accountDelay=new Promise(done=>unblock=done);await login(page,token(1));await started;
    await login(page,token(2));await textIs('[data-star-entry]','白羊座');
    f.signFailure=401;unblock();accountDelay=null;
    await page.waitForTimeout(100);assert.equal(await page.evaluate(()=>window.readAuthToken()),token(2));await textIs('[data-star-entry]','白羊座');
    await card.click();await textIs('.z-personal','账号2');assert(!(await page.locator('body').innerText()).includes('账号1的私人寄语'));
    f.accounts[2]=null;f.generation++;await page.evaluate(()=>{const c=new BroadcastChannel('lxm-daily-star-clear');c.postMessage({account:2,generation:2});c.close();});
    await btn('将双鱼座设为我的星座').waitFor();assert.equal(await page.evaluate(()=>localStorage.getItem('daily-star:preferred-sign')),'pisces');
    await login(page,null);await home();await textIs('[data-star-entry]','双鱼座');assert(!(await page.locator('.home-diary-dot').isVisible()));
    confirm('旧 A 的 401、B 私人寄语、清理代次与退出');
  }
  const cases = {visual:visualCases, fallback:fallbackRaceCases, storage:storageCases, touch:touchCases, reopen:reopenCases, race:raceCases,
    edge:edgeCases, time:timeCases, identity:identityCases};
  try {
    const group = process.env.STAR_CASES || 'main';
    if (group !== 'main') { assert(cases[group], 'unknown scenario '+group); await cases[group](); return; }
    await home();await textIs('[data-star-entry]','给好奇心留一点时间。');await stable();
    assert.deepEqual((await page.locator('.home-quick-btn').allTextContents()).map(x=>x.trim()),['语音通话','她的日记','记忆星云','一起养宠','背景音乐']);
    assert(await card.evaluate(el=>el.previousElementSibling.id==='feed-entry-card'));
    assert(!(await page.locator('.home-diary-dot').isVisible()));assert(!trace.some(x=>x.path.startsWith('/api/diary/')||x.path.includes('/me/')));
    assert(!trace.some(r=>r.event?.[0]==='main/xingyu'||r.event?.includes('star_guest_pick')));
    await shot('home');confirm('游客首页入口、公开请求与事件');
    await btn('她的日记').press('Enter');await page.locator('#auth-login-modal.is-open').waitFor();
    await page.locator('.auth-modal-close').click();assert(page.url().includes('/index.html'));
    // Card geometry changes independently of the test data; stock CSS is recorded first.
    const metrics=()=>card.evaluate(el=>({width:el.clientWidth,height:el.clientHeight,copy:el.querySelector('.home-star-copy').clientWidth,
      font:getComputedStyle(el.querySelector('.home-star-copy')).fontSize,text:el.innerText,art:el.querySelector('img')?.getAttribute('src')}));
    checks.push({name:'设计视口卡片',...(await metrics())});
    f.color='雨后山间的浅雾紫';await home();await textIs('[data-star-entry]',f.color);
    for(const [width,height,number,color] of [[358,82,true,true],[250,82,true,false],[358,62,false,false]]) {
      await card.evaluate((el,[w,h])=>{el.style.width=w+'px';el.style.height=h+'px';},[width,height]);
      await page.waitForFunction(([num,col])=>{const t=document.querySelector('[data-star-entry]').innerText;return t.includes('幸运数字')===num&&t.includes('幸运色')===col},[number,color]);
      checks.push({name:'受控卡位字段',...(await metrics())});
    }
    await card.evaluate(el=>{el.style.width='';el.style.height='';});
    f.number=0;await home();await textIs('[data-star-entry]','幸运数字 0');
    f.number=null;await home();await textIs('[data-star-entry]',f.color);assert(!(await card.innerText()).includes('幸运数字'));
    f.color=null;await home();await textIs('[data-star-entry]',f.text);assert(!(await card.innerText()).includes('幸运色'));
    f.number=7;f.color='雾紫';await home();await textIs('[data-star-entry]','幸运色');
    await nativeRestore('[data-star-entry]','给好奇心');
    await card.press('Space');await textIs('.z-summary-text','把当下的小事记下来。');
    await shot('panel');await btn('查看完整星运').click();await textIs('.z-overview','给好奇心');
    await nativeRestore('.z-overview','给好奇心');
    await btn('返回星语首页').click();await textIs('.star-sign-name','射手座');
    await choose('双鱼座');await textIs('.star-sign-name','双鱼座');
    await btn('历史').click();await page.getByLabel('历史星座').selectOption('leo');
    await btn('返回星语首页').click();await textIs('.star-sign-name','双鱼座');
    await choose('取消');await textIs('.star-sign-name','双鱼座');await btn('返回 LXM 主页').click();
    await textIs('[data-star-entry]','双鱼座');await home();await textIs('[data-star-entry]','双鱼座');
    confirm('整卡、详情、历史筛选、取消与游客持久化');
    for(const short of [true,false]) {
      f.source='fallback';f.short=short;f.text=short?'纯文本备用短文。':'结构化备用短文。';
      await home();await textIs('[data-star-entry]',f.text);assert((await card.innerText()).includes('今日生活灵感'));
      await card.click();await textIs('.z-summary',f.text);await btn('查看完整星运').click();
      await textIs('[data-star-content]',f.text);await textIs('[data-star-content]','今日生活灵感');
    }
    f.source='formal';f.short=false;f.text='正式稿新版本。';f.version=2;
    await home();await textIs('[data-star-entry]',f.text);f.available=false;
    await card.click();await textIs('.z-summary','今天的星语还在准备中');await btn('返回 LXM 主页').click();
    await textIs('[data-star-entry]','今天的星语还在准备中');assert(!(await card.innerText()).includes('幸运数字'));
    f.available=true;f.todayFailure=true;await home();await textIs('[data-star-entry]','今日星运暂时未加载');
    await card.click();await btn('重试').waitFor();f.todayFailure=false;await btn('重试').click();await textIs('.z-summary',f.text);
    f.scopeFailure=true;await home();await textIs('[data-star-entry]','点击重试');f.scopeFailure=false;await card.click();await textIs('[data-star-entry]',f.text);
    f.scope.zodiac=false;const count=trace.filter(r=>r.path.startsWith('/api/daily-star/today')).length;
    await home();await textIs('[data-star-entry]','进入每日星语');await card.click();await btn('历史').click();await page.getByLabel('历史星座').waitFor();
    assert.equal(trace.filter(r=>r.path.startsWith('/api/daily-star/today')).length,count);
    f.scope.enabled=false;await goto('index.html');await page.waitForFunction(()=>document.querySelector('[data-star-entry]')?.hidden);
    assert(await btn('她的日记').isVisible());await goto('xingyu.html?view=detail');await btn('返回首页').last().waitFor();
    f.scope.enabled=f.scope.zodiac=true;confirm('备用、换稿、撤回、失败重试与双开关');
    await home();await textIs('[data-star-entry]','双鱼座');await btn('她的日记').click();await signInModal();
    await textIs('[data-star-entry]','天秤座');assert(page.url().includes('/index.html'));await page.locator('.home-diary-dot').waitFor();
    const receipt = page.waitForResponse(r=>r.url().includes('/read') && r.request().method()==='POST');
    await page.locator('.home-diary-slot button').first().click();
    if(mode==='legacy')await page.locator('.diary-card').first().click();
    await receipt;
    assert(f.read.has(101));f.top=102;f.text='换日后的新稿。';f.scope.date='2026-12-10';f.version++;
    const prior=reads();
    await page.goBack({waitUntil:'commit'});await textIs('[data-star-entry]','正式稿新版本。');await page.locator('.home-diary-dot').waitFor();
    assert(trace.some(r=>r.first?.[0]?.[0]===102 && r.path.includes('page_size=1')));
    assert.equal(reads(),prior);await home();await textIs('[data-star-entry]',f.text);confirm('日记登录留首页、最新篇已读与新首篇返回联验');
    let release;
    const started=new Promise(done=>{accountStarted=done;});
    accountDelay=new Promise(done=>{release=done;});
    await home();await started;await textIs('[data-star-entry]','今日推荐 · 射手座');
    await card.click();release();accountDelay=null;
    await textIs('.star-sign-name','射手座');await btn('查看完整星运').click();await textIs('.z-detail-date + h2','射手座');
    await btn('返回星语首页').click();await btn('返回 LXM 主页').click();await textIs('[data-star-entry]','天秤座');
    assert(!trace.some(r=>r.path.endsWith('/me/sign')&&r.method==='PUT'));
    await card.click();await textIs('.star-sign-name','天秤座');await choose('白羊座');await textIs('.star-sign-name','白羊座');
    assert.equal(f.accounts[1],'aries');await login(page,null);await home();await textIs('[data-star-entry]','双鱼座');
    f.accounts[1]=null;await login(page,token(1));await goto('xingyu.html');await btn('将双鱼座设为我的星座').waitFor();
    await btn('暂不采用').click();assert.equal(f.accounts[1],null);await goto('xingyu.html');f.saveFailure=true;
    await btn('将双鱼座设为我的星座').click();await btn('重试').waitFor();assert.equal(f.accounts[1],null);f.saveFailure=false;await btn('重试').click();
    await textIs('.star-sign-name','双鱼座');assert.equal(f.accounts[1],'pisces');
    confirm('点击前后账号选择、主动保存与采用失败重试');
    f.signFailure=503;await home();await btn('重试账号星座').waitFor();await textIs('[data-star-entry]','今日推荐');
    f.signFailure=0;await btn('重试账号星座').click();await textIs('[data-star-entry]','双鱼座');
    f.signFailure=401;await home();await textIs('[data-star-entry]','每日星语 · 双鱼座');assert.equal(await page.evaluate(()=>localStorage.getItem('token')),null);
    assert(!(await page.locator('.home-diary-dot').isVisible()));f.signFailure=0;
    confirm('账号普通错误、有效 401 与红点清理');
    await goto('xingyu.html');await choose('跟随当前日期');await textIs('.star-sign-name','射手座');f.scope.default_sign='capricorn';
    await home();await textIs('[data-star-entry]','摩羯座');confirm('跟随日期跨星座区间');
    assert.deepEqual(errors,[]);
  } catch(error) {
    console.error(mode,page.url(),await page.locator('body').innerText({timeout:1200}).catch(()=>''),errors);throw error;
  } finally {
    if(output)fs.writeFileSync(path.join(output,mode+'-'+(process.env.STAR_CASES || 'main')+'-trace.json'),JSON.stringify({checks,trace,errors},null,2)+'\n');
    await context.close();
  }
}
(async()=>{
  if(output)fs.mkdirSync(output,{recursive:true});
  const browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',ignoreDefaultArgs:['--disable-back-forward-cache']});
  try {await Promise.all(modes().filter(([mode])=>!process.env.STAR_MODE||process.env.STAR_MODE===mode).map(([mode,url])=>run(browser,mode,url)));} finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
