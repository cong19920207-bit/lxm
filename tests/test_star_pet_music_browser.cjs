// Built shell and standalone HTML with a controlled catalog and real, decodable test audio.
const assert = require('node:assert/strict');
const path = require('node:path');
const { setup } = require('./appshell_browser_helpers.cjs');
const { tone } = require('./appshell_audio_fixtures.cjs');

const date = '2026-12-03';
const card = { id:'00000000-0000-4000-8000-000000000001', date, available:true,
  name:'月亮', direction:'upright', meaning:'测试解读', inspiration:'测试提示' };
const wish = { id:1, body:'测试心愿', status:'pending', created_at:date, archived:false };
const tracks = ['a', 'b'].map(id => ({ id, name:'测试曲 ' + id, audio_url:'https://bgm-fixture.invalid/' + id + '.wav',
  duration_seconds:2, media_version:'1', cover_version:null, cover_url:null }));
const reading = { date, available:true, content:{text:'测试星语'} };
const data = {
  '/api/bgm/catalog':{catalog_version:1, default_track_id:'a', tracks},
  '/api/daily-star/scope':{ enabled:true, zodiac:true, wish:true, tarot:true, date, default_sign:'aries' },
  '/api/daily-star/today':reading, ['/api/daily-star/history/' + date]:reading,
  '/api/daily-star/history':{ list:[], total:0 }, '/api/daily-star/me/sign':{sign:'aries'},
  '/api/daily-star/me/cleanup':{account_id:1, generation:1},
  '/api/daily-star/me/tarot':{...card, state:'drawn'}, '/api/daily-star/me/tarot/history':{list:[card], total:1},
  ['/api/daily-star/me/tarot/history/' + card.id]:card,
  '/api/daily-star/me/wishes':{list:[wish], total:1, summary:{pending:1, realized:0}}, '/api/daily-star/me/wishes/1':wish,
  '/api/pet/intro':{adoption_enabled:true}
};

async function dragDisc(page, disc, {centerX, top, grabX, left}) {
  const start = await disc.boundingBox();
  const dropX = centerX - start.width / 2;
  await page.mouse.move(start.x + grabX, start.y + 12);
  await page.mouse.down();
  await page.mouse.move(dropX + grabX, top + 12, {steps:8});
  const moving = await disc.boundingBox();
  assert(Math.abs(moving.x - dropX) < 1 && Math.abs(moving.y - top) < 1, 'disc follows the grab point on both axes');
  await page.mouse.up();
  const docked = await disc.boundingBox();
  const {width} = page.viewportSize();
  assert(left ? docked.x < 32 : docked.x + docked.width > width - 32, 'side follows the center of the disc');
  assert(Math.abs(docked.y - top) < 1, 'release keeps the chosen height');
  assert.equal(await disc.getAttribute('aria-expanded'),'false','drag is not a tap');
}

async function touchDisc(page, disc) {
  const input = await page.context().newCDPSession(page);
  const touch = (type, x, y) => input.send('Input.dispatchTouchEvent', {
    type, touchPoints: x === undefined ? [] : [{x, y}]
  });
  try {
    const start = await disc.boundingBox();
    for (const finish of ['touchCancel', 'touchEnd']) {
      await touch('touchStart', start.x + 24, start.y + 24);
      await touch('touchMove', 104, 166);
      const held = await disc.boundingBox();
      assert(Math.abs(held.x + 24 - 104) < 1 && Math.abs(held.y + 24 - 166) < 1);
      await touch(finish);
      const end = await disc.boundingBox();
      if (finish === 'touchCancel') {
        assert.equal(end.x, start.x);
        assert.equal(end.y, start.y);
        // A canceled touch need not produce a click. All later activations are independent.
        await disc.press('Enter');
        assert.equal(await disc.getAttribute('aria-expanded'),'true');
        await disc.press('Space');
        assert.equal(await disc.getAttribute('aria-expanded'),'false');
        await page.touchscreen.tap(end.x+24,end.y+24);
        assert.equal(await disc.getAttribute('aria-expanded'),'true');
        await page.locator('.bgm-bubble-collapse').click();
      } else {
        assert(end.x < 32 && Math.abs(end.y - held.y) < 1);
        assert.equal(await disc.getAttribute('aria-expanded'),'false');
      }
    }
  } finally { await input.detach(); }
}

