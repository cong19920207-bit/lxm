const assert = require('node:assert/strict');
const path = require('node:path');

async function exerciseInitialTimeline(server, {rows, message, token, receipts}) {
  for (const entry of ['shell', 'standalone']) {
    for (const scenario of ['status-first', 'history-first', 'first-visible-reply', 'badge', 'fresh-send']) {
      const fresh = scenario === 'fresh-send';
      const focus = scenario === 'badge';
      const historyFirst = scenario === 'history-first';
      const replyFirst = scenario === 'first-visible-reply';
      const context = await server.browser.newContext({viewport:{width:390, height:844}});
      const page = await context.newPage();
      page.setDefaultTimeout(6500);
      page.on('pageerror', error => server.errors.push(error.message));
      const base = Math.floor((Date.now() - 12 * 60000) / 60000) * 60000;
      const seq = fresh || focus ? ['1','2','3'] : ['9007199254740992','9007199254740993','9007199254740994'];
      const batch = ['user','assistant','agent'].map((source,index) => ({
        ...message(source,index+1,index+1,['原来的发言','完整的回复','稍后的消息'][index]),
        sort_seq:Number(seq[index]), sort_seq_text:seq[index],
        created_at:new Date(base+index*1000).toISOString(), is_read:source === 'user' ? null : !(index === 1 && (focus || fresh))
      }));
      rows.splice(0, rows.length, ...(fresh ? [] : batch.slice(replyFirst ? 1 : 0)));
      const source = [{source:'user',id:1,sort_seq:seq[0]}];
      const pending = {operation:'send',request_id:'restore-chat',source_messages:source,
        submitted_at:base,until:base+240000,exhausted:true,state_revision:'1'};
      await context.addInitScript(({token,pending}) => {
        // Exercise a returning visitor so the optional opening scene cannot consume the chat timeout.
        localStorage.setItem('lxm_entry_last_played_at_v2',String(Date.now()));
        localStorage.setItem('token',token);
        if (pending && !sessionStorage.getItem('seeded')) {
          localStorage.setItem('chat_submissions:71',JSON.stringify([pending]));
          sessionStorage.setItem('seeded','1');
        }
      }, {token,pending:fresh ? null : pending});
      const reply = {id:2,sort_seq:seq[1],type:'text',content:batch[1].content,is_read:batch[1].is_read};
      const status = {operation:'send',request_id:pending.request_id,source_messages:source,
        admission_state:'accepted',processing_state:'success',effective_generation_id:'g1',state_revision:'2',
        result:{round_id:'r1',messages:[reply],emotion:{label:'平静',confidence:1}}};
      let release;
      const held = new Promise(resolve => { release = resolve; });
      const firstTimeline = '**/api/chat/timeline?limit=20';
      await page.route(firstTimeline, async route => {
        if (!historyFirst) await held;
        await route.continue().catch(() => {});
      });
      await page.route('**/api/chat/submissions/**', async route => {
        if (route.request().url().endsWith('/prepare')) return route.continue()
        if (historyFirst) await held;
        await route.fulfill({json:{code:0,data:status}});
      });
      if (fresh) await page.route('**/api/chat/send', route => {
        rows.push(batch[0],batch[1]);
        const meta = {type:'meta',operation:'send',request_id:route.request().postDataJSON().client_message_id,
          source_messages:source,message_count:1,effective_generation_id:'g1',
          effective_deadline_at:new Date(Date.now()+180000).toISOString(),state_revision:'1'};
        const delta = {type:'delta',generation_id:'g1',state_revision:'1',message_index:0,
          content:reply.content,completed_message:{id:reply.id,sort_seq:reply.sort_seq,is_read:false}};
        const done = {...meta,type:'done',state_revision:'2',...status.result};
        return route.fulfill({contentType:'text/event-stream',
          body:[meta,delta,done].map(event => 'data: '+JSON.stringify(event)+'\n\n').join('')});
      });
      try {
        const query = focus ? '?focus=unread' : '';
        const initialRequest = page.waitForRequest(firstTimeline);
        if (entry === 'shell') {
          await page.goto(server.origin+'/pages/index.html');
          await page.locator('#app-entry-direct').click();
          await page.locator('#app-entry').waitFor({state:'detached'});
          await page.evaluate(query => AppShell.router.navigate('/pages/chat.html'+query),query);
        } else {
          await page.route('**/initial-chat.html*',route => route.fulfill({path:path.resolve('frontend/pages/chat.html')}));
          await page.route('**/static/**',route => {
            const name = new URL(route.request().url()).pathname;
            if (name.startsWith('/static/app-builds/')) return route.continue();
            return route.fulfill({path:path.resolve('frontend','.'+decodeURIComponent(name))}).catch(() => route.abort());
          });
          await page.goto(server.origin+'/initial-chat.html'+query);
        }
        await initialRequest;
        const list = page.locator('#chat-messages');
        const input = page.locator('#msg-input');
        const bubble = list.locator('[data-message-source="assistant"][data-message-id="2"]');
        const count = receipts.length;
        if (fresh) {
          // Only a real edit can acknowledge the bubble in this case.
          await page.evaluate(() => {
            const now = performance.now();
            Object.defineProperty(performance,'now',{configurable:true,value:() => now});
          });
          await input.fill('新的发言');
          await input.press('Enter');
          await bubble.waitFor();
          await input.fill('我看到回复了');
          const homeCount = () => page.waitForResponse(response =>
            new URL(page.url()).pathname === '/pages/index.html' &&
            response.url().endsWith('/api/chat/unread') && response.ok() && batch[1].is_read);
          const firstCount = homeCount();
          if (entry === 'shell') await page.locator('[data-chat-action="back"]').click();
          else await page.locator('.back-btn').click();
          await page.waitForURL('**/pages/index.html');
          if (await page.locator('#app-entry-direct').isVisible()) await page.locator('#app-entry-direct').click();
          await firstCount;
          assert.equal(await page.locator('#unread-badge').isVisible(),false);
          const nextCount = homeCount();
          await page.reload();
          if (await page.locator('#app-entry-direct').isVisible()) await page.locator('#app-entry-direct').click();
          await nextCount;
          assert.equal(await page.locator('#unread-badge').textContent(),'0');
          assert.equal(await page.locator('#unread-badge').isVisible(),false);
          assert.ok(receipts.slice(count).includes('assistant:2'));
          continue;
        }
        await bubble.waitFor();
        if (!historyFirst) assert.equal(await list.locator('.msg-row').count(),1);
        const provisionalLabel = replyFirst && await list.locator('.msg-time-divider').textContent();
        if (focus) {
          await input.fill('定位到未读以后再确认');
          await page.waitForTimeout(700);
          assert.equal(receipts.length,count,entry+' defers reads until the badge target is positioned');
        }
        const statusDelivered = historyFirst && page.waitForResponse(r => r.url().includes('/api/chat/submissions/'));
        release();
        if (statusDelivered) await statusDelivered;
        await list.locator('[data-message-source="agent"]').waitFor();
        assert.deepEqual(await list.locator('.msg-row').evaluateAll(nodes => nodes.map(node => node.dataset.sortSeq)),seq.slice(replyFirst ? 1 : 0));
        assert.equal(await bubble.getAttribute('data-created-at'),String(base+1000));
        const dividers = list.locator('.msg-time-divider');
        assert.deepEqual(await dividers.evaluateAll(nodes => nodes.map(node => node.nextElementSibling.dataset.messageId)),[replyFirst ? '2' : '1']);
        if (replyFirst) assert.notEqual(await dividers.textContent(),provisionalLabel,entry+' corrects the text of an existing divider');
        if (focus) await page.waitForFunction(() => document.querySelector('[data-message-id="2"]')?.dataset.chatUnread === '0');
      } finally {
        release();
        await context.close();
      }
    }
  }
  console.log('PASS both chat entries: both history/status orders, exact BIGINTs, time grouping, delayed badge targeting, fresh input/back/reload');
}

module.exports = {exerciseInitialTimeline};
