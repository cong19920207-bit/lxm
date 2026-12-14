// Real page acceptance: catches mismatched hit/visual sizes and returning to a new or wrong history entry.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { setup } = require('./appshell_browser_helpers.cjs');

const output = process.env.APPSHELL_BACK_EVIDENCE_DIR || 'reports/back-navigation';
const pages = ['chat', 'feed', 'diary', 'memory', 'relationship', 'settings'];
const visualPages = process.env.APPSHELL_BACK_VISUAL_PAGES ? process.env.APPSHELL_BACK_VISUAL_PAGES.split(',') : pages;
assert.ok(visualPages.every(name => pages.includes(name)), 'visual page selection must use the six supported pages');
const token = 'e30.' + Buffer.from(JSON.stringify({ user_id: 21 })).toString('base64url') + '.controlled';
const relationship = {
  level_info: { level: 2, name: '熟悉', description: '彼此熟悉的陪伴', perks: ['文字聊天', '语音通话'], next_level_name: '亲密', next_perks: ['更多故事'] },
  growth_info: { is_max_level: false, points_in_level: 42, points_needed: 100, points_to_next: 58, progress_percent: 42 },
  milestones: { known_days: 33, total_conversation_rounds: 210, consecutive_login_days: 8, silence_days: 0, first_conversation_at: '2026-10-01T10:00:00+08:00' },
  today_growth: { today_total_points: 42, today_dialog_points: 12, today_dialog_limit_reached: false, today_remaining_dialog: 88, today_voice_points: 5, today_session_points: 20, today_login_points: 5, today_reply_points: 0 },
  level_history: [{ level_name: '相识', achieved_at: '2026-10-02T12:20:00+08:00' }], ai_current_emotion: '平静'
};
const timing = { text_business_deadline_ms: 180000, text_status_poll_interval_ms: 2000, text_status_poll_max_interval_ms: 10000, text_status_poll_backoff_factor: 2, text_status_probe_timeout_ms: 3000, text_status_reconcile_margin_ms: 60000, text_admission_reconcile_window_ms: 240000, text_status_max_inflight_per_target: 1, text_status_max_inflight_per_page: 2, text_local_submission_retention_seconds: 604800, text_client_transport_margin_ms: 20000 };
const report = { status: 'RUNNING', layer: 'Real Chrome and actual AppShell page modules, native WebGL/history/DOM; all business API responses controlled on an isolated local server. No real write APIs or publication.', cases: [], visuals: [], errors: [], writes: [] };
const streams = new Set();

async function mounted(page, name) {
  await page.waitForFunction(name => window.AppShell?.router.current?.route.name === name && AppShell.router.current.phase === 'mounted', name, { timeout: 7000 });
}
async function ready(page, name) {
  await mounted(page, name);
  if (name === 'index') await page.waitForFunction(() => window.HomeStartup?.phase === 'ready');
  if (name === 'feed') await page.waitForFunction(() => !document.querySelector('#feed-boot-loading.is-visible'));
  if (name === 'memory') await page.waitForFunction(() => !document.querySelector('#nebula-loading.is-visible'));
  if (name === 'relationship') await page.locator('#page-body.content-loaded').waitFor();
}
async function dismissEntry(page) {
  // The real entry screen becomes actionable after its existing loading cadence.
  await page.locator('#app-entry-direct').click();
  await page.waitForFunction(() => !document.getElementById('app-entry'));
}
async function entry(page) {
  return page.evaluate(() => ({ url: location.pathname, length: history.length, id: AppShell.router.current.entry.entryId, position: AppShell.router.current.entry.position, build: AppShell.config?.buildId || AppShell.router.current.entry.build }));
}
async function back(page, destination, expected) {
  await page.locator('[data-app-page] button[aria-label="返回"]').click();
  await ready(page, destination);
  const actual = await entry(page);
  assert.equal(actual.url, '/pages/' + destination + '.html');
  if (expected) {
    assert.equal(actual.id, expected.id, 'back must revisit the original entry, not append a replacement visit');
    assert.equal(actual.position, expected.position);
    assert.equal(actual.length, expected.length, 'back must not grow browser history');
  }
  return actual;
}
async function clickRoute(page, selector, name) { await page.locator(selector).click(); await ready(page, name); }
async function navigate(page, name) { await page.evaluate(name => AppShell.router.navigate('/pages/' + name + '.html'), name); await ready(page, name); }

