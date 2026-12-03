const assert=require('node:assert/strict'),fs=require('node:fs'),{setup}=require('./appshell_browser_helpers.cjs');

const tokenFor = id => 'fixture.' + Buffer.from(JSON.stringify({user_id:id})).toString('base64') + '.signature';
const accounts = { petowner:tokenFor(1), firstpet:tokenFor(2) };
const dog = {pet_id:'fixture',name:'小满',stage:'puppy',age_days:30,life_days:1,record_version:2,values:{energy:80},interactions_enabled:false};

async function serveApi(req, res, url) {
  res.setHeader('Content-Type', 'application/json');
  let data = null;
  if (url.pathname === '/api/auth/login' && req.method === 'POST') {
    let body = '';
    for await (const chunk of req) body += chunk;
    data = {token:accounts[JSON.parse(body).username]};
  } else if (url.pathname === '/api/pet/intro') {
    data = {adoption_enabled:true};
  } else if (url.pathname === '/api/pet/me') {
    if (req.headers.authorization === 'Bearer ' + accounts.petowner) data = dog;
    else if (req.headers.authorization !== 'Bearer ' + accounts.firstpet) {
      res.writeHead(401);
      return res.end(JSON.stringify({code:401, data:null}));
    }
  } else if (url.pathname === '/api/feed/list') data = {posts:[]};
  res.end(JSON.stringify({code:0, data}));
}

async function logInFromPet(page, username) {
  const url = page.url();
  const begin = page.getByRole('button', {name:'登录后，接它回家'});
  const dialog = page.getByRole('dialog', {name:'登录后，她就能记住你了'});
  await begin.click();
  await page.waitForFunction(() => location.pathname === '/pages/login.html' || document.querySelector('#auth-login-modal.is-open'));
  assert.equal(page.url(), url, 'the adoption button must keep the visitor on the pet page');
  await dialog.getByRole('button', {name:/暂不登录/}).click();
  await dialog.waitFor({state:'hidden'});
  assert.equal(page.url(), url);
  await begin.click();
  await page.waitForFunction(() => document.activeElement?.id === 'auth-modal-login-username');
  await dialog.locator('#auth-modal-login-username').fill(username);
  await dialog.locator('#auth-modal-login-password').fill('Fixture123');
  await dialog.getByRole('button', {name:'登录并继续'}).click();
  await dialog.waitFor({state:'hidden'});
  assert.equal(page.url(), url);
}

async function checkLoginBoundary(s, route, scenario) {
  const page = await s.browser.newPage({viewport:{width:390,height:844}, reducedMotion:'reduce'});
  page.setDefaultTimeout(10000);
  let release;
  const held = new Promise(resolve => { release = resolve; });
  try {
    await page.goto(s.origin + route);
    if (route === '/pages/pet.html') await page.locator('#app-entry-direct').click();
    const guest = page.getByRole('button', {name:'登录后，接它回家'});
    await guest.click();
    const dialog = page.getByRole('dialog', {name:'登录后，她就能记住你了'});
    await dialog.locator('#auth-modal-login-username').fill('petowner');
    await dialog.locator('#auth-modal-login-password').fill('Fixture123');
    const submit = dialog.getByRole('button', {name:'登录并继续'});
    if (scenario === 'cancel' || scenario === 'switch') {
      await page.route('**/api/auth/login', async intercepted => {
        await held;
        await intercepted.fulfill({json:{code:0,data:{token:accounts.petowner}}});
      });
      const submitted = page.waitForRequest('**/api/auth/login');
      const settled = new Promise(resolve => {
        const complete = request => { if (request.url().endsWith('/api/auth/login')) resolve(); };
        page.on('requestfailed', complete);
        page.on('requestfinished', complete);
      });
      await submit.click();
      await submitted;
      if (scenario === 'cancel') await dialog.getByRole('button', {name:/暂不登录/}).click();
      else await dialog.getByRole('button', {name:'注册账号'}).click();
      release();
      await settled;
      await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
      assert.equal(await page.evaluate(() => localStorage.getItem('token')), null, 'abandoned login stored a token');
      if (scenario === 'cancel') await guest.click();
      else await page.getByRole('dialog', {name:'创建账号，继续陪伴'}).getByRole('button', {name:'返回登录'}).click();
      await dialog.getByRole('button', {name:'登录并继续'}).waitFor();
    } else {
      let reads = 0;
      const status = scenario === 'expired' ? 401 : 503;
      if (scenario === 'expired' && route === '/pages/pet.html') {
        await page.evaluate(() => {
          window.petRouteErrorShown = false;
          new MutationObserver(records => {
            if (records.some(record => record.target.classList?.contains('app-route-error'))) window.petRouteErrorShown = true;
          }).observe(document.getElementById('app-root'), {subtree:true, attributes:true, attributeFilter:['class']});
        });
      }
      await page.route('**/api/pet/me', intercepted => {
        reads++;
        return intercepted.fulfill({status, json:{code:status,data:null}});
      });
      const profile = page.waitForResponse('**/api/pet/me');
      await submit.click();
      await profile;
      await dialog.waitFor({state:'hidden'});
      if (scenario === 'expired') {
        await guest.waitFor();
        assert.equal(await page.evaluate(() => localStorage.getItem('token')), null);
        assert.equal(new URL(page.url()).pathname, route);
        if (route === '/pages/pet.html') assert.equal(await page.evaluate(() => petRouteErrorShown), false, '401 should silently restore the guest view');
      } else {
        await page.getByRole('button', {name:'重新读取'}).waitFor();
        await page.locator('[data-pet-root] header button').click();
        await page.waitForURL('**/pages/index.html', {timeout:4000});
        assert.equal(await page.getByRole('button', {name:'认识它，准备接回家'}).count(), 0);
      }
      assert.equal(reads, 1);
    }
  } finally { release(); await page.close(); }
}