const painted = page => page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
const savedBubbleState = page => page.evaluate(() => {
  const {bubble, intent} = JSON.parse(sessionStorage.getItem('lxm_bgm_session_v1'));
  return {bubble, intent};
});

async function checkNarrowPanel(page, disc) {
  const input = await page.context().newCDPSession(page);
  const buttons = page.locator('.bgm-bubble-controls button');
  const viewport = page.viewportSize();
  const zoom = async scale => {
    await input.send('Emulation.setPageScaleFactor', {pageScaleFactor:scale});
    await painted(page);
  };
  const intent = () => page.evaluate(() => (window.AppShell?.services.audio || window.BgmPage.getCurrent()).state().intent);
  const before = await intent();
  try {
    for (const scale of [1, 1.625, 1.75, viewport.width/219, viewport.width/216, viewport.width/211]) {
      await zoom(scale);
      assert(await disc.isVisible(), 'collapsed disc must be available at ' + Math.round(viewport.width/scale) + ' CSS px');
      for (const [side, height] of [['ArrowLeft','ArrowUp'], ['ArrowRight','ArrowDown']]) {
        await disc.press(side);
        for (let i=0; i<10; i++) await page.keyboard.press(height);
        await disc.press('Enter');
        const boxes = await buttons.evaluateAll(nodes => nodes.map(node => {
          const r = node.getBoundingClientRect(), v = visualViewport;
          const hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
          return {x:r.x, y:r.y, w:r.width, h:r.height, hit:node.contains(hit),
            inside:r.left >= v.offsetLeft && r.right <= v.offsetLeft + v.width &&
              r.top >= v.offsetTop && r.bottom <= v.offsetTop + v.height};
        }));
        assert.equal(boxes.length,4);
        assert(boxes.every(b => b.w===44 && b.h===44 && b.inside && b.hit),
          'all four 44px buttons must be in view and hittable: ' + JSON.stringify({scale,side,boxes}));
        const [a,b,c,d] = boxes;
        assert(a.y===b.y && c.y===d.y);
        if (scale===1) assert(a.y===d.y && a.x<b.x && b.x<c.x && c.x<d.x);
        else assert(a.x===c.x && b.x===d.x && a.x<b.x && a.y<c.y, 'two rows in original reading order');
        await page.locator('.bgm-bubble-collapse').click();
        assert.equal(await disc.getAttribute('aria-expanded'),'false');
        assert.equal(await intent(),before);
      }
    }
    // Use a 1:1 viewport to exercise an exact fit without pinch-zoom rounding.
    await zoom(1);
    await page.setViewportSize({...viewport, width:210});
    await painted(page);
    await disc.press('Enter');
    const controls = page.locator('.bgm-bubble-controls');
    const exact = await buttons.evaluateAll(nodes => nodes.map(node => node.getBoundingClientRect().toJSON()));
    assert.equal((await controls.boundingBox()).width,88);
    assert(exact.every(r => r.width===44 && r.height===44));
    assert(exact[0].right===exact[1].left && exact[0].bottom===exact[2].top && exact[2].right===exact[3].left);
    await page.setViewportSize({...viewport, width:209});
    await disc.waitFor({state:'hidden'});
    await page.setViewportSize(viewport);
    await zoom(viewport.width/219);
    for (const expanded of [false,true]) {
      await disc.waitFor();
      if (expanded) await disc.press('Enter');
      assert.equal(await disc.getAttribute('aria-expanded'),String(expanded));
      const saved = await savedBubbleState(page);
      await zoom(viewport.width/195);
      await disc.waitFor({state:'hidden'});
      await zoom(viewport.width/219);
      await disc.waitFor();
      assert.equal(await disc.getAttribute('aria-expanded'),'false');
      await disc.press('Enter');
      await page.locator('.bgm-bubble-collapse').click();
      assert.deepEqual(await savedBubbleState(page),saved);
    }
  } finally {
    await page.setViewportSize(viewport);
    await input.send('Emulation.setPageScaleFactor', {pageScaleFactor:1});
    await input.detach();
  }
  await disc.waitFor();
  assert.equal(await intent(),before);
}

