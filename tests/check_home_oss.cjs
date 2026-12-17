// Opt-in smoke test against the local Docker mount and the public TEST bucket.
// node tests/check_home_oss.cjs <aps1-id> <evidence-dir> candidate|live
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { chromium } = require('playwright');
const [build, dir, mode] = process.argv.slice(2);
const endpoint = 'http://localhost:8000/pages/index.html';
const host = 'https://pj4-test.oss-cn-hangzhou.aliyuncs.com/';
const root = 'frontend/static/app-builds/' + build;
assert.match(build, /^aps1-[0-9a-f]{24}$/);
assert.ok(['candidate', 'live'].includes(mode));
const manifest = JSON.parse(fs.readFileSync(root + '/manifest.json'));
assert.equal(manifest.assetEnv, 'test');
const approved = Object.values(manifest.publicAssets).map(item => item.url);
assert.equal(approved.length, 48);
assert(approved.every(url => url.startsWith(host)));
const periods = [
  ['00:00', 'deep', '深夜', 'moon'], ['05:00', 'dawn', '清晨', 'rise'],
  ['08:00', 'day', '上午', 'sun'], ['12:00', 'noon', '中午', 'sun'],
  ['14:00', 'pm', '下午', 'sun'], ['18:00', 'sunset', '傍晚', 'set'],
  ['20:00', 'rain', '晚上', 'moon'],
];
const at = time => new Date('2026-12-15T' + time + ':00+08:00');
const output = { mode, build, endpoint, cold: [] };
const picture = id => approved.find(url => url.includes('/backgrounds/background.' +
  (id === 'rain' ? 'c094490a4d8e' : id + '.')));
const localArt = /\/(?:images\/home-(?:scene|thumbnails)|fonts\/(?:daily-star|ma-shan-zheng))\//;
let browser;

async function open(time, { motion = false, outage = false, width = 390 } = {}) {
  const page = await browser.newPage({ viewport: {width, height: width === 320 ? 568 : 844},
    timezoneId: 'America/New_York', locale: 'zh-CN', reducedMotion: motion ? 'no-preference' : 'reduce',
    serviceWorkers: 'block', isMobile: true, hasTouch: true });
  page.setDefaultTimeout(15000);
  const requests = [], errors = [], hits = [], cached = new Set();
  const network = await page.context().newCDPSession(page);
  await network.send('Network.enable');
  await network.send('Network.setBlockedURLs', { urls: [
    '*/api/h5/visitors/*', ...(outage ? [host + 'h5/*'] : [])
  ] });
  network.on('Network.requestServedFromCache', ({requestId}) => cached.add(requestId));
  network.on('Network.responseReceived', ({requestId, response: r}) => {
    if (approved.includes(r.url)) hits.push([r.url, r.status, !!r.fromDiskCache || cached.has(requestId)]);
  });
  page.on('request', r => requests.push(r.url()));
  page.on('pageerror', err => errors.push(err.message));
  if (mode === 'candidate') {
    await page.route(endpoint, route => route.fulfill({path: root + '/app.html', contentType:'text/html'}));
    await page.route('**/api/**', route => {
      const path = new URL(route.request().url()).pathname;
      const data = {
        '/api/daily-star/scope': {enabled:true, zodiac:true, default_sign:'sagittarius', date:'2026-12-15'},
        '/api/daily-star/today': {available:true, sign:'sagittarius', content:{overview:'今天的星语'}},
        '/api/bgm/catalog': {catalog_version:1, tracks:[]}, '/api/feed/list': {posts:[]},
        '/api/app/entry-copy': {groups:[{id:1,first_text:'早。',second_text:'来了呀。'}]},
      }[path] || {};
      return route.fulfill({json:{code:0, data}});
    });
  }
  await page.clock.install({time:at(time)});
  await page.goto(endpoint, {waitUntil:'domcontentloaded'});
  try {
    await page.waitForFunction(() => window.HomeStartup?.phase === 'ready');
    assert.equal(await page.evaluate(() => AppShell.buildId), build);
    const hero = await page.locator('#home-loading-hero').getAttribute('src');
    const scene = await page.evaluate(() => {
      const el = AppShell.services.entry.scene?.scene;
      return el ? {bg:el.querySelector('.knock-window').src, lamp:!!el.querySelector('.knock-lamp'),
        rain:!!el.querySelector('.knock-rain')} : null;
    });
    if (motion) {
      const skip = page.locator('#app-entry-skip-animation');
      await page.waitForFunction(() => !document.querySelector('#app-entry-skip-animation')?.hidden ||
        document.querySelector('#app-entry-direct')?.disabled === false);
      if (await skip.isVisible()) await skip.click();
    }
    await page.locator('#app-entry-direct').click({timeout:23000});
    await page.waitForFunction(() => !document.getElementById('app-entry'));
    await page.evaluate(async () => {
      for (const img of document.querySelectorAll('.home-scene-core, #linxiaomeng-avatar')) await img.decode();
      await document.fonts.load('20px "Home WenKai"', '林小梦');
      await document.fonts.load('18px "Ma Shan Zheng"', 'Good night');
    });
    return { page, requests, errors, hits, hero, scene };
  } catch (e) {
    console.error({time, errors, hits, phase: await page.evaluate(() => [window.HomeStartup?.phase,
      document.querySelector('#app-entry')?.dataset.phase, document.querySelector('.app-route-error')?.textContent])});
    throw e;
  }
}