async function checkProfileRecovery(s, route, scenario) {
  const page = await s.browser.newPage({viewport:{width:390,height:844}, reducedMotion:'reduce'});
  page.setDefaultTimeout(8000);
  let release;
  const held = new Promise(resolve => { release = resolve; });
  const pending = {name:'小满',request_key:'existing-adoption'};
  try {
    async function enterPet() {
      await page.goto(s.origin + route);
      if (route === '/pages/pet.html') await page.locator('#app-entry-direct').click();
    }
    await enterPet();
    await page.getByRole('button', {name:'登录后，接它回家'}).waitFor();
    let profileReads = 0, flagReads = 0, resultReads = 0;
    if (scenario === 'slow-profile') {
      await page.evaluate(() => {
        const open = window.openLoginModal;
        window.petLoginCallbacks = 0;
        window.openLoginModal = options => open({...options,onSuccess:() => {
          window.petLoginCallbacks++;
          return options.onSuccess();
        }});
      });
    }
    await page.route('**/api/pet/me', async request => {
      profileReads++;
      if (scenario === 'slow-profile') await held;
      await request.fulfill({json:{code:0,data:scenario === 'slow-profile' ? dog : null}});
    });
    if (scenario === 'unknown-flag') {
      await page.route('**/api/pet/intro', request => {
        flagReads++;
        return flagReads === 1
          ? request.fulfill({status:503,json:{code:-1,data:null}})
          : request.fulfill({json:{code:0,data:{adoption_enabled:true}}});
      });
    }
    if (scenario === 'pending-adoption') {
      await page.evaluate(value => sessionStorage.setItem('pet-adoption:1', JSON.stringify(value)), pending);
      await page.route('**/api/pet/adoption-result', request => {
        resultReads++;
        return resultReads === 1
          ? request.fulfill({status:503,json:{code:-1,data:null}})
          : request.fulfill({json:{code:0,data:null}});
      });
    }
    await logInFromPet(page, 'petowner');
    if (scenario === 'slow-profile') {
      // Hold the profile reply until the accepted login has restored the current page.
      await page.waitForFunction(() => window.petLoginCallbacks === 1);
      await page.getByText('正在打开它的房间…', {exact:true}).waitFor();
      release();
      await page.getByRole('button', {name:'查看小满的档案'}).waitFor();
      assert.equal(await page.evaluate(() => window.petLoginCallbacks), 1);
      assert.equal(profileReads, 1);
    } else if (scenario === 'unknown-flag') {
      const retry = page.getByRole('button', {name:'重新读取领养状态'});
      await retry.waitFor();
      const begin = page.getByRole('button', {name:'认识它，准备接回家'});
      assert.equal(await begin.count(), 0);
      await retry.click();
      await begin.click();
      await page.getByRole('textbox', {name:'它的名字'}).waitFor();
      assert.equal(flagReads, 2);
      assert.equal(profileReads, 1);
    } else {
      await page.getByText('暂时没能确认，请稍后再查询。', {exact:true}).waitFor();
      await page.getByRole('button', {name:'返回 LXM 主页'}).click();
      await page.waitForURL('**/pages/index.html');
      assert.deepEqual(await page.evaluate(() => JSON.parse(sessionStorage.getItem('pet-adoption:1'))), pending);
      await enterPet();
      await page.getByRole('button', {name:'确认领养，接它回家'}).waitFor();
      assert.equal(resultReads, 2);
      assert.equal(profileReads, 0);
    }
  } finally {
    release();
    await page.close();
  }
}