async function checkShortPanel(page, disc) {
  const viewport = page.viewportSize();
  const input = await page.context().newCDPSession(page);
  const resize = async (width,height) => { await page.setViewportSize({width,height}); await painted(page); };
  const panel = page.locator('.bgm-bubble-actions');
  try {
    for (const side of ['ArrowLeft','ArrowRight']) {
      await resize(219,490);
      await disc.press(side);
      const saved = await savedBubbleState(page);
      for (const startOpen of [false,true]) {
        if (startOpen) await disc.press('Enter');
        await resize(219,221);
        assert.equal(await disc.isVisible(),false,'no docked entry when the panel is 1px too tall');
        assert.equal(await panel.isVisible(),false);
        await resize(219,222);
        await disc.waitFor();
        assert.equal(await disc.getAttribute('aria-expanded'),'false');
        await disc.press('Enter');
        assert.equal((await panel.boundingBox()).height,130);
        assert(await panel.locator('button').evaluateAll(nodes => nodes.length===4 && nodes.every(node => {
          const r=node.getBoundingClientRect();
          return r.width===44 && r.height===44 && node.contains(document.elementFromPoint(r.x+22,r.y+22));
        })), 'all buttons hittable at the exact height');
        await page.getByRole('button',{name:'收起音乐控制'}).click();
        assert.deepEqual(await savedBubbleState(page),saved);
      }
    }
    await resize(390,351);
    await input.send('Emulation.setPageScaleFactor',{pageScaleFactor:390/219});
    await painted(page);
    assert.equal(await disc.isVisible(),false,'visual viewport about 219x197');
    await resize(390,844);
    await disc.waitFor();
  } finally {
    await input.send('Emulation.setPageScaleFactor',{pageScaleFactor:1});
    await input.detach();
    await page.setViewportSize(viewport);
  }
}

async function checkDelayedRelease(page, disc, pointerType, {interleaved=false,legacyClick=false}={}) {
  await disc.press('ArrowLeft');
  const saved = await savedBubbleState(page);
  const start = await disc.boundingBox();
  const x = start.x+24, y = start.y+24;
  const input = await page.context().newCDPSession(page);
  const touch = (type,x,y) => input.send('Input.dispatchTouchEvent',{type,touchPoints:x===undefined?[]:[{x,y}]});
  const pointer = pointerType==='touch' ? {
    down:() => touch('touchStart',x,y), move:to => touch('touchMove',to,y),
    up:() => touch('touchEnd'), tap:() => page.touchscreen.tap(x,y)
  } : {
    down:async () => { await page.mouse.move(x,y); await page.mouse.down(); }, move:to => page.mouse.move(to,y),
    up:() => page.mouse.up(), tap:() => page.mouse.click(x,y)
  };
  const events = await disc.evaluateHandle((el,legacyClick) => {
    const observed = {clicks:[], releases:[], controller:new AbortController()};
    el.addEventListener('gotpointercapture', e => { observed.id = e.pointerId; }, {once:true});
    el.addEventListener('lostpointercapture', () => { observed.lost = true; }, {once:true});
    document.addEventListener('pointerup', e => observed.releases.push(e.pointerId),
      {capture:true,signal:observed.controller.signal});
    el.addEventListener('click', e => {
      if (!e.isTrusted || e.detail===0) return;
      observed.clicks.push({type:e.pointerType,id:e.pointerId});
      if (legacyClick) {
        e.stopImmediatePropagation();
        el.dispatchEvent(new MouseEvent('click',{bubbles:true,detail:e.detail}));
      }
    }, {capture:true,signal:observed.controller.signal});
    return observed;
  },legacyClick);
  try {
    await pointer.down();
    await pointer.move(x+9);
    assert(Math.abs((await disc.boundingBox()).x-start.x-9)<1,'the disc actually dragged');
    const {id} = await events.jsonValue();
    assert(Number.isInteger(id),'pointer capture was established');
    await disc.evaluate((el,id) => el.releasePointerCapture(id),id);
    await pointer.move(x+10);
    assert((await events.jsonValue()).lost,'capture was lost while still pressed');
    assert.deepEqual(await disc.boundingBox(),start,'capture loss restores the committed position');
    if (interleaved) {
      if (pointerType==='touch') await page.mouse.click(x,y);
      else await page.touchscreen.tap(x,y);
      assert.equal(await disc.getAttribute('aria-expanded'),'true','the other pointer opens the panel');
    } else {
      await new Promise(resolve => setTimeout(resolve,680));
    }
    await pointer.up();
    await painted(page);
    const {clicks,releases} = await events.jsonValue();
    assert.equal(releases.at(-1),id,'the canceled pointer actually lifted');
    if (interleaved) {
      assert.equal(clicks[0].type,pointerType==='mouse'?'touch':'mouse');
      assert.notEqual(clicks[0].id,id);
    }
    // Chrome may omit the mouse click after an intervening touch tap.
    const canceledClicks = interleaved ? clicks.slice(1) : clicks;
    if (!(interleaved && pointerType==='mouse' && !canceledClicks.length)) {
      assert.deepEqual(canceledClicks,[{type:pointerType,id}]);
    }
    assert.equal(await disc.getAttribute('aria-expanded'),String(interleaved),pointerType+' canceled release must not toggle the panel');
    assert.deepEqual(await savedBubbleState(page),saved);
    await pointer.tap();
    assert.equal(await disc.getAttribute('aria-expanded'),String(!interleaved),'a fresh tap toggles once');
    if (!interleaved) await page.locator('.bgm-bubble-collapse').click();
  } finally {
    await events.evaluate(s => s.controller.abort());
    await events.dispose();
    await input.detach();
  }
}

