const assert = require('node:assert/strict');
const path = require('node:path');
const {setup} = require('./appshell_browser_helpers.cjs');

const art = 'backend/constants/daily_star_tarot/artwork/lxm-night-v1';
const date = '2026-12-09';
const today = {state:'undrawn', date, can_draw:true, card_back:'/cards/back'};
const card = {state:'drawn', date, available:true, direction:'reversed', name:'星星',
  keywords:['希望', '沉静'], meaning:'给自己一点时间，让新的想法慢慢清晰。', inspiration:'留意今天让你感到安心的一件小事。', image:'/cards/face'};

async function check(server, standalone, reduce) {
  const page = await server.browser.newPage({viewport:{width:390,height:844}, hasTouch:true,
    reducedMotion:reduce ? 'reduce' : 'no-preference'});
  page.setDefaultTimeout(5000);
  const errors = [], ids = [];
  page.on('pageerror', e => errors.push(e.message));
  let release, result, loseReply = false;
  const pending = new Promise(resolve => { release = resolve; });
  try {
    await page.addInitScript(() => {
      localStorage.setItem('token', 'test.' + btoa('{"user_id":1}') + '.test');
      window.tarotAnimations = [];
      document.addEventListener('animationstart', e => window.tarotAnimations.push(e.animationName));
    });
    if (standalone) {
      await page.route(url => url.origin === server.origin && /^\/(pages|static)\//.test(url.pathname),
        route => route.fulfill({path:path.join('frontend', new URL(route.request().url()).pathname)}));
    }
    await page.route('**/cards/*', route => route.fulfill({path:path.join(art,
      route.request().url().endsWith('/back') ? 'tarot_back_v1.webp' : 'tarot_major_17_star_v1.webp')}));
    await page.route('**/api/daily-star/me/tarot', async route => {
      if (route.request().method() === 'POST') {
        const id = route.request().postDataJSON().request_id;
        ids.push(id);
        await pending;
        result = {...card, id};
        if (loseReply) {
          loseReply = false;
          return route.abort();
        }
      }
      return route.fulfill({json:{code:0,data:result || today}});
    });
    async function openToday() {
      await page.goto(server.origin + '/pages/xingyu.html?view=tarot');
      if (!standalone) {
        await page.locator('#app-entry-direct').click();
        await page.waitForFunction(() => !AppShell.services.entry.pending);
      }
    }
    await openToday();
    const back = page.locator('.tarot-frame-back');
    const button = page.getByRole('button', {name:'抽取今日卡牌',exact:true});
    await back.waitFor();
    const hit = await back.boundingBox();
    await Promise.all([
      page.waitForRequest(r => r.method() === 'POST' && r.url().endsWith('/me/tarot')),
      reduce ? button.press('Enter') : page.touchscreen.tap(hit.x + hit.width - 4, hit.y + 5)
    ]);
    assert(await button.isDisabled(), 'the lower button must lock immediately');
    await page.touchscreen.tap(hit.x + hit.width / 2, hit.y + hit.height / 2);
    await button.evaluate(node => node.click());
    assert.equal(await page.getByRole('heading', {name:card.name}).count(), 0);
    release();
    const meaning = page.getByText(card.meaning, {exact:true});
    await meaning.waitFor();
    assert.equal(ids.length, 1, 'a tap on each control still spends one draw');
    await page.waitForFunction(() => !document.querySelector('.tarot-flip'));
    const motion = await page.evaluate(() => window.tarotAnimations);
    for (const name of ['tarot-turn', 'tarot-glint']) {
      assert.equal(motion.filter(value => value === name).length, reduce ? 0 : 1, name);
    }
    assert(await page.locator('.tarot-frame-face .star-reversed').isVisible());
    await openToday();
    await meaning.waitFor();
    assert(!(await page.evaluate(() => window.tarotAnimations)).includes('tarot-turn'));
    if (!reduce) {
      result = null;
      await page.route('**/cards/back', r => r.abort(), {times:1});
      await openToday();
      await page.getByRole('button', {name:'重试图片'}).click();
      await page.waitForFunction(() => document.querySelector('.tarot-frame-back img')?.naturalWidth > 0);
      assert.equal(ids.length, 1, 'retrying the card back must not spend a draw');
      await page.route('**/cards/face', r => r.abort(), {times:1});
      await page.route('**/api/daily-star/me/tarot/history/*', r => r.fulfill({json:{code:0,data:result}}));
      await page.getByRole('button', {name:'翻开今日塔罗牌'}).press('Space');
      await meaning.waitFor();
      await page.getByRole('button', {name:'重试图片'}).click();
      await page.waitForFunction(() => document.querySelector('.tarot-frame-face img')?.naturalWidth > 0);
      assert.equal(ids.length, 2, 'retrying the result image must not spend a draw');
      result = null;
      loseReply = true;
      await openToday();
      await button.click();
      await page.getByRole('button', {name:'核对上次抽牌'}).click();
      await meaning.waitFor();
      assert.equal(ids.length, 4);
      assert.equal(ids[2], ids[3], 'an uncertain result must reuse the original request');
    }
    assert.deepEqual(errors, []);
    console.log('PASS', standalone ? 'standalone' : 'shell', reduce ? 'reduced motion / button' : 'flip and glint / card edge');
  } finally {
    release();
    await page.close();
  }
}

(async () => {
  const server = await setup({minimalRoutes:false, api(req,res,url) {
    const data = url.pathname.endsWith('/scope') ? {date, enabled:true, tarot:true, zodiac:true, wish:true, default_sign:'aries'}
      : url.pathname.endsWith('/cleanup') ? {account_id:1,generation:0} : {};
    res.writeHead(200, {'Content-Type':'application/json'});
    res.end(JSON.stringify({code:0,data}));
  }});
  try {
    for (const standalone of [true, false]) {
      for (const reduce of [false, true]) await check(server, standalone, reduce);
    }
  } finally { await server.close(); }
})().catch(error => {console.error(error); process.exitCode = 1;});