const returnVisit = {
  id:'return', absence_id:'absence', coverage_end:'2026-11-30T12:00:00+08:00',
  show_intro:true, welcome:'回来啦，来看看它。',
  highlights:[{event_id:'growth', title:'它又长大了一点', source:'rule_settlement'}],
  past_body:'离开期间的记录已保存。', current_body:'回来后一起玩了球。',
};

async function withPendingReturn(s, route, check, reloadWithSavedAction) {
  const context = await s.browser.newContext({viewport:{width:390,height:844}, hasTouch:true, reducedMotion:'reduce'});
  const page = await context.newPage();
  page.setDefaultTimeout(5000);
  let release, delivered, profileReads = 0, returnRequests = 0;
  const held = new Promise(resolve => { release = resolve; });
  const delivery = new Promise(resolve => { delivered = resolve; });
  const room = page.locator('[data-pet-root]');
  try {
    await page.route('**/api/pet/me', request => {
      if (request.request().headers().authorization === 'Bearer ' + accounts.firstpet)
        return request.fulfill({json:{code:0, data:null}});
      profileReads++;
      return profileReads === 1
        ? request.fulfill({status:503, json:{code:503, data:null}})
        : request.fulfill({json:{code:0, data:{...dog, interactions_enabled:true}}});
    });
    await page.route('**/api/pet/returns/entry', async request => {
      returnRequests++;
      await held;
      try {
        await request.fulfill({json:{code:0, data:{
          ...returnVisit, pet:{...dog, interactions_enabled:true, record_version:3},
        }}});
      } finally { delivered(); }
    });
    await page.goto(s.origin + route);
    if (route === '/pages/pet.html') await page.locator('#app-entry-direct').click();
    await logInFromPet(page, 'petowner');
    const started = page.waitForRequest('**/api/pet/returns/entry');
    if (reloadWithSavedAction) await reloadWithSavedAction(page);
    else await page.getByRole('button', {name:'重新读取', exact:true}).click();
    await started;
    async function deliver({aborted=false} = {}) {
      const received = aborted ? delivery : page.waitForEvent('requestfinished', {
        predicate:request => request.url().endsWith('/api/pet/returns/entry'),
      });
      release();
      await received;
      await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done))));
    }
    await check(page, room, deliver);
    assert.equal(profileReads, 2);
    assert.equal(returnRequests, 1);
  } finally {
    release();
    await context.close();
  }
}

async function checkReviewContentsAndClose(page, room, origin) {
  let release;
  const held = new Promise(resolve => { release = resolve; });
  await page.route('**/api/pet/returns/return', async request => {
    await held;
    await request.fulfill({json:{code:0, data:{...returnVisit, show_intro:false}}});
  });
  try {
    const details = page.waitForRequest('**/api/pet/returns/return');
    await room.getByRole('button', {name:'看看这段时间'}).click();
    await details;
    assert.deepEqual(await room.getByLabel('这段时间的近况').getByRole('listitem').allTextContents(), ['它又长大了一点 · 规则记录']);
    await room.getByText(returnVisit.past_body, {exact:true}).waitFor();
    await room.getByText(returnVisit.current_body, {exact:true}).waitFor();
    const close = room.getByRole('button', {name:'收起回顾'});
    const box = await close.boundingBox();
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.down();
    const received = page.waitForEvent('requestfinished', {predicate:req => req.url().endsWith('/api/pet/returns/return')});
    release();
    await received;
    await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done))));
    await page.mouse.up();
    assert.equal(await room.getAttribute('data-route'), origin, 'a detail refresh interrupted the close button');
  } finally { release(); }
}