async function inspect(page, [time, id, label, icon], local = false) {
  await page.waitForFunction(id => document.querySelector('.h5-home-page')?.dataset.homePeriod === id, id);
  const view = await page.evaluate(() => {
    const get = s => document.querySelector(s);
    const bg = get('.home-scene-background');
    return { label:get('#beijing-period').textContent, time:get('#beijing-time').textContent,
      icon:get('.home-clock-moon').dataset.icon, night:get('#good-night').classList.contains('is-visible'),
      bg:bg.src, width:bg.naturalWidth, character:get('.home-scene-character').src,
      avatar:get('#linxiaomeng-avatar').src, mode:HomeStartup.sceneMode,
      canvas:getComputedStyle(get('.home-scene-environment')).display !== 'none',
      color:getComputedStyle(get('.status-text')).color, count:document.querySelectorAll('.home-scene-background').length };
  });
  assert.equal(view.mode, 'dynamic');
  assert.equal(view.label, label); assert.equal(view.icon, icon);
  assert.equal(view.night, icon === 'moon'); assert.equal(view.canvas, id === 'rain');
  assert.equal(view.count, 1); assert.equal(view.width, 853);
  assert.equal(view.time, time);
  assert.equal(view.color, ['rise','sun'].includes(icon) ? 'rgb(23, 24, 52)' : 'rgb(255, 251, 255)');
  if (local) {
    for (const url of [view.bg, view.character, view.avatar]) assert(url.includes('/app-builds/' + build + '/images/home-'), url);
    assert(view.bg.endsWith(picture(id).split('/').pop()));
  } else {
    assert.equal(view.bg, picture(id));
    assert(approved.includes(view.character)); assert(approved.includes(view.avatar));
  }
  return view;
}

async function jump(page, time) {
  await page.clock.setSystemTime(at(time));
  await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true})));
}

