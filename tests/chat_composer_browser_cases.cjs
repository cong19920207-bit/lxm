const assert = require('node:assert/strict');
const path = require('node:path');

async function exerciseChatComposer(server, {rows, message, token}) {
  for (const entry of ['shell', 'standalone']) {
    const context = await server.browser.newContext({viewport:{width:390, height:844}});
    await context.addInitScript(t => localStorage.setItem('token', t), token);
    const page = await context.newPage();
    page.on('pageerror', error => server.errors.push(error.message));
    const list = page.locator('#chat-messages');
    const input = page.locator('#msg-input');
    const send = page.locator('#send-btn');
    let finishSends;
    const held = new Promise(resolve => { finishSends = resolve; });
    try {
      // Beijing 23:54, 23:59, midnight, then another gap of more than five minutes.
      const minutes = [0,5,6,6,12];
      const start = Date.parse('2026-11-29T23:54:00+08:00');
      rows.splice(0, rows.length, ...Array.from({length:25}, (_,i) => ({
        ...message('user', i+1, i+1, '历史消息 '+(i+1)),
        created_at:new Date(start+(minutes[i] ?? 12)*60000+Math.max(0,i-4)*1000).toISOString()
      })));
      if (entry === 'standalone') {
        await page.route('**/composer-chat.html', route => route.fulfill({path:path.resolve('frontend/pages/chat.html')}));
        await page.route('**/static/**', route => route.fulfill({
          path:path.resolve('frontend', '.'+decodeURIComponent(new URL(route.request().url()).pathname))
        }).catch(() => route.abort()));
        await page.goto(server.origin+'/composer-chat.html');
      } else {
        await page.goto(server.origin+'/pages/chat.html');
        await page.locator('#app-entry-direct').click();
        await page.locator('#app-entry').waitFor({state:'detached'});
      }
      await list.locator('[data-message-id="25"]').waitFor();
      await list.evaluate(el => { el.scrollTop = 0; });
      await list.locator('[data-message-id="1"]').waitFor();
      const groups = () => list.locator('.msg-time-divider').evaluateAll(dividers =>
        dividers.map(divider => divider.nextElementSibling?.dataset.messageId || 'local'));
      assert.deepEqual(await groups(), ['1','3','5'], entry+' groups across the history page boundary');

      await list.evaluate(el => { el.scrollTop = el.scrollHeight; });
      await input.focus();
      await page.evaluate(() => {
        Object.defineProperty(visualViewport,'height',{configurable:true,value:innerHeight-300});
        visualViewport.dispatchEvent(new Event('resize'));
      });
      const fits = await list.locator('[data-message-id="25"]').evaluate(el =>
        el.getBoundingClientRect().bottom <= document.querySelector('.input-area').getBoundingClientRect().top);
      assert.ok(fits, entry+' keeps the newest message above the open keyboard');

      // Keep passive reading time at zero while real input, rendering and HTTP requests proceed.
      await page.evaluate(() => {
        const now = performance.now();
        Object.defineProperty(performance,'now',{configurable:true,value:() => now});
      });
      const arrive = async (source,id) => {
        rows.push({...message(source,id,id,'刚收到的消息 '+id), created_at:new Date().toISOString()});
        await page.evaluate(() => window.dispatchEvent(new Event('online')));
        await list.locator('[data-message-id="'+id+'"]').waitFor();
      };
      const receipt = (source,id) => page.waitForResponse(
        r => r.url().endsWith('/messages/'+source+'/'+id+'/read') && r.ok(), {timeout:4000});
      await arrive('assistant',26);
      assert.equal(rows.at(-1).is_read,false,entry+' focus alone keeps the passive rule');
      await Promise.all([receipt('assistant',26), input.fill('我正在接话')]);
      await Promise.all([receipt('agent',27), arrive('agent',27)]);

      await list.evaluate(el => { el.scrollTop = 0; });
      await arrive('assistant',28);
      await input.fill('翻看历史后再回复');
      assert.equal(rows.at(-1).is_read,false,entry+' typing in history leaves an offscreen reply unread');
      await input.blur();
      await list.evaluate(el => { el.scrollTop = el.scrollHeight; });
      const formalIds=new Map()
      await page.route('**/api/chat/submissions/send/*', async route => {
        const encoded=new URL(route.request().url()).pathname.split('/').at(-1)
        const id=Buffer.from(encoded.slice(4),'base64url').toString()
        if(!formalIds.has(id)) formalIds.set(id,300+formalIds.size)
        const seq=formalIds.get(id)
        await route.fulfill({json:{code:0,data:{operation:'send',request_id:id,admission_state:'accepted',
          processing_state:'pending',state_revision:'1',source_messages:[{source:'user',id:seq,sort_seq:String(seq)}]}}})
      })
      await page.route('**/api/chat/send', async route => {
        await held;
        await route.abort().catch(() => {});
      });
      const countBefore = (await groups()).length;
      await Promise.all([receipt('assistant',28), send.click()]);
      for (const text of ['第二句','第三句']) {
        await page.waitForTimeout(350); // Both sends are outside the client's 300 ms debounce.
        await input.fill(text);
        await Promise.all([page.waitForRequest(r => r.url().endsWith('/api/chat/send')), input.press('Enter')]);
      }
      assert.equal(await list.locator('.msg-row.user').count(),28);
      assert.equal((await groups()).length,countBefore,entry+' consecutive sends share the recent reply time');
      assert.deepEqual(rows.filter(row => row.is_read === false),[]);
    } finally {
      finishSends();
      await context.close();
    }
  }
  console.log('PASS conversation time groups, open keyboard, active input/send receipts and offscreen history in both chat entries');
}

module.exports = {exerciseChatComposer};