async function checkRoomNavigationDuringReturn(s, route, destination) {
  await withPendingReturn(s, route, async (page, room, deliver) => {
    if (destination === 'exit') {
      await page.getByRole('button', {name:'返回 LXM 主页'}).click();
      await page.waitForURL('**/pages/index.html', {timeout:5000});
    } else if (destination === 'switch') {
      const other = await page.context().newPage();
      try {
        await other.goto(s.origin + '/static/js/pet/return.js');
        await other.evaluate(token => localStorage.setItem('token', token), accounts.firstpet);
      } finally { await other.close(); }
      await page.getByRole('button', {name:'认识它，准备接回家'}).waitFor();
    } else if (destination !== 'return') {
      await page.getByRole('button', {name:'查看小满的档案'}).click();
      await page.getByRole('heading', {name:'小满', exact:true}).waitFor();
      if (destination === 'home') {
        await page.getByRole('button', {name:'回房间', exact:true}).click();
        await room.locator('.home-room').waitFor();
      } else if (destination === 'rename') {
        await page.getByRole('button', {name:'换一个名字'}).click();
        await page.getByRole('textbox', {name:'新的名字'}).fill('正在输入');
      }
    }
    await deliver({aborted:destination === 'exit' || destination === 'switch'});
    if (destination === 'exit') {
      assert.equal(new URL(page.url()).pathname, '/pages/index.html');
      assert.equal(await room.count(), 0);
    } else if (destination === 'switch') {
      assert.equal(await room.getAttribute('data-route'), 'intro');
      assert.equal(await page.getByRole('button', {name:'看看这段时间'}).count(), 0);
    } else if (destination === 'return') {
      await page.getByRole('heading', {name:'回来啦，来看看它。'}).waitFor();
    } else {
      assert.equal(await room.getAttribute('data-route'), destination);
      if (destination === 'rename') {
        assert.equal(await page.getByRole('textbox', {name:'新的名字'}).inputValue(), '正在输入');
        await room.locator('button[data-action=profile]').click();
      }
      if (destination !== 'home') await page.getByRole('button', {name:'回房间', exact:true}).click();
      await page.getByRole('button', {name:'看看这段时间'}).waitFor();
      assert.equal(await room.getAttribute('data-route'), 'home');
    }
    if (destination === 'return' || destination === 'profile') {
      await checkReviewContentsAndClose(page, room, destination === 'profile' ? 'home' : 'return');
    }
  });
}

async function checkReturnDuringPress(s, route, input, target) {
  await withPendingReturn(s, route, async (page, room, deliver) => {
    const names = {profile:'查看小满的档案', exit:'返回 LXM 主页', play:/玩球/};
    const button = room.getByRole('button', {name:names[target]});
    await button.waitFor();
    let finish;
    if (input === 'click') {
      // Assistive activation can dispatch click without a preceding pointer or key event.
      await button.evaluate(element => element.click());
    } else if (input === 'Space' || input === 'Enter') {
      await button.focus();
      await page.keyboard.down(input);
      finish = () => page.keyboard.up(input);
    } else {
      const box = await button.boundingBox();
      const x = box.x + box.width / 2, y = box.y + box.height / 2;
      if (input === 'mouse') {
        await page.mouse.move(x, y);
        await page.mouse.down();
        finish = () => page.mouse.up();
      } else {
        const cdp = await page.context().newCDPSession(page);
        await cdp.send('Input.dispatchTouchEvent', {type:'touchStart', touchPoints:[{x,y}]});
        finish = () => cdp.send('Input.dispatchTouchEvent', {type:input === 'cancel' ? 'touchCancel' : 'touchEnd', touchPoints:[]});
      }
    }
    await deliver();
    assert.equal(await room.getAttribute('data-route'), 'home', 'a late welcome interrupted an active control');
    if (finish && input !== 'Enter') assert.equal(await room.getByRole('button', {name:'看看这段时间'}).count(), 0, 'the review appeared before release');
    await finish?.();
    if (input === 'cancel') {
      await room.getByRole('button', {name:'看看这段时间'}).waitFor();
      assert.equal(await room.getByRole('group', {name:'怎么玩球'}).count(), 0);
    } else if (target === 'play') {
      await room.getByRole('group', {name:'怎么玩球'}).waitFor();
    } else if (target === 'exit') {
      await page.waitForURL('**/pages/index.html', {timeout:5000});
    } else {
      await room.getByRole('heading', {name:'小满', exact:true}).waitFor();
    }
  });
}

