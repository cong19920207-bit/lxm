const assert = require('node:assert/strict');
const path = require('node:path');

function holdResponse() {
  let release;
  const wait = new Promise(resolve=>{ release=resolve; });
  return {wait,release};
}

async function exerciseSessionCases(server, {rows, message, token}) {
  const context = await server.browser.newContext({viewport:{width:390,height:844}});
  const page = await context.newPage();
  page.setDefaultTimeout(8000);
  page.on('pageerror', error => server.errors.push(error.message));
  await context.addInitScript(initial => {
    // Exercise a returning visitor so the optional opening scene cannot consume the chat timeout.
    localStorage.setItem('lxm_entry_last_played_at_v2',String(Date.now()));
    if (!sessionStorage.getItem('test-initialized')) {
      localStorage.setItem('token', initial);
      sessionStorage.setItem('test-initialized','1');
    }
  }, token);
  for (const name of ['chat','feed']) {
    await page.route('**/standalone-'+name+'.html', route => route.fulfill({
      path:path.resolve('frontend/pages/'+name+'.html'), contentType:'text/html',
    }));
  }
  await page.route('**/blank.html', route => route.fulfill({contentType:'text/html',body:'<title>测试</title>'}));
  await page.route('**/static/**', route => {
    const pathname = decodeURIComponent(new URL(route.request().url()).pathname);
    if (pathname.startsWith('/static/app-builds/')) return route.continue();
    return route.fulfill({path:path.resolve('frontend','.'+pathname)}).catch(()=>route.abort());
  });
  const wake = () => page.evaluate(()=>window.dispatchEvent(new Event('online')));
  const summary = '**/api/chat/unread';
  const feedBadge = '**/api/feed/badge';
  const nav = name => page.evaluate(name=>AppShell.router.navigate('/pages/'+name+'.html'), name);
  try {
    await page.goto(server.origin+'/pages/index.html');
    await page.locator('#app-entry-direct').click();
    await page.locator('#app-entry').waitFor({state:'detached'});
    // The cover interrupts an initial glimpse, then becomes transparent again
    // after 1.08 seconds, long before the six-second animation ends.
    rows.splice(0,rows.length,message('assistant',400,400,'遮挡解除后连续看到才算已读'));
    const textSelector = '[data-message-id="400"] .msg-content';
    const animatedMask = await page.addStyleTag({content:textSelector+'{position:relative} '+textSelector+
      '::after{content:"";position:absolute;inset:0;z-index:9;background:white;pointer-events:none;'+
      'animation:test-chat-cover 6s steps(1,end) both} @keyframes test-chat-cover{0%{opacity:0}5%{opacity:1}18%,100%{opacity:0}}'});
    try {
      const confirmed = page.waitForResponse(r=>r.url().endsWith('/assistant/400/read') && r.ok(),{timeout:5000});
      await Promise.all([confirmed,nav('chat')]);
      const elapsed = await page.locator(textSelector).evaluate(el=>
        el.getAnimations({subtree:true}).find(a=>a.animationName==='test-chat-cover').currentTime);
      assert.ok(elapsed>=1080+640 && elapsed<5000,'restarted 650ms dwell during a running animation: '+elapsed);
      await nav('index');
    } finally { await animatedMask.evaluate(style=>style.remove()); }
    rows.splice(0,rows.length,message('assistant',407,407,'首页记录的第一条'),message('assistant',408,408,'下一条'));
    await wake();
    await page.waitForFunction(()=>document.querySelector('#unread-badge')?.textContent==='2');
    await context.request.post(server.origin+'/api/chat/messages/assistant/407/read',{headers:{Authorization:'Bearer '+token}});
    const stale = holdResponse();
    await page.route(summary,async route=>{await stale.wait;await route.continue().catch(()=>{});});
    try {
      await page.locator('[data-home-action="chat"]').click();
      await page.locator('[data-message-source="assistant"][data-message-id="408"]').waitFor();
      await page.waitForTimeout(800);
      assert.equal(rows[1].is_read,false,'a badge target already read elsewhere cannot unlock a different bubble');
      assert.ok(page.url().includes('focus=unread'));
      const next = page.waitForResponse(r=>r.url().endsWith('/assistant/408/read') && r.ok());
      stale.release();await next;
      await nav('index');
    } finally {
      stale.release();
      await page.unroute(summary);
    }
    for (const [i,entry] of ['shell','standalone'].entries()) {
      const id = 401+i;
      rows.splice(0,rows.length,message('assistant',id,id,'已经可以读到的短回复'));
      const gate = holdResponse();
      const hold = async route => { await gate.wait; await route.continue().catch(()=>{}); };
      await page.route(summary,hold);
      await page.route(feedBadge,hold);
      try {
        const confirmed = page.waitForResponse(r=>r.url().endsWith('/messages/assistant/'+id+'/read') && r.ok(),
          {timeout:5000});
        await Promise.all([confirmed, entry==='shell' ? nav('chat') : page.goto(server.origin+'/standalone-chat.html')]);
        assert.equal(rows[0].is_read,true,entry+' reads visible text while both badges are stalled');
        if (entry==='shell') await nav('index');
        else await page.goto(server.origin+'/blank.html');
      } finally {
        gate.release();
        await page.unroute(summary,hold);
        await page.unroute(feedBadge,hold);
      }
    }

    // An old credential's response may arrive after the same person has signed in again.
    rows.splice(0,rows.length,message('assistant',403,403,'换登录期间的回执'));
    const gate = holdResponse();
    const read = '**/api/chat/messages/assistant/403/read';
    const rotated = 'e30.'+Buffer.from(JSON.stringify({user_id:71,session:2})).toString('base64url')+'.fixture';
    const oldCredential = async route=>{
      if (route.request().headers().authorization !== 'Bearer '+token) return route.continue();
      await gate.wait;
      await route.fulfill({status:401,json:{detail:'登录已过期'}}).catch(()=>{});
    };
    await page.route(read,oldCredential);
    await page.route(feedBadge,oldCredential);
    const sibling = await context.newPage();
    try {
      const oldRead = page.waitForRequest(r=>r.url().endsWith('/assistant/403/read') &&
        r.headers().authorization==='Bearer '+token);
      await page.bringToFront();
      const oldBadge = page.waitForRequest(r=>r.url().endsWith('/api/feed/badge') && r.headers().authorization==='Bearer '+token);
      await Promise.all([oldRead,oldBadge,page.goto(server.origin+'/standalone-chat.html')]);
      await sibling.route('**/blank.html',r=>r.fulfill({contentType:'text/html',body:'<title>测试</title>'}));
      await sibling.goto(server.origin+'/blank.html');
      const freshBadge = page.waitForResponse(r=>r.url().endsWith('/api/feed/badge') && r.ok() &&
        r.request().headers().authorization==='Bearer '+rotated);
      await sibling.evaluate(t=>localStorage.setItem('token',t),rotated);
      await freshBadge;
      await page.waitForFunction(t=>localStorage.getItem('token')===t,rotated);
      const nextRead = page.waitForResponse(r=>r.url().endsWith('/assistant/403/read') && r.ok() &&
        r.request().headers().authorization==='Bearer '+rotated);
      const lateBadge = page.waitForResponse(r=>r.url().endsWith('/api/feed/badge') && r.status()===401);
      gate.release();
      await page.bringToFront();
      await Promise.all([nextRead,lateBadge,wake()]);
      assert.equal(await page.evaluate(t=>localStorage.getItem('token')===t,rotated),true);
      await page.waitForFunction(()=>localStorage.getItem('lxm.chat.read.pending:71:assistant:403')===null);
    } finally {
      gate.release();
      await sibling.close();
      await page.unroute(read);
      await page.unroute(feedBadge,oldCredential);
    }

    rows.splice(0,rows.length,message('assistant',404,404,'旧独立页返回时看到的第一条'));
    const openFeed = async () => {
      await page.goto(server.origin+'/standalone-feed.html');
      await page.waitForFunction(()=>document.querySelector('#msg-badge')?.textContent==='1' &&
        getComputedStyle(document.querySelector('#msg-badge')).display!=='none');
    };
    await openFeed();
    const chatWithBadge = '**/pages/chat.html?focus=unread';
    await page.route(chatWithBadge,route=>route.fulfill({path:path.resolve('frontend/pages/chat.html'),contentType:'text/html'}));
    const slow = holdResponse();
    await page.route(summary,async route=>{await slow.wait; await route.continue().catch(()=>{});});
    try {
      const readOnReturn = page.waitForResponse(r=>r.url().endsWith('/assistant/404/read') && r.ok(),{timeout:5000});
      await Promise.all([readOnReturn,page.getByRole('button',{name:'消息',exact:true}).click()]);
      assert.equal(rows[0].is_read,true,'badge target survives a standalone-to-standalone navigation');
    } finally {
      slow.release();
      await page.unroute(summary);
      await page.unroute(chatWithBadge);
    }

    // Whichever concurrent 401 arrives first must clean the private badge and
    // leave the unconfirmed read queued for the same account's next login.
    for (const first of ['summary','receipt']) {
      const id = first === 'summary' ? 405 : 406;
      const pendingKey = 'lxm.chat.read.pending:71:assistant:'+id;
      const receipt = '**/api/chat/messages/assistant/'+id+'/read';
      rows.splice(0,rows.length,message('assistant',id,id,'等待确认的气泡'));
      await page.goto(server.origin+'/blank.html');
      await page.evaluate(t=>localStorage.setItem('token',t),rotated);
      await openFeed();
      const gates = {summary:holdResponse(),receipt:holdResponse()};
      for (const [name,pattern] of [['summary',summary],['receipt',receipt]]) {
        await page.route(pattern,async route=>{
          await gates[name].wait;
          await route.fulfill({status:401,json:{detail:'登录已过期'}}).catch(()=>{});
        });
      }
      try {
        await Promise.all([page.waitForRequest(r=>r.url().endsWith('/api/chat/unread')),
          page.waitForRequest(r=>r.url().endsWith('/assistant/'+id+'/read')),
          page.evaluate(key=>{localStorage.setItem(key,'1');window.dispatchEvent(new Event('online'));},pendingKey)]);
        gates[first].release();
        await page.waitForFunction(()=>localStorage.getItem('token')===null && feedAuthMode==='visitor' &&
          getComputedStyle(document.querySelector('#msg-badge')).display==='none');
        const other = first==='receipt'?'summary':'receipt';
        const secondPath = other==='summary'?'/api/chat/unread':'/assistant/'+id+'/read';
        const late = page.waitForResponse(r=>r.url().endsWith(secondPath) && r.status()===401);
        gates[other].release(); await late;
        assert.equal(new URL(page.url()).pathname,'/standalone-feed.html');
        assert.equal(await page.evaluate(key=>localStorage.getItem(key),pendingKey),'1');
      } finally {
        gates.summary.release();gates.receipt.release();
        await page.unroute(summary);await page.unroute(receipt);
        await page.evaluate(key=>localStorage.removeItem(key),pendingKey);
      }
    }
    console.log('PASS stalled badge navigation in both H5 entries, rotated login, and both orders of replay and badge 401');
  } finally { await context.close(); }
}

module.exports = {exerciseSessionCases};
