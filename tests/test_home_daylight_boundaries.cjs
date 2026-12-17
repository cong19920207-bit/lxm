// Exercise a real test build without changing its deployed entry. No API, OSS or
// admin write is sent. Every browser request is fulfilled or blocked in memory.
const {chromium} = require('playwright');
const fs = require('node:fs');
const assert = require('node:assert/strict');
const [build, report] = process.argv.slice(2);
assert.match(build, /^aps1-[0-9a-f]{24}$/);
const directory = 'frontend/static/app-builds/' + build;
const manifest = JSON.parse(fs.readFileSync(directory + '/manifest.json'));
assert.equal(manifest.assetEnv, 'test');
const art = new Map(Object.entries(manifest.publicAssets).map(([key, item]) => [item.url, key]));
const origin = 'http://localhost:8000';
const cases = {};
const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
const noon = 'background.noon.6440388f04db.webp';
const morning = 'background.day.3709ab27bad1.webp';
const legacy = 'Index.png';
const guest = {
  '/api/app/entry-copy': {groups:[{id:'one',first_text:'你好',second_text:'来啦'}]},
  '/api/bgm/catalog': {catalog_version:1,tracks:[]},
  '/api/feed/list': {posts:[]},
  '/api/daily-star/scope': {enabled:false},
};
const adminFixture = [
  "const checkAdminLogin=()=>true, getAdminRole=()=>'ops_admin', renderSidebar=()=>'', renderHeader=()=>'';",
  "const restoreSidebarScroll=()=>{}, applyObserverReadOnly=()=>{};",
  "const adminRequest=async(method)=>{if(method!=='GET') throw Error('unexpected write');",
  "return {code:0,data:{list:[],total:0,page_size:20}}};",
].join('\n');