async function cold(period) {
  const [time,id] = period;
  const motion = ['rain','sunset','day','deep'].includes(id);
  const {page,requests,errors,hero,scene,hits} = await open(time,{motion});
  try {
    const view = await inspect(page, period);
    assert.equal(hero, picture(id));
    if (motion) {
      assert.deepEqual(scene,{bg:picture(id),lamp:id !== 'day',rain:id === 'rain'});
      await page.waitForFunction(() => HomeScene.motion.inspect().loaded.includes('blink'));
    }
    assert.deepEqual([...new Set(requests.filter(url => url.includes('/backgrounds/')))], [picture(id)]);
    assert.equal(requests.some(url => url.includes('lamp_glow')),motion && id !== 'day');
    assert(!requests.some(url => localArt.test(url)), requests.filter(url => localArt.test(url)).join(','));
    assert(!requests.some(url => url.includes('lxm-pj.')));
    assert.deepEqual(errors, []);
    const urls = [...new Set(requests.filter(url => approved.includes(url)))];
    assert.equal(urls.filter(url => url.includes('/h5/fonts/')).length,2);
    assert(requests.every(url => !url.startsWith(host+'h5/') || approved.includes(url)));
    assert(hits.filter(([url]) => url.includes('/h5/')).every(([,status]) => status === 200));
    await page.screenshot({path: dir + '/' + mode + '-' + id + '.png'});
    output.cold.push({id,view,hero,scene,urls});
    console.log('OK',time,id,'OSS assets',urls.length);
    if (id === 'rain' && mode === 'live') {
      hits.length = 0;
      await page.reload({waitUntil:'domcontentloaded'});
      await page.waitForFunction(() => window.HomeStartup?.phase === 'ready');
      await page.evaluate(() => document.fonts.ready);
      output.warm = hits.filter(([url]) => url.includes('/h5/'));
      assert(output.warm.some(([url,,cached]) => url === picture(id) && cached), JSON.stringify(output.warm));
    }
  } finally { await page.close(); }
}

async function boundaries() {
  const {page, errors} = await open('04:59', {motion:true});
  await page.clock.fastForward(60000);
  await inspect(page,periods[1]);
  const fade = await page.locator('.home-scene-outgoing').evaluate(el => el.getAnimations()[0].effect.getTiming().duration);
  assert.equal(fade,1200);
  await page.locator('.home-scene-outgoing').waitFor({state:'detached'});
  await page.evaluate(() => HomeScene.current.setMotionEnabled(false));
  await jump(page, '08:00'); await inspect(page,periods[2]);
  assert.equal(await page.locator('.home-scene-outgoing').count(),0);
  await page.evaluate(() => HomeScene.current.setMotionEnabled(true));
  const failed = page.waitForEvent('requestfailed', {predicate:r => r.url() === picture('noon')});
  await page.route(picture('noon'),r=>r.abort());
  await jump(page,'12:00'); await failed;
  assert.equal(await page.locator('#beijing-period').textContent(),'中午');
  assert.equal(await page.locator('.home-scene-background').getAttribute('src'),picture('day'));
  await page.unroute(picture('noon'));
  await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
  await inspect(page,periods[3]);
  for (const period of [...periods.slice(4),periods[0]]) {
    await jump(page,period[0]); await inspect(page,period);
    if (period[1] === 'rain') await page.waitForFunction(() => HomeScene.motion.inspect().environmentFrames > 0);
  }
  assert.equal(await page.evaluate(() => HomeScene.motion.inspect().canvas),null);
  assert.deepEqual(errors,[]);
  output.boundaries = { alignedMinute:true,fade,disabledMotion:true,midnight:true,failedSwitch:'retained',visibleRetry:true };
  await page.close();
  console.log('OK transitions');
}

(async () => {
  browser = await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking']});
  try {
    if (mode === 'candidate') await boundaries();
    for (let i=0; i<periods.length; i+=3) await Promise.all(periods.slice(i,i+3).map(cold));
    const {page, errors, requests} = await open('12:00',{outage:true,width:320});
    output.outage = await inspect(page,periods[3],true);
    assert.equal(await page.locator('.home-scene-outgoing').count(),0);
    assert(requests.filter(url => localArt.test(url)).length <= 7);
    assert.deepEqual(errors,[]);
    await page.screenshot({path:dir + '/' + mode + '-fallback.png'});
    console.log('OK blocked OSS, local fallback');
    fs.writeFileSync(dir+'/'+mode+'-report.json',JSON.stringify(output,null,2)+'\n');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