(async () => {
  fs.mkdirSync(output, { recursive: true });
  const s = await setup({ minimalRoutes: false, api(req, res, url) {
    const json = data => { if (!res.destroyed && !res.writableEnded) res.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify({ code: 0, data })); };
    if (req.method !== 'GET') { report.writes.push({ method: req.method, path: url.pathname }); return json({ anchor_comment_id: null }); }
    if (url.pathname === '/api/feed/events') {
      res.writeHead(200, { 'Content-Type': 'text/event-stream' }); res.write(': controlled idle\n\n'); streams.add(res); res.on('close', () => streams.delete(res)); return;
    }
    if (url.pathname === '/api/feed/config/header') return json({ display_nickname: '林小梦', signature: '今天也在认真生活', home_city: '北京' });
    if (url.pathname === '/api/feed/list') return json({ posts: [], next_cursor: null });
    if (url.pathname === '/api/feed/badge') return json({ unread_reply_count: 0, new_post_count: 0 });
    if (url.pathname === '/api/relationship/status') return json({ level: 2, level_name: '熟悉', ai_current_emotion: '平静', status_text: '今天也在认真生活', points_in_level: 42, points_needed: 100 });
    if (url.pathname === '/api/relationship/detail') return json(relationship);
    if (url.pathname === '/api/relationship/growth-log') return json({ list: [], total: 0, page: 1, page_size: 20 });
    if (url.pathname === '/api/diary/list') return json({ items: [], total: 0, page: 1, page_size: 20 });
    if (url.pathname === '/api/memory/list') return json({ list: [{ doc_id: 'memory-21', key: '偏好', value: '喜欢看星星。' }], total: 1, page: 1, page_size: 50 });
    if (url.pathname === '/api/chat/client-timing') return json(timing);
    if (url.pathname === '/api/chat/timeline') return json({ items: [], has_more: false, next_cursor: null });
    if (url.pathname === '/api/chat/resend-eligibility') return json({ can_resend: false, message_ids: [] });
    if (url.pathname === '/api/agent/messages') return json({ messages: [] });
    if (url.pathname === '/api/chat/unread') return json({ count: 0 });
    if (url.pathname === '/api/bgm/catalog') return json({ catalog_version: 1, tracks: [] });
    if (url.pathname === '/api/user/settings') return json({ agent_enabled: true });
    return json({ items: [], messages: [], posts: [], list: [], count: 0, total: 0, has_more: false });
  } });
  report.build = s.config.buildId;
  await s.context.addInitScript(value => { localStorage.setItem('token', value); sessionStorage.setItem('lxm_home_loader_done', '1'); }, token);
  async function run(name, test) {
    const page = await s.context.newPage(); page.setDefaultTimeout(7000); page.on('pageerror', error => report.errors.push({ name, message: error.message }));
    try { const detail = await test(page); report.cases.push({ name, status: 'PASS', ...detail }); console.log('PASS', name); }
    catch (error) { report.cases.push({ name, status: 'FAIL', failure: String(error) }); console.error('FAIL', name, String(error)); }
    finally { await page.close(); }
  }
  async function open(page, name) { await page.goto(s.origin + '/pages/' + name + '.html'); await ready(page, name); await dismissEntry(page); }
  try {
    if (process.env.APPSHELL_BACK_VISUAL_ONLY !== '1') {
    await run('home-feed-chat returns through original entries, including browser forward', async page => {
      await open(page, 'index'); const home = await entry(page);
      await clickRoute(page, '[data-home-action="feed"]', 'feed'); const feed = await entry(page);
      await clickRoute(page, '[data-feed-action="chat"]', 'chat'); const chat = await entry(page);
      // All preceding entries stay in the browser stack after a real back click.
      await back(page, 'feed', { ...feed, length: chat.length }); await back(page, 'index', { ...home, length: chat.length });
      await page.goForward(); await ready(page, 'feed'); assert.equal((await entry(page)).id, feed.id);
      await page.goForward(); await ready(page, 'chat'); assert.equal((await entry(page)).id, chat.id);
      return { home, feed, chat };
    });
    for (const source of ['index', 'chat', 'settings']) await run(source + '-memory returns to original source entry', async page => {
      await open(page, source); const from = await entry(page);
      if (source === 'index') await clickRoute(page, '[data-home-action="quick-memory"]', 'memory');
      else if (source === 'chat') await clickRoute(page, '[data-chat-action="memory"]', 'memory');
      else await navigate(page, 'memory'); // Settings has no memory entry; only setup uses the real router.
      const memory = await entry(page); await back(page, source, { ...from, length: memory.length });
      return { from, memory, setup: source === 'settings' ? 'Router navigation sets up the source because Settings has no memory control; return uses a real pointer click.' : 'Real page controls in both directions.' };
    });
    for (const name of pages) await run('direct ' + name + ' safely returns home without adding history', async page => {
      await open(page, name); const before = await entry(page);
      const after = await back(page, 'index'); assert.equal(after.length, before.length); return { before, after };
    });
    await run('same-build reload preserves original back chain', async page => {
      await open(page, 'index'); const home = await entry(page);
      await clickRoute(page, '[data-home-action="feed"]', 'feed'); const feed = await entry(page);
      await clickRoute(page, '[data-feed-action="chat"]', 'chat'); const before = await entry(page);
      await page.reload(); await ready(page, 'chat'); await dismissEntry(page); const reloaded = await entry(page);
      assert.equal(reloaded.build, before.build); assert.equal(reloaded.id, before.id); assert.equal(reloaded.position, before.position);
      await back(page, 'feed', { ...feed, length: before.length }); await back(page, 'index', { ...home, length: before.length });
      return { before, reloaded, feed, home, snapshotsAcrossReload: 'not required and not asserted' };
    });
    }
    if (process.env.APPSHELL_BACK_NAV_ONLY !== '1') {
      for (const profile of [{ name: 'mobile', width: 390, height: 844, motion: 'no-preference' }, { name: 'desktop', width: 1280, height: 900, motion: 'no-preference' }, { name: 'reduced', width: 390, height: 844, motion: 'reduce' }]) {
        let iconShape;
        for (const name of visualPages) await run(profile.name + ' ' + name + ' glass return control', async page => {
          await page.setViewportSize({ width: profile.width, height: profile.height }); await page.emulateMedia({ reducedMotion: profile.motion }); await open(page, name);
          const sample = await page.locator('[data-app-page] button[aria-label="返回"]').evaluate(button => {
            const rect = node => { const r = node.getBoundingClientRect(); return { x: r.x, y: r.y, width: r.width, height: r.height }; };
            const svg = button.querySelector('svg'), image = button.querySelector('img');
            const surface = button.closest('.star-bar') ? button : [button, ...button.querySelectorAll('*')].find(node => { const r = node.getBoundingClientRect(); return Math.abs(r.width - 36) < .3 && Math.abs(r.height - 36) < .3; });
            const style = surface && getComputedStyle(surface), iconStyle = svg && getComputedStyle(svg), hit = rect(button);
            const owned = (x, y) => { const node = document.elementFromPoint(x, y); return node === button || button.contains(node); };
            return { page: AppShell.router.current.route.name, hit, surface: surface && rect(surface), icon: (svg || image) && rect(svg || image), iconURL: image?.getAttribute('src'), background: style?.backgroundColor, backgroundImage: style?.backgroundImage, border: style?.borderTopColor, borderWidth: style?.borderTopWidth, borderRadius: style?.borderTopLeftRadius, backdropFilter: style?.backdropFilter, color: iconStyle?.color, paths: svg && [...svg.querySelectorAll('path')].map(node => ({ d: node.getAttribute('d'), strokeWidth: getComputedStyle(node).strokeWidth, linecap: getComputedStyle(node).strokeLinecap, linejoin: getComputedStyle(node).strokeLinejoin })), transition: style?.transitionDuration, animation: style?.animationDuration, reduced: matchMedia('(prefers-reduced-motion: reduce)').matches, edgesHit: [[hit.x + 1, hit.y + hit.height / 2], [hit.x + hit.width - 1, hit.y + hit.height / 2], [hit.x + hit.width / 2, hit.y + 1], [hit.x + hit.width / 2, hit.y + hit.height - 1]].every(([x, y]) => owned(x, y)), overflow: document.body.scrollWidth > innerWidth + 1 };
          });
          const screenshot = path.join(output, name + '-' + profile.name + '.png'); await page.screenshot({ path: screenshot }); report.visuals.push({ profile, ...sample, screenshot });
          assert.equal(sample.hit.width, 44); assert.equal(sample.hit.height, 44); assert.equal(sample.edgesHit, true, '44px target edges must be pointer-reachable');
          assert.match(sample.backdropFilter, /blur\(/, 'glass surface must blur its actual backdrop');
          if (['feed', 'diary', 'memory', 'relationship', 'settings'].includes(name)) {
            const dark = name === 'relationship' || name === 'memory';
            assert.equal(sample.surface.width, 44);
            assert.ok(parseFloat(sample.borderRadius) >= 22);
            assert.deepEqual([sample.icon.width, sample.icon.height], [20, 20]);
            assert.ok(sample.iconURL.endsWith(dark ? '/icon/back-dark.svg' : '/icon/back.svg'));
            assert.equal(sample.border, dark ? 'rgb(73, 65, 95)' : 'rgb(223, 214, 232)');
          } else {
            assert.ok(sample.surface, '36px visual surface must be present'); assert.ok(sample.borderRadius === '50%' || parseFloat(sample.borderRadius) >= 18, 'surface must be circular');
            assert.equal(sample.icon?.width, 18); assert.equal(sample.icon?.height, 18);
            const neutral = value => { const numbers = String(value).match(/[\d.]+/g)?.map(Number); return numbers && numbers[0] === numbers[1] && numbers[1] === numbers[2]; };
            assert.ok(neutral(sample.background), 'surface background must be neutral grayscale: ' + sample.background); assert.ok(neutral(sample.border), 'surface border must be neutral grayscale: ' + sample.border); assert.ok(neutral(sample.color), 'arrow must be neutral grayscale: ' + sample.color);
            const gradientColors = sample.backgroundImage.match(/rgba?\([^)]*\)/g) || [];
            assert.ok(sample.backgroundImage === 'none' || gradientColors.length > 0, 'glass image must expose inspectable gradient colors');
            assert.ok(gradientColors.every(neutral), 'glass gradient must remain grayscale: ' + sample.backgroundImage);
            assert.ok(sample.paths?.length > 0, 'return arrow must be SVG geometry');
            if (!iconShape) iconShape = sample.paths; else assert.deepEqual(sample.paths, iconShape, 'neutral return controls must display identical arrow geometry');
          }
          assert.equal(sample.overflow, false); assert.equal(sample.reduced, profile.motion === 'reduce');
          if (profile.motion === 'reduce') assert.ok(sample.transition.split(',').every(value => parseFloat(value) <= .001), 'reduced-motion must remove return-button transition');
          if (name === 'memory') {
            const nav = page.getByRole('navigation', { name: '记忆星云导航' });
            assert.equal(await nav.getByRole('heading', { level: 1 }).textContent(), '记忆星云');
            assert.equal(await nav.locator('#nebula-count-subtitle').innerText(), '1 颗记忆星体');
            await nav.getByRole('button', { name: '记忆说明' }).click();
            await page.locator('#nebula-toast.is-visible').waitFor();
            assert.equal(await page.locator('#nebula-toast').innerText(), '记忆根据你们的对话自动整理，目前仅供查看。');
          }
          await page.locator('[data-app-page] button[aria-label="返回"]').focus();
          await page.keyboard.press('Enter'); await ready(page, 'index');
          return { screenshot, keyboardReturn: true };
        });
      }
    }
    const expectedVisitPosts = ['/api/feed/enter', '/api/h5/visitors/open-context', '/api/h5/visitors/events'];
    assert.deepEqual(report.writes.filter(item => item.method !== 'POST' || !expectedVisitPosts.includes(item.path)), [],
      'navigation may record a visit; other mutation requests are unexpected');
    assert.deepEqual(report.errors, []);
    assert.equal(report.cases.filter(item => item.status === 'FAIL').length, 0, 'see recorded failures');
    report.status = 'PASS';
  } catch (error) { report.status = 'FAIL'; report.failure = String(error); throw error; }
  finally {
    if (report.status === 'RUNNING') report.status = 'FAIL';
    fs.writeFileSync(path.join(output, 'browser-acceptance.json'), JSON.stringify(report, null, 2) + '\n');
    for (const response of streams) response.end(); await s.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