async function run(browser, mode, start, check) {
  const time = Date.parse('2026-12-15T' + start + '+08:00');
  const page = await browser.newPage({viewport:{width:390,height:844},locale:'zh-CN',timezoneId:'Asia/Shanghai',
    reducedMotion:['recovery','race','standalone','cancel'].includes(mode) ? 'reduce' : 'no-preference',
    serviceWorkers:'block'});
  const errors = [], requests = [];
  const state = {blocked:true,held:false};
  page.on('pageerror', e => errors.push(e.message));
  await page.clock.install({time:new Date(time - 1000)});
  await page.clock.pauseAt(new Date(time));
  if (mode === 'manual') await page.addInitScript(() => localStorage.setItem('lxm_entry_last_played_at_v2', String(Date.now())));
  await page.route('**/*', route => {
    const url = route.request().url(), u = new URL(url), p = u.pathname, key = art.get(url);
    if (u.origin !== origin && !key) return route.abort();
    if (key || p.endsWith(legacy) || p.endsWith(noon)) requests.push(p.split('/').pop());
    if (mode === 'recovery' && state.blocked && p.endsWith(noon)) return route.abort();
    if (['race','standalone'].includes(mode) && /\/(background\.day\.|character\.)/.test(p)) return;
    if (mode === 'cancel' && p.endsWith(noon)) { state.held = true; return; }
    if (key) return route.fulfill({path:directory+'/'+key, contentType:manifest.publicAssets[key].mime,
      headers:{'access-control-allow-origin':origin}});
    if (p.startsWith('/api/')) return route.fulfill({json:{code:0,data:guest[p]||{}}});
    if (p === '/pages/index.html') {
      if (mode === 'standalone') return route.fulfill({path:'frontend/pages/index.html'});
      let body = fs.readFileSync(directory+'/app.html','utf8');
      if (mode === 'legacy') body = body.replace('<html lang="zh-CN">','<html lang="zh-CN" data-home-scene-mode="legacy">');
      return route.fulfill({body,contentType:'text/html'});
    }
    if (p === '/preview') return route.fulfill({path:'admin/pages/entry-copy.html'});
    if (p === '/admin/static/js/admin-api.js') return route.fulfill({contentType:'text/javascript',body:adminFixture});
    if (['/admin/static/js/entry-copy.js','/admin/static/css/entry-copy.css','/admin/static/css/admin-common.css'].includes(p))
      return route.fulfill({path:p.slice(1)});
    const compiled = p.startsWith(manifest.baseURL);
    const name = p.slice(compiled ? manifest.baseURL.length : '/static/'.length);
    if (p.startsWith('/static/') && (Object.hasOwn(manifest.resources,name) || (compiled && name==='manifest.json'))) {
      return route.fulfill({path:(compiled ? directory : 'frontend/static')+'/'+name,
        contentType:manifest.resources[name]?.mime||'application/json'});
    }
    return route.abort();
  });
  const until = async predicate => {
    for (let i=0;i<130;i++) {
      if (await page.evaluate(predicate)) return;
      await page.clock.runFor(2);
      await wait(15);
    }
    throw Error(mode + ' timeout ' + String(predicate) + ' ' + errors.join(','));
  };
  const at = async elapsed => {
    const dt = time + elapsed - await page.evaluate(()=>Date.now());
    assert(dt >= 0, mode+' test clock advanced too far');
    await page.clock.runFor(dt);
    await wait(70);
  };
  try {
    await page.goto(origin + (mode==='admin'?'/preview':'/pages/index.html'),{waitUntil:'domcontentloaded'});
    if (mode === 'standalone') await until(()=>!!window.HomeScene?.current);
    else if (mode !== 'admin') await until(()=>window.AppShell?.router.current?.phase==='mounted');
    const evidence = await check({page,until,at,state,requests});
    assert.deepEqual(errors,[]);
    cases[mode] = evidence;
    console.log('PASS',mode);
  } finally { await page.close(); }
}
function status() {
  const entry = window.AppShell?.services.entry, scene = entry?.scene?.scene;
  const file = img => img?.src.split('/').pop();
  const hero = document.getElementById('home-loading-hero');
  return {hero:file(hero),hidden:hero?.hidden,bg:file(document.querySelector('.home-scene-background')),
    sceneMode:HomeStartup.sceneMode,phase:HomeStartup.phase,releases:HomeStartup.releases,
    knock:file(scene?.querySelector('.knock-window')),rain:!!scene?.querySelector('.knock-rain'),
    lamp:!!scene?.querySelector('.knock-lamp'),shown:!!scene?.isConnected,playing:!!entry?.playing,
    text:scene?.querySelector('.knock-caption span')?.textContent,outcome:entry?.outcome,
    stamp:localStorage.getItem('lxm_entry_last_played_at_v2'),round:localStorage.getItem('lxm_entry_round_v2')};
}
(async()=>{
  const browser = await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking']});
  try {
    for (const [mode,start] of [['before','11:59:59.200'],['playing','19:59:55'],['manual','23:59:55'],['retained','11:59:43']]) {
      await run(browser,mode,start,async ({page,until,at})=>{
        await until(()=>AppShell.services.entry.assetsReady);
        if (mode==='manual') {
          await at(800);
          await page.evaluate(()=>document.querySelector('#app-entry-knock').click());
        }
        if (mode==='before') {
          await at(930);
          assert(await page.evaluate(()=>!document.querySelector('#app-entry-knock').hidden));
        }
        await at(mode==='retained'?15000:mode==='before'?2000:4400);
        const before = await page.evaluate(status);
        if (mode==='retained') assert.equal(before.outcome,'complete');
        else assert(before.playing);
        await at(mode==='retained'?17500:mode==='before'?2600:5600);
        await until(()=>document.querySelector('.knock-window')?.complete);
        const after = await page.evaluate(status);
        assert(after.shown && after.stamp && after.round);
        assert.equal(after.stamp,before.stamp); assert.equal(after.round,before.round);
        assert.equal(after.knock,after.hero); assert.equal(after.hero,after.bg);
        if (mode==='playing') { assert(after.rain && after.lamp && after.playing); assert(!before.rain); }
        if (mode==='manual') { assert(!after.rain && after.lamp && after.playing); assert(before.rain); }
        if (mode==='retained' || mode==='before') assert.equal(after.hero,noon);
        if (mode!=='retained') {
          const end = Number(before.stamp) - Date.parse('2026-12-15T'+start+'+08:00') + 10000;
          await at(end-20); assert((await page.evaluate(status)).playing);
          await at(end+20);
        }
        const final = await page.evaluate(status);
        assert.equal(final.text,'来啦'); assert.equal(final.outcome,'complete'); assert(final.shown);
        assert.equal(final.stamp,before.stamp); assert.equal(final.round,before.round);
        return {before,after,final};
      });
    }
    await run(browser,'recovery','11:59:52',async ({page,at,until,requests,state})=>{
      await at(8500);
      const failed = await page.evaluate(status);
      assert(requests.filter(n=>n===noon).length>=2,'OSS and same-origin fallback both attempted');
      assert.equal(failed.hero,morning); assert.equal(failed.bg,morning); assert(!failed.hidden);
      state.blocked=false;
      await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));
      await until(()=>document.querySelector('#home-loading-hero').src.includes('background.noon.') &&
        document.querySelector('.home-scene-background').src.includes('background.noon.'));
      const recovered=await page.evaluate(status);
      assert(!recovered.hidden); assert.equal(recovered.hero,noon);
      return {failed,recovered};
    });
    for (const mode of ['race','standalone']) await run(browser,mode,'11:59:58',async ({page,at,until,requests})=>{
      await at(2500);
      await until(()=>document.querySelector('.home-scene-background').naturalWidth===853 &&
        document.querySelector('.home-scene-background').src.includes('background.noon.'));
      await at(6500);
      const result=await page.evaluate(status);
      assert.equal(result.bg,noon); assert.equal(result.sceneMode,'dynamic');
      assert.equal(result.phase,'ready'); assert.equal(result.releases,1); assert(!requests.includes(legacy));
      return result;
    });
    await run(browser,'cancel','11:59:52',async ({page,at,state})=>{
      await at(6200);
      await page.evaluate(()=>{
        window.pendingPictures=[];
        window.Image=class extends Image {constructor(...args){super(...args);window.pendingPictures.push(this)}};
      });
      await at(8500);assert(state.held);
      await page.clock.setSystemTime(new Date('2026-12-15T14:00:00+08:00'));
      await page.evaluate(()=>window.dispatchEvent(new Event('pageshow')));
      await wait(160);
      const cancelled=await page.evaluate(()=>pendingPictures.filter(i=>i.src.startsWith('data:image/')&&!i.onload&&!i.onerror).length);
      assert.equal(cancelled,2);
      const result=await page.evaluate(status);
      assert.match(result.bg,/background\.pm\./); assert.equal(result.bg,result.hero);
      return {cancelled,result};
    });
    await run(browser,'legacy','11:58:00',async ({page,at,requests})=>{
      await at(4500);
      const result=await page.evaluate(status);
      assert.equal(result.sceneMode,'legacy'); assert.equal(result.hero,legacy); assert.equal(result.bg,legacy);
      assert(!requests.some(n=>/^(background\.|character\.|lamp_glow|blink_crop|hair_)/.test(n)));
      assert(!result.shown && !result.stamp);
      await page.evaluate(()=>{
        window.calls=0;window.DeviceOrientationEvent.requestPermission=()=>{calls++;return Promise.resolve('granted')};
        document.getElementById('app-entry-primary').click();
      });
      await at(6000);
      assert.equal(await page.evaluate(()=>window.calls),0);
      assert.equal(await page.locator('#app-entry').count(),0);
      return {result,requests};
    });
    await run(browser,'admin','11:59:00',async ({page,until,at})=>{
      await page.evaluate(()=>{
        const get=id=>document.getElementById(id);
        get('add').click();get('first_text').value='你好';get('second_text').value='来了呀';
        get('pair').dispatchEvent(new Event('input'));
      });
      const preview=async()=>{
        await page.evaluate(()=>document.getElementById('preview').click());
        await until(()=>!!document.getElementById('preview-stage').shadowRoot.querySelector('.knock-window'));
        return page.evaluate(()=>['#home-loading-hero','.knock-window'].map(selector=>
          document.getElementById('preview-stage').shadowRoot.querySelector(selector).src.split('/').pop()));
      };
      const first=await preview();
      await page.evaluate(()=>document.getElementById('close-preview').click());
      await at(62000);
      const next=await preview();
      assert.deepEqual(first,[morning,morning]);assert.deepEqual(next,[noon,noon]);
      assert.equal(await page.evaluate(()=>localStorage.getItem('lxm_entry_last_played_at_v2')),null);
      return {first,next};
    });
    if(report)fs.writeFileSync(report,JSON.stringify({build,cases},null,2)+'\n');
  } finally { await browser.close(); }
})().catch(e=>{console.error(e);process.exitCode=1});
