const {fixture,until,pause,open,tap,shot,evidence}=require('./entry_v2_helpers.cjs');
const assert=require('node:assert/strict');
const round=page=>page.evaluate(()=>JSON.parse(localStorage.getItem('lxm_entry_round_v2')));
const clear=page=>page.evaluate(()=>localStorage.clear());
const trigger='#app-entry-knock';
const disallowed={id:'DISABLED-ROW',first_text:'不应出现',second_text:'已停用'};
async function load(s,page,name='index',reload=false,online=true) {
  if(reload) {
    await page.reload({waitUntil:'domcontentloaded'});
    await until(page,()=>!!window.AppShell?.services.entry);
  } else await open(s,name,page);
  assert.equal(await page.evaluate(()=>AppShell.services.entry.catalog.updated),online,'public snapshot result');
  await until(page,()=>AppShell.router.current?.phase==='mounted');
  await until(page,()=>AppShell.services.entry.pageReady && AppShell.services.entry.audioReady,'page and silent preparation');
}
async function knock(page,groupList) {
  await until(page,()=>document.querySelector('#app-entry-knock')?.hidden===false,'knock prompt');
  const prompt=await page.locator('#home-loading-message').innerText();
  assert.equal(prompt,'轻触进度条，敲敲窗');
  await page.clock.fastForward(700);
  const progress=await page.locator('#app-entry-progress').getAttribute('aria-valuenow');
  assert(+progress>0 && +progress<100);
  await tap(page,'#app-entry-progress');
  await page.locator(trigger).dispatchEvent('click');
  assert.equal(await page.locator('.knock-scene').count(),1);
  assert(!(await page.locator(trigger).isVisible()));
  const record=await round(page);
  assert.equal(await page.evaluate(()=>window.roundWrites),1);
  const pair=groupList.find(g=>g.id===record.last);
  assert(pair && pair.id!==disallowed.id);
  await page.clock.fastForward(4650);
  assert.equal(await page.locator('.knock-caption').textContent(),pair.first_text);
  await page.clock.fastForward(4100);
  assert.equal(await page.locator('.knock-caption').textContent(),pair.second_text);
  const visible=await page.locator('#app-entry').innerText();
  assert(!visible.includes(pair.id)&&!visible.includes(disallowed.first_text));
  return record;
}
async function quiet(page) {
  const before=await round(page);
  const last=await page.evaluate(()=>localStorage.getItem('lxm_entry_last_played_at_v2'));
  await page.clock.fastForward(1500);
  assert.equal(await page.locator(trigger).isVisible(),false);
  await tap(page,'#app-entry-progress');
  await page.clock.fastForward(1600);
  await page.clock.fastForward(550); await page.clock.fastForward(680);
  assert.equal(await page.locator('#app-entry-primary:enabled').count(),1,await page.evaluate(()=>AppShell.services.entry.phase));
  assert.equal(await page.locator('.knock-scene').count(),0);
  assert.deepEqual(await round(page),before);
  assert.equal(await page.evaluate(()=>localStorage.getItem('lxm_entry_last_played_at_v2')),last);
  assert.equal(await page.evaluate(()=>window.roundWrites),0);
}
async function instrument(context) {
  await context.addInitScript(()=>{
    window.roundWrites=0;
    const original=Storage.prototype.setItem;
    Storage.prototype.setItem=function(key,value){
      if(key==='lxm_entry_round_v2') roundWrites++;
      return original.call(this,key,value);
    };
  });
}
(async()=>{
  const {fallbackGroups}=await import('../frontend/static/js/app/entry-copy.js');
  const catalog=[...fallbackGroups,disallowed];
  const live=catalog.filter(g=>g!==disallowed), options={groups:live};
  const s=await fixture(options), checks=[];
  const timeout=setTimeout(()=>s.browser.close(),90000).unref();
  let page=s.page;
  const makePage=async context=>{const p=await context.newPage();await pause(p);return p;};
  try {
    await instrument(s.context); await pause(page);
    const sequence=[];
    for(let i=0;i<13;i++){
      await load(s,page,'index',i>0);
      const r=await knock(page,live);
      assert.equal(r.used.length,i%12+1);
      sequence.push(r.last);
    }
    assert.deepEqual(sequence.slice(0,12).sort(),live.map(g=>g.id).sort());
    assert.notEqual(sequence[11],sequence[12]);
    checks.push({enabled:live.map(g=>g.id), withdrawn:disallowed.id, sequence});
    for(let i=0;i<5;i++) {
      await load(s,page,'index',true);
      await knock(page,live);
    }
    const half=await round(page);
    assert.equal(half.used.length,6);
    const previousPage=page;
    page=await makePage(s.context);
    await previousPage.close();
    await load(s,page,'feed');
    assert.deepEqual(await round(page),half);
    const reopened=await knock(page,live);
    assert.deepEqual(reopened.used.slice(0,6),half.used);
    await load(s,page,'feed',true);
    const refreshed=await knock(page,live);
    assert.deepEqual(refreshed.used.slice(0,7),reopened.used);
    const independent=await s.browser.newContext({viewport:{width:390,height:844}});
    await instrument(independent);
    const fresh=await makePage(independent);
    await load(s,fresh,'feed');
    assert.equal(await round(fresh),null);
    const isolated=await knock(fresh,live);
    assert.equal(isolated.used.length,1);
    await independent.close();
    await clear(page); await load(s,page);
    assert.equal(await round(page),null);
    const cleared=await knock(page,live);
    assert.equal(cleared.used.length,1);
    checks.push({half,reopened,refreshed,isolated,cleared});

    const unavailable='**/api/app/entry-copy', fail=r=>r.abort();
    const offline=()=>load(s,page,'index',false,false);
    options.groups=[]; await load(s,page); await quiet(page);
    await page.route(unavailable,fail);
    const expire=age=>page.evaluate(age=>{
      const key='lxm_entry_catalog_v2', c=JSON.parse(localStorage.getItem(key));
      c.at=Date.now()-age;localStorage.setItem(key,JSON.stringify(c));
    },age);
    for(const age of [86400000,86400001]) {
      await expire(age);
      await offline(); await quiet(page);
    }
    await page.unroute(unavailable,fail);
    options.groups=[live[2]];
    for(let i=0;i<2;i++){
      await load(s,page);
      assert.equal((await knock(page,live)).last,live[2].id);
    }
    await page.route(unavailable,fail);
    await expire(86400001); await offline();
    assert.equal((await knock(page,live)).last,live[2].id);
    await page.unroute(unavailable,fail);
    options.groups=[{...live[0],id:'only-remote'}];
    await load(s,page);
    await page.route(unavailable,fail); await expire(86400001);
    await offline(); await quiet(page);
    await shot(page,'entry-no-fallback');
    await page.unroute(unavailable,fail);
    checks.push('all off, offline at and past TTL, re-enable and play twice, only known active built-in after expiry, no overlap');

    options.groups=live;
    await clear(page);
    await page.route('**/character.*.webp',fail);
    await load(s,page); await quiet(page);
    await page.unroute('**/character.*.webp',fail);
    await page.emulateMedia({reducedMotion:'reduce'});
    await load(s,page); await quiet(page);
    await page.emulateMedia({reducedMotion:'no-preference'});
    await page.evaluate(()=>localStorage.setItem('lxm_home_motion_enabled','0'));
    await load(s,page); await quiet(page);
    await clear(page);
    const late=Promise.withResolvers();
    await page.route('**/blink_crop.*.webp',async r=>{await late.promise;await r.continue().catch(()=>{});});
    await load(s,page,'feed'); await quiet(page);
    late.resolve(); await page.unroute('**/blink_crop.*.webp');
    await page.evaluate(()=>AppShell.services.entry.scene.ready);
    assert.equal(await page.locator(trigger).isVisible(),false);
    assert.equal(await round(page),null);
    checks.push('missing character, reduced motion, disabled motion, late decoded blink: no charge, usable original choice');

    await page.evaluate(()=>localStorage.setItem('lxm_entry_last_played_at_v2',String(Date.now())));
    await load(s,page);
    await until(page,()=>!document.querySelector('#app-entry-knock').hidden);
    await page.clock.fastForward(1300); await page.waitForTimeout(800); await shot(page,'entry-prompt');
    await page.clock.fastForward(1800);
    await page.clock.fastForward(550); await page.clock.fastForward(680);
    assert.equal(await page.locator('#app-entry-direct:enabled').count(),1);
    await page.locator(trigger).dispatchEvent('click');
    assert.equal(await round(page),null);
    const choiceAt=await page.evaluate(()=>Date.now()-AppShell.services.entry.startedAt);
    assert(choiceAt<5000);
    await tap(page,'#app-entry-direct'); await page.clock.fastForward(900);
    await page.clock.resume();
    await page.evaluate(()=>AppShell.router.navigate('/pages/feed.html'));
    await page.evaluate(()=>history.back());
    await until(page,()=>AppShell.router.current?.route.name==='index' && AppShell.router.current.phase==='mounted');
    await page.evaluate(async()=>{AppShell.lifecycle.freeze('test');await AppShell.lifecycle.resume();});
    assert.equal(await page.locator('#app-entry').count(),0);
    checks.push({untappedChoiceByMs:choiceAt,round:await round(page),afterNavigation:'closed'});

    await load(s,page,'feed');
    await until(page,()=>!document.querySelector('#app-entry-knock').hidden);
    await tap(page,'#app-entry-progress');
    await page.locator(trigger).dispatchEvent('click');
    const before=await round(page);
    await page.evaluate(async()=>{AppShell.lifecycle.freeze('hidden'); await AppShell.lifecycle.resume();});
    await until(page,()=>AppShell.services.entry.scene?.startTime+4600<=performance.now());
    assert.equal(await page.locator('.knock-caption').innerText(),live.find(g=>g.id===before.last).first_text);
    assert.deepEqual(await round(page),before);
    assert.equal(await page.evaluate(()=>window.roundWrites),1);
    assert.equal(await page.locator('.knock-scene').count(),1);
    checks.push({before,after:await round(page)});
    assert.deepEqual(s.errors,[]);
    evidence(s,'entry-interaction',checks);
  } finally { clearTimeout(timeout); await s.close(); }
})().catch(error=>{console.error(error);process.exitCode=1;});