async function checkRecoveredTouchDuringReturn(s, route, hitDog) {
  const pet = {...dog, interactions_enabled:true};
  const saved = {kind:'touch', request_key:'saved-touch-key'};
  const attempt = {...saved, id:'saved-touch', state:'pending', pet, payload:{minimum_seconds:1, merge_seconds:1}};

  async function reloadWithSavedAction(page) {
    await page.getByRole('button', {name:'重新读取', exact:true}).waitFor();
    // A lost create response leaves only the request key in this account's tab.
    await page.evaluate(action => sessionStorage.setItem('pet-action:1', JSON.stringify(action)), saved);
    await page.route('**/api/pet/interaction-requests/' + saved.request_key, request =>
      request.fulfill({json:{code:0, data:attempt}}));
    await page.reload();
    if (route === '/pages/pet.html') {
      await page.locator('#app-entry-direct').click();
      await page.locator('#app-entry').waitFor({state:'detached'});
    }
  }

  await withPendingReturn(s, route, async (page, room, deliver) => {
    const hint = room.getByText('在它身上轻轻滑动', {exact:true});
    await hint.waitFor();
    const canvas = room.locator('canvas');
    const box = await canvas.boundingBox();
    const x = box.x + box.width / 2, y = box.y + box.height * (hitDog ? 0.62 : 0.4);
    assert(await canvas.evaluate((el, point) => document.elementFromPoint(point.x, point.y) === el, {x,y}));
    const input = await page.context().newCDPSession(page);
    await input.send('Input.dispatchTouchEvent', {type:'touchStart', touchPoints:[{x,y}]});
    await input.send('Input.dispatchTouchEvent', {type:'touchMove', touchPoints:[{x:x + 12, y}]});
    if (!hitDog) {
      await deliver();
      await room.getByRole('heading', {name:returnVisit.welcome}).waitFor();
      await input.send('Input.dispatchTouchEvent', {type:'touchEnd', touchPoints:[]});
      return;
    }

    await room.locator('canvas[data-phase="pet"]').waitFor();
    await deliver();
    assert.equal(await room.getAttribute('data-route'), 'home', 'a return interrupted the recovered stroke');
    assert(await hint.isVisible());
    const finishURL = '**/api/pet/interactions/' + attempt.id + '/finish';
    await page.route(finishURL, request => request.fulfill({json:{code:0, data:{...attempt, state:'done'}}}));
    const finished = page.waitForRequest(finishURL);
    // Keep the finger down for the configured minimum before finishing the stroke.
    await page.waitForTimeout(attempt.payload.minimum_seconds * 1000);
    await input.send('Input.dispatchTouchEvent', {type:'touchEnd', touchPoints:[]});
    const {evidence} = (await finished).postDataJSON();
    assert.equal(evidence.region, 'body');
    assert.equal(evidence.moved, true);
    assert(evidence.duration_ms >= attempt.payload.minimum_seconds * 1000);
    await checkReviewContentsAndClose(page, room, 'home');
    await room.getByRole('button', {name:'摸摸', exact:true}).waitFor();
  }, reloadWithSavedAction);
}