async function checkRegrab(page, disc) {
  const input = await page.context().newCDPSession(page);
  const touch = (type,x,y) => input.send('Input.dispatchTouchEvent',{type,touchPoints:x===undefined?[]:[{x,y}]});
  const bubble = page.locator('.bgm-bubble');
  const saved = () => page.evaluate(() => JSON.parse(sessionStorage.getItem('lxm_bgm_session_v1')).bubble);
  await page.emulateMedia({reducedMotion:'no-preference'});
  try {
    for (const finish of ['drag','tap','cancel','lost-capture','pending-capture']) {
      await disc.press('ArrowRight');
      // Slow the real snap to allow the browser driver to press the moving target.
      await bubble.evaluate(el => el.addEventListener('pointerup', () => {
        const animation = el.getAnimations()[0];
        animation.playbackRate = 0.08; animation.currentTime = 60;
      }, {once:true}));
      const start = await disc.boundingBox();
      await touch('touchStart',start.x+24,start.y+24);
      await touch('touchMove',170,330);
      await touch('touchEnd');
      const committed = await saved();
      assert.equal(committed.x,0);
      const measurement = await disc.evaluateHandle(el => {
        const result = {};
        el.addEventListener('pointerdown', e => {
          result.running = el.parentElement.getAnimations().some(a => a.playState === 'running');
          result.before = el.getBoundingClientRect().x;
          result.grabX = e.clientX - result.before; result.id = e.pointerId;
        }, {capture:true,once:true});
        el.addEventListener('pointerdown', () => { result.after = el.getBoundingClientRect().x; }, {once:true});
        return result;
      });
      const moving = await disc.boundingBox();
      await touch('touchStart',moving.x+24,moving.y+24);
      const sample = await measurement.jsonValue();
      await measurement.dispose();
      assert(sample.running && Math.abs(sample.after-sample.before)<=1,'regrab must hold the displayed disc: '+JSON.stringify(sample));
      await page.evaluate(() => window.dispatchEvent(new Event('resize')));
      await painted(page);
      assert(Math.abs((await disc.boundingBox()).x-sample.before)<=1,'layout refresh while held');
      if (finish==='drag') {
        await touch('touchMove',275,390);
        assert(Math.abs((await disc.boundingBox()).x-(275-sample.grabX))<=1,'second drag keeps the grab offset');
        await touch('touchEnd');
        assert.equal((await saved()).x,1);
      } else if (finish==='tap') {
        await touch('touchEnd');
        await page.locator('.bgm-bubble-actions').waitFor();
        assert.deepEqual(await saved(),committed);
      } else if (finish==='cancel') {
        await touch('touchCancel');
      } else {
        if (finish==='lost-capture') await touch('touchMove',moving.x+25,moving.y+24);
        await disc.evaluate((el,id) => el.releasePointerCapture(id),sample.id);
        await touch('touchMove',275,390);
        await touch('touchEnd');
      }
      await page.waitForFunction(() => document.querySelector('.bgm-bubble').getAnimations().every(a => a.playState==='finished'),
        null, {timeout:4000}).catch(() => { throw new Error('snap did not settle after '+finish); });
      if (finish==='tap') await page.getByRole('button',{name:'收起音乐控制'}).click();
      assert.equal(await disc.getAttribute('aria-expanded'),'false');
      if (finish!=='drag') {
        assert.deepEqual(await saved(),committed);
        assert((await disc.boundingBox()).x<32,'returns to the committed left edge');
      }
    }
  } finally {
    await input.detach();
    await page.emulateMedia({reducedMotion:'reduce'});
  }
}

