const assert = require('node:assert/strict');
const path = require('node:path');

async function exerciseBoundaries(s, {rows, message, receipts, heldReads, lookups, timelineQueries, token, unread}) {
  const context = await s.browser.newContext({viewport:{width:390,height:844}});
  const page = await context.newPage();
  page.on('pageerror',error => s.errors.push(error.message));
  await context.addInitScript(t => localStorage.setItem('token',t),token);
  const nav = url => page.evaluate(url => AppShell.router.navigate(url),url);
  const wake = () => page.evaluate(() => window.dispatchEvent(new Event('online')));
  const row = (source,id) => page.locator('.msg-row[data-message-source="'+source+'"][data-message-id="'+id+'"]');
  const tip = page.locator('#agent-tip');
  const setRows = list => rows.splice(0,rows.length,...list);
  const userRows = (n,content) => Array.from({length:n},(_,i) => message('user',i+1,i+1,content(i+1)));
  const waitCount = n => page.waitForFunction(n => document.querySelector('#tip-content')?.textContent === '有 '+n+' 条新消息',n);
  const other = await s.browser.newContext();
  const readElsewhere = async (source,id) => {
    const result = await other.request.post(s.origin+'/api/chat/messages/'+source+'/'+id+'/read',{headers:{Authorization:'Bearer '+token}});
    assert.equal((await result.json()).code,0);
  };
  try {
    setRows(userRows(19,i => i>12 ? '屏外历史。'.repeat(40) : '历史 '+i));
    rows[3] = message('agent',4,4,'明天下午记得早点回来呀');
    rows[7] = message('assistant',8,8,'中间这条');
    rows[11] = message('agent',12,12,'最后的未读');
    await page.goto(s.origin+'/pages/chat.html');
    await page.locator('#app-entry-direct').click();
    await page.locator('#app-entry').waitFor({state:'detached'});
    await waitCount(3);
    await readElsewhere('assistant',8);
    await wake(); await waitCount(2);
    await row('assistant',8).locator('.msg-unread-tag').waitFor({state:'detached'});
    assert.equal(await row('agent',4).locator('.msg-unread-tag').count(),1);
    assert.equal(await row('agent',12).locator('.msg-unread-tag').count(),1);
    await page.locator('#tip-close').click();
    await readElsewhere('agent',12);
    await wake(); await row('agent',12).locator('.msg-unread-tag').waitFor({state:'detached'});
    assert.ok(await tip.evaluate(el => el.classList.contains('hidden')),'a decreasing count keeps the tip dismissed');

    await nav('/pages/feed.html'); await page.evaluate(() => AppShell.router.back());
    await row('agent',4).locator('.msg-unread-tag').waitFor();
    assert.ok(await tip.evaluate(el => el.classList.contains('hidden')),'returning with no newer message keeps dismissal');

    const target = row('agent',4);
    await target.evaluate(el => {
      el.scrollIntoView({block:'center'});
      const r = el.querySelector('.msg-content').getBoundingClientRect();
      const cover = document.createElement('div'); cover.id = 'read-mask';
      Object.assign(cover.style,{position:'fixed',zIndex:99999,background:'white',
        left:r.left+r.width*.52+'px',top:r.top-2+'px',width:r.width*.48+'px',height:r.height+4+'px'});
      document.body.append(cover);
      if (document.elementFromPoint(r.left+r.width*.8,r.top+r.height/2)!==cover) throw Error('遮挡未就位');
    });
    await page.waitForTimeout(800);
    assert.equal(rows[3].is_read,false,'a partly covered short message stays unread');
    await page.locator('#read-mask').evaluate(el => { el.style.pointerEvents='none'; });
    await page.waitForTimeout(800);
    assert.equal(rows[3].is_read,false,'clicking through a painted cover does not make the text readable');
    const interval = await target.evaluate(el => new Promise(resolve => {
      const mask = document.querySelector('#read-mask');
      mask.style.inset = '100px 0 80px'; mask.style.width = 'auto'; mask.style.height = 'auto';
      mask.style.display = 'none';
      let uncovered;
      window.addEventListener('lxm.chat.read.confirmed',function done(e) {
        if (e.detail.source!=='agent' || String(e.detail.id)!=='4') return;
        window.removeEventListener('lxm.chat.read.confirmed',done);
        resolve(performance.now()-uncovered);
      });
      setTimeout(() => { mask.style.display = 'block'; },180);
      setTimeout(() => { mask.style.display = 'none'; uncovered = performance.now(); },470);
      setTimeout(() => resolve(-1),2400);
    }));
    assert.ok(interval >= 645,'a style-only interruption must restart the 650ms dwell, observed '+interval+'ms');

    const call = {source:'call',call_id:'unread-card',sort_seq:20,is_read:null,created_at:new Date().toISOString(),
      call_status:'ended',summary_status:'pending',duration_seconds:31};
    rows.push(call,message('agent',21,21,'通话结束后小梦的消息'));
    const beforeCall = timelineQueries.length;
    await wake(); await waitCount(1);
    assert.ok(await tip.evaluate(el => !el.classList.contains('hidden')),'a genuinely newer message shows a dismissed tip');
    const card = page.locator('[data-call-id="unread-card"] .voice-call-summary');
    await card.waitFor(); assert.equal(await card.innerText(),'摘要整理中');
    call.summary_status = 'ready'; call.call_summary = '摘要已经生成';
    await page.getByText(call.call_summary,{exact:true}).waitFor({timeout:6500});
    assert.deepEqual(timelineQueries.slice(beforeCall).filter(q => q.includes('pending_reload')),
      ['?limit=50&after=19&pending_reload=true'],'reuse the one refresh for the page which supplied the card');
    assert.deepEqual(unread().map(m=>m.id),[21]);

    await nav('/pages/index.html');
    setRows(userRows(39,i => '第'+i+'条历史。'+(i===28 ? '正在阅读这一段历史内容。'.repeat(65) : '')));
    rows[24] = message('assistant',25,25,'最早一条。'.repeat(300));
    rows[36] = message('agent',37,37,'另一条未读。'.repeat(300));
    async function checkHistoryReturn(standalone) {
      if (standalone) {
        await page.route('**/standalone-history.html*',r => r.fulfill({path:path.resolve('frontend/pages/chat.html')}));
        await page.route('**/unread-history-away.html',r => r.fulfill({contentType:'text/html',body:'<title>返回测试</title>'}));
        await page.route('**/static/**',r => r.fulfill({path:path.resolve('frontend','.'+decodeURIComponent(new URL(r.request().url()).pathname))}).catch(()=>r.abort()));
        await page.goto(s.origin+'/standalone-history.html?focus=unread');
      } else await nav('/pages/chat.html?focus=unread');
      await page.waitForFunction(() => document.querySelector('[data-message-id="25"]')?.dataset.chatUnread==='0');
      await row('user',28).evaluate(el => el.scrollIntoView({block:'start'}));
      const oldTop = await row('user',28).evaluate(el => el.getBoundingClientRect().top);
      if (standalone) await page.goto(s.origin+'/unread-history-away.html');
      else await nav('/pages/feed.html');
      const originalLength = rows.length;
      for (let i=40;i<=66;i++) rows.push(message('user',i,i,'离开期间的新记录 '+i));
      if (standalone) await page.goBack();
      else await page.evaluate(() => AppShell.router.back());
      await row('agent',37).waitFor(); await waitCount(1);
      await page.waitForFunction(old => {
        const r=document.querySelector('[data-message-id="28"]');
        return r && Math.abs(r.getBoundingClientRect().top-old)<4;
      },oldTop,{timeout:3500});
      await page.waitForTimeout(750);
      assert.deepEqual(unread().map(m=>m.id),[37],'return after a displaced page preserves the original anchor and unseen reply');
      await row('user',66).waitFor();
      rows.splice(originalLength);
    }
    await checkHistoryReturn(false);
    await nav('/pages/index.html');
    rows[24].is_read = false;
    await checkHistoryReturn(true);
    await page.unroute('**/static/**');

    // First-time badge focus is consumed only after a successful seek.
    await page.goto(s.origin+'/pages/index.html'); await page.locator('#app-entry-direct').click();
    await page.locator('#app-entry').waitFor({state:'detached'});
    setRows(userRows(75,i => '长历史。'.repeat(30)));
    rows[1] = message('assistant',2,2,'需要翻页的最早未读。'.repeat(80));
    rows[74] = message('assistant',75,75,'还在等待定位，不应先消掉我。');
    await page.route('**/api/chat/unread',r => r.fulfill({json:{code:-1,data:null}}));
    await nav('/pages/chat.html?focus=unread'); await row('assistant',75).waitFor();
    await row('assistant',75).evaluate(el=>el.scrollIntoView({block:'center'}));
    await page.waitForTimeout(800);
    assert.equal(rows[74].is_read,false,'a badge entry waits for its actual anchor before acknowledging text');
    assert.ok(page.url().includes('focus=unread'));
    await page.unroute('**/api/chat/unread');
    await wake();
    await row('assistant',2).waitFor();
    await page.waitForFunction(() => !location.search.includes('focus=unread'));
    const positioned = await row('assistant',2).evaluate(el => {
      const rect=el.getBoundingClientRect(), list=document.querySelector('#chat-messages').getBoundingClientRect();
      return rect.top < list.bottom && rect.bottom > list.top;
    });
    assert.ok(positioned,'the original badge intent survives a failed first summary');

    // A previously read arrival must appear even when the account unread total is zero.
    await nav('/pages/index.html');
    setRows(userRows(10,i=>'记录 '+i)); await nav('/pages/chat.html'); await row('user',10).waitFor();
    const seen = message('assistant',11,11,'另一设备已看'); seen.is_read = true; rows.push(seen);
    await wake(); await row('assistant',11).waitFor(); assert.equal(await row('assistant',11).locator('.msg-unread-tag').count(),0);

    // Hold one forward timeline GET. The independent summary must keep responding.
    let releaseTimeline;
    const stalled = new Promise(resolve => { releaseTimeline=resolve; });
    let enteredTimeline;
    const entered = new Promise(resolve => { enteredTimeline=resolve; });
    await page.route('**/api/chat/timeline?*after=*',async r => {
      enteredTimeline();
      await stalled;
      await r.continue().catch(()=>{});
    });
    try {
      rows.push(message('assistant',90,90,'未读一'));
      await wake(); await entered; await waitCount(1);
      rows.push(message('agent',91,91,'未读二'));
      await wake();
      await page.waitForFunction(()=>document.querySelector('#tip-content')?.textContent==='有 2 条新消息',null,{timeout:3000});
    } finally { releaseTimeline(); await page.unroute('**/api/chat/timeline?*after=*'); }
    await row('agent',91).waitFor();

    setRows(userRows(17,i => '之前的内容。'.repeat(12)));
    rows.push(message('agent',18,18,'等待网络确认'));
    heldReads.set('agent:18',[]);
    await page.goto(s.origin+'/pages/chat.html'); await page.locator('#app-entry-direct').click();
    await page.locator('#app-entry').waitFor({state:'detached'});
    await page.waitForFunction(() => localStorage.getItem('lxm.chat.read.pending:71:agent:18')==='1');
    for (let i=0;!heldReads.get('agent:18').length && i<50;i++) await page.waitForTimeout(20);
    assert.ok(heldReads.get('agent:18').length,'receipt is outstanding on the server');
    const before = lookups.length;
    rows.push(message('assistant',19,19,'回执卡住期间的新回复'));
    await wake(); await row('assistant',19).waitFor({timeout:2500});
    assert.ok(lookups.length>before,'a held receipt does not delay the new unread count');
    await row('assistant',19).locator('.msg-unread-tag').waitFor({state:'detached',timeout:3000});
    assert.deepEqual(unread().map(m=>m.id),[18],'another visible bubble can be acknowledged while the first receipt is stalled');
    // Lose the original ACK after the remote write. The next wake retries the durable receipt.
    await nav('/pages/index.html');
    rows[17].is_read = true;
    const held = heldReads.get('agent:18'); heldReads.delete('agent:18');
    for (const res of held) res.destroy();
    await wake();
    await page.waitForFunction(() => localStorage.getItem('lxm.chat.read.pending:71:agent:18')===null);
    await page.waitForFunction(() => document.querySelector('#unread-badge')?.style.display==='none');
    assert.ok(receipts.filter(k=>k==='agent:18').length>=2);
    // Network recovery overlaps an in-flight replay. Deliver the lost response
    // AFTER the online event, then expect another attempt without a second wake.
    const retryKey = 'lxm.chat.read.pending:71:agent:20';
    rows.push(message('agent',20,20,'曾经在离线时看到的消息'));
    await page.evaluate(k=>localStorage.setItem(k,'1'),retryKey);
    const blocked = [];
    heldReads.set('agent:20',blocked);
    try {
      await Promise.all([page.waitForRequest(r=>r.url().endsWith('/messages/agent/20/read')),wake()]);
      await Promise.all([page.waitForResponse(r=>r.url().endsWith('/chat/unread') && r.ok()),wake()]);
      heldReads.delete('agent:20');
      assert.ok(blocked.length);
      blocked.forEach(res=>res.destroy());
      await page.waitForFunction(k=>localStorage.getItem(k)===null,retryKey,{timeout:4000});
      assert.equal(rows.at(-1).is_read,true);
    } finally {
      heldReads.delete('agent:20');
      blocked.forEach(res=>res.destroy());
    }
    console.log('PASS cross-device middle read, dismissed tip, partial and interrupted exposure, incremental call card, both history entries, independent receipts and lost ACK');
  } finally { await other.close(); await context.close(); }
}
module.exports = {exerciseBoundaries};