(async()=>{
 const s=await setup({minimalRoutes:false,fault:(req,res,url)=>{let file;if(url.pathname==='/standalone-pet')file='frontend/pages/pet.html';else if(url.pathname.startsWith('/static/')&&!url.pathname.startsWith('/static/app-builds/'))file='frontend'+url.pathname;else return false;if(file.includes('..'))return false;try{res.setHeader('Content-Type',file.endsWith('.js')?'text/javascript':file.endsWith('.css')?'text/css':file.endsWith('.html')?'text/html':file.endsWith('.json')?'application/json':file.endsWith('.svg')?'image/svg+xml':file.endsWith('.ttf')?'font/ttf':'image/webp');res.end(fs.readFileSync(file));return true;}catch{return false;}},api:serveApi});
 try{
  for (const hitDog of [true, false]) {
    await Promise.all(['/pages/pet.html', '/standalone-pet'].map(route => checkRecoveredTouchDuringReturn(s, route, hitDog)));
  }
  console.log('PASS recovered strokes complete before manual review, and touching room background preserves the welcome (shell and standalone)');
  for (const [input,target] of [['mouse','profile'],['mouse','exit'],['touch','play'],['Space','profile'],['Enter','play'],['click','play'],['cancel','play']]) {
    await Promise.all(['/pages/pet.html', '/standalone-pet'].map(route => checkReturnDuringPress(s, route, input, target)));
  }
  console.log('PASS interrupted mouse, touch and keyboard activations, including touch cancellation (shell and standalone)');
  for (const destination of ['profile','exit','home','rename','return','switch']) {
    const results = await Promise.allSettled(['/pages/pet.html', '/standalone-pet'].map(route =>
      checkRoomNavigationDuringReturn(s, route, destination).catch(error => { throw Error(route+' '+destination+': '+error.message); })
    ));
    const failed = results.filter(result => result.status === 'rejected');
    assert.equal(failed.length, 0, failed.map(result => result.reason.message).join('\n'));
  }
  console.log('PASS welcome and deferred review show the same events and close to their origin; navigation and account switch preserved');
  const boundaries = [];
  for (const route of ['/pages/pet.html', '/standalone-pet']) {
    for (const scenario of ['cancel','switch','expired','error-back']) {
      boundaries.push(checkLoginBoundary(s, route, scenario).catch(error => { throw Error(route+' '+scenario+': '+error.message); }));
    }
  }
  const outcomes = await Promise.allSettled(boundaries);
  const failures = outcomes.filter(result => result.status === 'rejected');
  assert.equal(failures.length, 0, failures.map(result => result.reason.message).join('\n'));
  for (const scenario of ['slow-profile','unknown-flag','pending-adoption']) {
    await Promise.all(['/pages/pet.html', '/standalone-pet'].map(route => checkProfileRecovery(s, route, scenario)));
  }
  await s.page.goto(s.origin+'/pages/pet.html');await s.page.locator('#app-entry-direct').click();await s.page.locator('#app-entry').waitFor({state:'detached'});await s.page.getByText('登录后，接它回家',{exact:true}).waitFor();
  await logInFromPet(s.page, 'petowner');
  await s.page.locator('[data-pet-maintenance]').waitFor();
  assert(await s.page.getByRole('button',{name:'喂食',exact:true}).isDisabled());await s.page.screenshot({path:'/private/tmp/lxm-pet-m4-entry.png',fullPage:true});
  await s.page.getByRole('button',{name:'查看小满的档案',exact:true}).click();await s.page.getByRole('heading',{name:'小满',exact:true}).waitFor();
  await s.page.evaluate(()=>window.AppShell.services.auth.clear('logout'));
  await s.page.getByText('登录后，接它回家',{exact:true}).waitFor();assert.equal(await s.page.getByRole('heading',{name:'小满',exact:true}).count(),0);
  const checked=await s.page.evaluate(async base=>{const {routeNames,resolveRoute}=await import(base+'js/app/router.js');return {routes:routeNames,pet:resolveRoute('/pages/pet.html',location.href).name};},s.config.baseURL);
  assert.deepEqual(checked.routes,['index','chat','feed','diary','memory','relationship','settings','login','pet','xingyu']);assert.equal(checked.pet,'pet');assert.deepEqual(s.errors,[]);
  await s.page.evaluate(()=>AppShell.router.navigate('/pages/index.html'));await s.page.locator('[data-home-action=pet]').click();await s.page.getByText('登录后，接它回家',{exact:true}).waitFor();
  await s.page.goto(s.origin+'/standalone-pet');await s.page.getByText('登录后，接它回家',{exact:true}).waitFor();
  await logInFromPet(s.page, 'petowner');
  await s.page.getByRole('button',{name:'查看小满的档案',exact:true}).click();await s.page.getByRole('heading',{name:'小满',exact:true}).waitFor();
  const other=await s.context.newPage();await other.goto(s.origin+'/standalone-pet');await other.evaluate(()=>localStorage.removeItem('token'));
  await s.page.getByText('登录后，接它回家',{exact:true}).waitFor();assert.equal(await s.page.getByRole('heading',{name:'小满',exact:true}).count(),0);await other.close();
  for (const route of ['/pages/pet.html', '/standalone-pet']) {
    const page = await s.browser.newPage({viewport:{width:390,height:844}});
    try {
      await page.goto(s.origin + route);
      if (route === '/pages/pet.html') await page.locator('#app-entry-direct').click();
      await logInFromPet(page, 'firstpet');
      await page.getByRole('button', {name:'认识它，准备接回家'}).waitFor();
      assert.equal(new URL(page.url()).pathname, route);
      const name = page.getByRole('textbox', {name:'它的名字'});
      assert.equal(await name.count(), 0);
      await page.getByRole('button', {name:'认识它，准备接回家'}).click();
      await name.waitFor();
    } finally {await page.close();}
  }
  assert.equal(s.requests.filter(r => r.path === '/api/pet/adopt' && r.method === 'POST').length, 0);
  assert.deepEqual(s.errors, []);
  console.log('PASS shell and standalone pet login: cancel in place, existing dog opens its room, new owner opts in to adoption; cross-tab logout and maintenance preserved (controlled API)');
 }catch(e){console.error(JSON.stringify({errors:s.errors,body:await s.page.locator('body').innerText(),requests:s.requests.slice(-15)}));throw e;}finally{await s.close();}
})().catch(e=>{console.error(e);process.exitCode=1});