async function scenario(server, standalone) {
  const page = await server.browser.newPage({viewport:{width:390,height:844}, reducedMotion:'reduce', hasTouch:true});
  page.setDefaultTimeout(6000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  try {
    await page.addInitScript(() => {
      for (const key of ['fade','autoplay']) localStorage.setItem('lxm_bgm_' + key + '_enabled',JSON.stringify({version:1,value:false,revision:1}));
    });
    if (standalone) {
      await page.route(url => url.origin === server.origin && /^\/(pages|static)\//.test(url.pathname),
        route => route.fulfill({path:path.join('frontend', new URL(route.request().url()).pathname)}));
    }
    await page.route('https://bgm-fixture.invalid/**', route => route.fulfill({
      contentType:'audio/wav', headers:{'Access-Control-Allow-Origin':'*'}, body:tone()
    }));
    async function visit(target) {
      if (standalone || page.url() === 'about:blank') {
        await page.goto(server.origin + target);
        if (!standalone) await page.locator('#app-entry-direct').click();
      } else {
        const result = await page.evaluate(url => AppShell.router.navigate(url), target);
        assert.equal(result.status, 'committed');
      }
    }
    const disc = page.locator('.bgm-bubble .bgm-record');
    const status = page.locator('.bgm-bubble-status');
    await visit('/pages/pet.html');
    await disc.click();
    await page.getByRole('button',{name:'收起音乐控制'}).click();
    await page.getByRole('button',{name:'登录后，接它回家'}).click();
    await page.locator('#auth-login-modal.is-open').waitFor();
    await disc.waitFor({state:'hidden'});
    await page.locator('#auth-login-modal .auth-modal-close').click();
    await disc.waitFor();
    // On a 390px viewport the pointer ends on the opposite half from the disc center.
    await dragDisc(page,disc,{centerX:190, top:260, grabX:40, left:true});
    await visit('/pages/xingyu.html?view=wishes');
    await page.locator('.wish-guest').waitFor();
    assert((await disc.boundingBox()).x < 32,'left docking survives a page change');
    await disc.click();
    const leftPanel = await page.locator('.bgm-bubble-actions').boundingBox();
    const leftDisc = await disc.boundingBox();
    assert(leftPanel.x > leftDisc.x + leftDisc.width && leftPanel.x + leftPanel.width <= 390);
    await dragDisc(page,disc,{centerX:200, top:580, grabX:6, left:false});
    await disc.click();
    const rightPanel = await page.locator('.bgm-bubble-actions').boundingBox();
    assert(rightPanel.x >= 0 && rightPanel.x + rightPanel.width < (await disc.boundingBox()).x);
    await page.getByRole('button',{name:'收起音乐控制'}).click();
    await touchDisc(page,disc);
    await checkNarrowPanel(page,disc);
    for (const pointerType of ['mouse','touch']) await checkDelayedRelease(page,disc,pointerType);
    for (const pointerType of ['touch','mouse']) await checkDelayedRelease(page,disc,pointerType,{interleaved:true});
    await checkDelayedRelease(page,disc,'touch',{interleaved:true,legacyClick:true});
    await checkRegrab(page,disc);
    await page.evaluate(() => localStorage.setItem('token','fixture.' + btoa(JSON.stringify({user_id:1})) + '.signature'));
    await page.reload();
    if (!standalone) await page.locator('#app-entry-direct').click();
    await page.locator('.wish-book').waitFor();
    const screens = [
      ['', '.z-home'], ['?choose=sign', '.z-choose'], ['?view=detail', '.z-fallback'],
      ['?view=history', '.z-history'], ['?view=history&choose=filter', '.z-filter'],
      ['?view=history-detail&day=' + date, '.z-fallback'], ['?view=tarot', '.tarot-reading'],
      ['?view=tarot-history', '.tarot-history'], ['?view=tarot-record&id=' + card.id, '.tarot-reading'],
      ['?view=wishes', '.wish-book'], ['?view=wish&id=1', '.wish-detail']
    ];
    for (const [query, selector] of screens) {
      await visit('/pages/xingyu.html' + query);
      await page.locator(selector).waitFor();
      await disc.click();
      await page.getByRole('button',{name:'收起音乐控制'}).click();
      assert.equal(await disc.count(), 1);
      if (query==='?view=history') await checkShortPanel(page,disc);
    }
    await page.getByRole('button',{name:'归档',exact:true}).click();
    const dialog = page.locator('.wish-sheet[open]');
    await dialog.waitFor();
    await disc.waitFor({state:'hidden'});
    await dialog.getByRole('button',{name:'取消'}).click();
    await disc.click();
    await page.getByRole('button',{name:'播放音乐',exact:true}).click();
    await status.filter({hasText:'正在播放'}).waitFor();
    if (standalone) {
      await page.getByRole('button',{name:'暂停音乐'}).click();
      await status.filter({hasText:'已暂停'}).waitFor();
    } else {
      await page.evaluate(() => { window.starPlayer = AppShell.services.audio.player; });
    }
    await visit('/pages/pet.html');
    await page.locator('.intro-page').waitFor();
    await disc.click();
    if (!standalone) {
      assert(await page.evaluate(() => window.starPlayer === AppShell.services.audio.player));
      await status.filter({hasText:'正在播放'}).waitFor();
      await page.getByRole('button',{name:'暂停音乐'}).click();
    }
    await status.filter({hasText:'已暂停'}).waitFor();
    await page.getByRole('button',{name:'播放音乐',exact:true}).click();
    await status.filter({hasText:'正在播放'}).waitFor();
    await page.getByRole('button',{name:'暂停音乐'}).click();
    await status.filter({hasText:'已暂停'}).waitFor();
    const title = page.locator('.bgm-bubble-title');
    const before = await title.innerText();
    await page.getByRole('button',{name:'下一首'}).click();
    await title.filter({hasText:before.endsWith('a') ? '测试曲 b' : '测试曲 a'}).waitFor();
    assert.equal(await status.innerText(),'已暂停');
    await page.getByRole('button',{name:'关闭本次音乐'}).click();
    await disc.waitFor({state:'detached'});
    await visit('/pages/xingyu.html?view=history');
    await page.locator('.z-history').waitFor();
    assert.equal(await disc.count(),0);
    assert.deepEqual(errors,[]);
    console.log('PASS', standalone ? 'standalone' : 'shell', 'panel width/height boundaries and recovery, delayed and interleaved mouse/touch releases, legacy clicks, snap regrab, 11 star views and playback state');
  } finally { await page.close(); }
}

async function main() {
  const server = await setup({minimalRoutes:false, api(req,res,url) {
    res.writeHead(200,{'Content-Type':'application/json'});
    res.end(JSON.stringify({code:0, data:data[url.pathname] ?? null}));
  }});
  try {
    await scenario(server,false);
    await scenario(server,true);
  } finally { await server.close(); }
}
if (require.main===module) main().catch(error => { console.error(error); process.exitCode=1; });
module.exports = {checkNarrowPanel, checkShortPanel, checkDelayedRelease, checkRegrab};
