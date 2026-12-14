// Real build, routes, media element and AudioContext. Only API data and the native
// orientation permission boundary are controlled; this is not iPhone acceptance.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { setup } = require('./appshell_browser_helpers.cjs');
const { tone } = require('./appshell_audio_fixtures.cjs');

(async () => {
  const wav = tone(), checks = [];
  const s = await setup({ minimalRoutes: false, api(req, res, url) {
    const json = data => { res.writeHead(200, { 'Content-Type': 'application/json' }); res.end(JSON.stringify({ code: 0, data })); };
    if (url.pathname === '/api/bgm/catalog') return json({ catalog_version: 1, default_track_id: 'entry-song', tracks: [{
      id: 'entry-song', name: '开场检查', audio_url: 'https://entry-media.invalid/tone.wav',
      media_version: '1', duration_seconds: 2, cover_url: null, cover_version: null
    }] });
    if (url.pathname === '/api/entry-tone.wav') { res.writeHead(200, { 'Content-Type': 'audio/wav' }); res.end(wav); return; }
    if (url.pathname === '/api/feed/config/header') return json({ display_nickname: '林小梦' });
    return json({ items: [], posts: [], messages: [], tracks: [], total: 0, count: 0, has_more: false });
  } });
  const entry = () => s.page.locator('#app-entry');
  const ready = () => s.page.waitForFunction(() => document.querySelector('#app-entry-primary')?.disabled === false);
  const gone = () => s.page.waitForFunction(() => !document.querySelector('#app-entry') && !document.getElementById('app-root').inert);
  const open = async (page = 'index') => { await s.page.goto(s.origin + '/pages/' + page + '.html'); await ready(); };
  const choice = async answer => { await s.page.evaluate(answer => window.entryProbe.resolve(answer), answer); await gone(); };
  const nav = async name => { await s.page.evaluate(n => AppShell.router.navigate('/pages/' + n + '.html'), name); await s.page.waitForFunction(n => AppShell.router.current?.route.name === n && AppShell.router.current.phase === 'mounted', name); };
  try {
    const evidence = process.env.APPSHELL_EVIDENCE_DIR;
    if (evidence) fs.mkdirSync(evidence, { recursive: true });
    await s.page.route('https://entry-media.invalid/tone.wav', route => route.fulfill({ status: 200, contentType: 'audio/wav', headers: { 'Access-Control-Allow-Origin': '*' }, body: wav }));
    await s.page.addInitScript(() => {
      // Returning within three hours exercises the original progress-to-choice transition.
      localStorage.setItem('lxm_entry_last_played_at_v2',String(Date.now()));
      window.entryProbe = { permissionCalls: 0, mediaCalls: [], microphoneCalls: 0, click: false };
      const listen = EventTarget.prototype.addEventListener;
      EventTarget.prototype.addEventListener = function (type, listener, options) {
        if (type === 'click' && this.id === 'app-entry-primary') {
          const original = listener;
          listener = function (event) { entryProbe.click = true; try { return original.call(this, event); } finally { entryProbe.click = false; } };
        }
        return listen.call(this, type, listener, options);
      };
      const play = HTMLMediaElement.prototype.play;
      HTMLMediaElement.prototype.play = function () { entryProbe.mediaCalls.push({ direct: entryProbe.click, active: navigator.userActivation.isActive }); return play.apply(this, arguments); };
      Object.defineProperty(window, 'DeviceOrientationEvent', { configurable: true, value: class {
        static requestPermission() { entryProbe.permissionCalls++; entryProbe.permissionDirect = entryProbe.click; return new Promise(resolve => { entryProbe.resolve = resolve; }); }
      } });
      navigator.mediaDevices.getUserMedia = () => { entryProbe.microphoneCalls++; return Promise.reject(new DOMException('Test denied', 'NotAllowedError')); };
      // A previous visit must not bypass the document opening choice.
      sessionStorage.setItem('lxm_home_loader_done', '1');
      sessionStorage.setItem('lxm_home_tilt_enabled', '1');
      sessionStorage.setItem('lxm_home_tilt_permission', 'granted');
    });
    let releaseCatalog;
    const catalogGate = new Promise(resolve => { releaseCatalog = resolve; });
    const delayedCatalog = async route => { await catalogGate; await route.continue(); };
    await s.page.route('**/api/bgm/catalog', delayedCatalog);
    await s.page.goto(s.origin + '/pages/index.html');
    await s.page.waitForFunction(() => window.AppShell?.router.current?.phase === 'mounted');
    assert.equal(await entry().isVisible(), true, 'every fresh document requires an opening choice, even with previous session markers');
    const progress = s.page.locator('#app-entry-progress');
    assert.equal(await progress.isVisible(), true);
    assert.equal(await s.page.locator('.app-entry-actions').isVisible(), false, 'actions stay hidden during loading');
    assert.equal(await s.page.locator('#app-entry-primary').isDisabled(), true);
    assert.ok(Number(await progress.getAttribute('aria-valuenow')) < 100, 'unfinished preparation must not show complete');
    await s.page.waitForFunction(() => {
      const fill = document.querySelector('#home-loading-bar-fill');
      return fill.getBoundingClientRect().width >= fill.parentElement.getBoundingClientRect().width * .4;
    });
    const artwork = () => s.page.evaluate(() => [...document.querySelectorAll('#home-loading-hero, #loading-avatar, .home-loading-title, .home-loading-subtitle, .home-loading-bg-grad, .home-loading-vignette')].map(el => {
      const css = getComputedStyle(el), box = el.getBoundingClientRect();
      return { text: el.textContent, src: el.getAttribute('src'), x: box.x, y: box.y, width: box.width, height: box.height,
        opacity: css.opacity, filter: css.filter, background: css.background, font: css.font };
    }));
    const loadingArtwork = await artwork();
    const originalScreen = await s.page.locator('#home-loading-screen').elementHandle();
    if (evidence) await s.page.screenshot({ path: path.join(evidence, 'entry-loading.png') });
    releaseCatalog();
    await s.page.waitForFunction(() => {
      const el = document.querySelector('.app-entry-progress-stage');
      if (!el) return false;
      const opacity = Number(getComputedStyle(el).opacity);
      return opacity > 0 && opacity < 1;
    });
    assert.equal(await progress.getAttribute('aria-valuenow'), '100');
    assert.equal(await s.page.locator('#app-entry-primary').isDisabled(), true, 'main action waits for the bottom progress transition');
    assert.equal(await s.page.locator('.app-entry-actions').isVisible(), true, 'actions fade into the same loading composition');
    assert.deepEqual(await artwork(), loadingArtwork, 'artwork must not change during the bottom transition');
    if (evidence) await s.page.screenshot({ path: path.join(evidence, 'entry-loading-transition.png') });
    await ready();
    assert.equal(await originalScreen.evaluate(el => el.isConnected), true, 'retain the original loading screen DOM');
    assert.equal(await progress.isVisible(), false);
    assert.deepEqual(await artwork(), loadingArtwork, 'background, avatar, nickname, subtitle and mask remain unchanged');
    await s.page.unroute('**/api/bgm/catalog', delayedCatalog);
    checks.push('only bottom progress changes to actions; original background/avatar/nickname/subtitle/masks and their positions remain unchanged');
    assert.deepEqual(await s.page.evaluate(() => ({ plays: entryProbe.mediaCalls.length, permissions: entryProbe.permissionCalls, mic: entryProbe.microphoneCalls, tilt: HomeScene.tilt.inspect().listening })), { plays: 0, permissions: 0, mic: 0, tilt: false });
    checks.push('fresh document waits silently and never starts sensors or microphone before choice');
    if (evidence) { fs.mkdirSync(evidence, { recursive: true }); await s.page.waitForFunction(() => Number(getComputedStyle(document.getElementById('app-entry-primary')).opacity) === 1); await s.page.screenshot({ path: path.join(evidence, 'entry-ready.png') }); }
    await s.page.locator('#app-entry-primary').click();
    await s.page.waitForTimeout(1000);
    assert.equal(await entry().isVisible(), true);
    assert.equal(await entry().evaluate(el => getComputedStyle(el).opacity), '1');
    assert.equal(await entry().evaluate(el => getComputedStyle(el).backdropFilter), 'blur(8px)');
    assert.deepEqual(await artwork(), loadingArtwork, 'permission wait retains the original composition');
    assert.equal(await s.page.locator('#app-root').evaluate(el => el.inert), true);
    const gestures = await s.page.evaluate(() => ({ permission: entryProbe.permissionDirect, media: entryProbe.mediaCalls[0], count: entryProbe.permissionCalls }));
    assert.deepEqual(gestures, { permission: true, media: { direct: true, active: true }, count: 1 }, 'both native calls must originate in the click, before promises/network/animation');
    checks.push('permission remains pending over blurred scene; music and orientation invoked synchronously from the original click');
    if (evidence) await s.page.screenshot({ path: path.join(evidence, 'entry-waiting.png') });
    await s.page.evaluate(() => entryProbe.resolve('granted'));
    await s.page.waitForFunction(() => { const e = document.querySelector('#app-entry'); return e && Number(getComputedStyle(e).opacity) < .95 && Number(getComputedStyle(e).opacity) > 0; });
    await gone();
    await s.page.waitForFunction(() => HomeScene.tilt.inspect().listening);
    await s.page.evaluate(() => { const e = new Event('deviceorientation'); Object.assign(e, { beta: 5, gamma: 5 }); dispatchEvent(e); });
    assert.equal(await s.page.evaluate(() => HomeScene.tilt.inspect().state), 'enabled');
    await s.page.waitForFunction(() => AppShell.services.audio.state().actual === 'playing');
    checks.push('allow fades to the actual home, native test audio plays, finite direction data enables tilt');
    if (evidence) await s.page.screenshot({ path: path.join(evidence, 'entry-home.png') });
    await s.page.evaluate(() => { window.entryDocumentMarker = 'same'; });
    await nav('feed'); await nav('settings'); await nav('chat'); await nav('index');
    assert.equal(await entry().count(), 0);
    assert.equal(await s.page.evaluate(() => entryDocumentMarker), 'same');
    assert.equal(await s.page.evaluate(() => entryProbe.permissionCalls), 1);
    checks.push('home/feed/settings/chat navigation retains the document and never repeats the opening or permission');
    await s.page.reload(); await ready();
    assert.equal(await entry().isVisible(), true);
    await s.page.locator('#app-entry-primary').click(); await choice('denied');
    assert.equal(await s.page.evaluate(() => HomePreferences.readTilt().enabled), false);
    await s.page.waitForFunction(() => AppShell.services.audio.state().actual === 'playing');
    assert.equal(await s.page.evaluate(() => entryProbe.microphoneCalls), 0);
    checks.push('reload shows opening again; denial still enters without requesting microphone');
    await open(); await s.page.locator('#app-entry-direct').click(); await gone();
    assert.deepEqual(await s.page.evaluate(() => ({ plays: entryProbe.mediaCalls.length, permissions: entryProbe.permissionCalls, tilt: HomePreferences.readTilt().enabled, intent: AppShell.services.audio.state().intent })), { plays: 0, permissions: 0, tilt: false, intent: 'pause' });
    await nav('settings'); await nav('index');
    assert.equal(await s.page.evaluate(() => entryProbe.mediaCalls.length), 0);
    checks.push('direct entry stays silent and tilt off, including route return with old session grant');
    await open('feed'); assert.equal(await entry().isVisible(), true);
    await s.page.locator('#app-entry-direct').click(); await gone();
    assert.equal(await s.page.evaluate(() => AppShell.router.current.route.name), 'feed');
    checks.push('deep link opens once over the original destination');
    await open('diary');
    await s.page.waitForFunction(() => AppShell.router.current?.route.name === 'index');
    await s.page.keyboard.type('hidden');
    assert.equal(await s.page.locator('#auth-modal-login-username').inputValue().catch(() => ''), '', 'opening must not send keyboard input to a covered login form');
    assert.equal(await s.page.locator('#auth-login-modal.is-open').count(), 0, 'automatic login waits until the opening finishes');
    await s.page.locator('#app-entry-direct').click(); await gone();
    await s.page.locator('#auth-login-modal.is-open').waitFor();
    assert.equal(await s.page.evaluate(() => document.activeElement?.id), 'auth-modal-login-username');
    checks.push('protected deep link defers login until entry ends and never accepts hidden keyboard input');
    await open();
    await s.page.evaluate(() => { window.entryCancelledResult = null; });
    await s.page.locator('#app-entry-primary').click();
    await s.page.evaluate(() => { entryCancelledResult = entryProbe.resolve; AppShell.lifecycle.freeze('test-background'); });
    await s.page.evaluate(() => AppShell.lifecycle.resume());
    await ready();
    await s.page.evaluate(() => entryCancelledResult('granted'));
    assert.equal(await entry().isVisible(), true);
    assert.equal(await s.page.evaluate(() => HomePreferences.readTilt().enabled), false);
    await s.page.locator('#app-entry-direct').click(); await gone();
    assert.equal(await s.page.locator('#app-root').evaluate(el => el.inert), false);
    checks.push('background recovery invalidates pending permission; late grant cannot enable tilt or bypass choice');
    // Hold the real home module beyond the entry's 8s preparation deadline.
    let releaseHome;
    const homeGate = new Promise(resolve => { releaseHome = resolve; });
    const slowHome = async route => { await homeGate; await route.continue(); };
    await s.page.route('**/js/pages/home.js', slowHome);
    try {
      await s.page.goto(s.origin + '/pages/index.html');
      await s.page.locator('#app-entry-retry').waitFor();
      assert.equal(await s.page.evaluate(() => !!AppShell.lifecycle), true);
      assert.equal(await s.page.evaluate(() => !!AppShell.router.current), false);
      assert.equal(await s.page.locator('#app-entry-primary').isDisabled(), true);
      assert.equal(await s.page.locator('#app-entry-direct').isDisabled(), true);
      assert.equal(await progress.getAttribute('aria-valuenow'), '100');
      assert.equal(await s.page.evaluate(() => entryProbe.permissionCalls), 0);
      releaseHome(); await ready();
      assert.equal(await s.page.evaluate(() => AppShell.router.current.phase), 'mounted');
      await s.page.locator('#app-entry-primary').click();
      await s.page.evaluate(() => {
        Object.defineProperty(document, 'hidden', { configurable: true, value: true });
        document.dispatchEvent(new Event('visibilitychange'));
        Object.defineProperty(document, 'hidden', { configurable: true, value: false });
        document.dispatchEvent(new Event('visibilitychange'));
        entryProbe.resolve('granted');
      });
      assert.equal(await entry().getAttribute('data-phase'), 'choice');
      assert.equal(await s.page.evaluate(() => HomePreferences.readTilt().enabled), false);
      assert.ok((await s.page.evaluate(() => AppShell.services.audio.state().blockers)).includes('entry'));
    } finally { releaseHome(); await s.page.unroute('**/js/pages/home.js', slowHome); }
    await s.page.waitForFunction(() => AppShell.router.current?.phase === 'mounted' && !AppShell.lifecycle.frozen);
    await s.page.locator('#app-entry-direct').click(); await gone();
    checks.push('slow initial route invalidates permission on background and recovers the original destination');
    // The slow route must recover before the gesture. Audio remains owned by
    // document lifecycle throughout and after the fade.
    let releaseNextHome;
    const nextHomeGate = new Promise(resolve => { releaseNextHome = resolve; });
    const nextSlowHome = async route => { await nextHomeGate; await route.continue(); };
    await s.page.route('**/js/pages/home.js', nextSlowHome);
    try {
      await s.page.goto(s.origin + '/pages/index.html');
      await s.page.locator('#app-entry-retry').waitFor();
      assert.equal(await s.page.locator('.app-entry-actions').isVisible(), false);
      releaseNextHome(); await ready();
      await s.page.locator('#app-entry-primary').click();
      await s.page.evaluate(() => entryProbe.resolve('granted'));
      await s.page.waitForFunction(() => AppShell.services.audio.state().actual === 'playing');
      await s.page.evaluate(() => {
        Object.defineProperty(document, 'hidden', { configurable: true, value: true });
        document.dispatchEvent(new Event('visibilitychange'));
      });
      assert.equal(await s.page.evaluate(() => AppShell.services.entry.phase), 'done');
      assert.ok((await s.page.evaluate(() => AppShell.services.audio.state().blockers)).includes('hidden'));
      assert.notEqual(await s.page.evaluate(() => AppShell.services.audio.state().actual), 'playing');
    } finally { releaseNextHome(); await s.page.unroute('**/js/pages/home.js', nextSlowHome); }
    await s.page.evaluate(() => {
      Object.defineProperty(document, 'hidden', { configurable: true, value: false });
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await s.page.waitForFunction(() => AppShell.router.current?.phase === 'mounted' && !AppShell.lifecycle.frozen);
    assert.equal(await entry().count(), 0);
    checks.push('background during early fade silences music and restores a slow initial page without repeating entry');
    await open(); await s.page.evaluate(() => { delete window.DeviceOrientationEvent; });
    await s.page.locator('#app-entry-primary').click(); await gone();
    assert.equal(await s.page.evaluate(() => entryProbe.permissionCalls), 0);
    checks.push('unsupported orientation does not block entry');
    await open(); await s.page.evaluate(() => { DeviceOrientationEvent.requestPermission = () => { throw new Error('unavailable'); }; });
    await s.page.locator('#app-entry-primary').click(); await gone();
    assert.equal(await s.page.evaluate(() => HomePreferences.readTilt().enabled), false);
    checks.push('synchronous orientation API failure still enters');
    await open(); await s.page.evaluate(() => { HTMLMediaElement.prototype.play = () => Promise.reject(new DOMException('denied', 'NotAllowedError')); });
    await s.page.locator('#app-entry-primary').click(); await choice('granted');
    assert.equal(await s.page.evaluate(() => AppShell.services.audio.state().recoveryRequired), true);
    assert.equal(await s.page.evaluate(() => HomePreferences.readTilt().enabled), true);
    checks.push('audio rejection keeps real retry state and does not block permitted tilt or entry');
    await open(); await s.page.locator('#app-entry-primary').click();
    await s.page.waitForFunction(() => !document.getElementById('app-entry-direct').disabled, null, { timeout: 12000 });
    assert.equal(await entry().isVisible(), true, 'timeout must not fade behind the still-pending prompt');
    await s.page.locator('#app-entry-direct').click(); await gone();
    await s.page.evaluate(() => entryProbe.resolve('granted'));
    assert.equal(await s.page.evaluate(() => HomePreferences.readTilt().enabled), false);
    checks.push('unsettled permission keeps blur, exposes explicit skip and ignores late result after skip');
    await open('login'); await s.page.locator('#app-entry-primary').click(); await choice('granted');
    assert.equal(await s.page.evaluate(() => entryProbe.mediaCalls.length), 0);
    checks.push('Login audio blocker remains effective');
    await s.page.emulateMedia({ reducedMotion: 'reduce' }); await open();
    await s.page.locator('#app-entry-primary').click(); await gone();
    assert.equal(await s.page.evaluate(() => entryProbe.permissionCalls), 0);
    checks.push('reduced motion uses short fade without orientation request');
    await s.page.emulateMedia({ reducedMotion: 'no-preference' });
    for (const viewport of [{ width: 320, height: 500 }, { width: 390, height: 844 }, { width: 844, height: 390 }]) {
      await s.page.setViewportSize(viewport); await open();
      assert.equal(await s.page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
      await s.page.locator('#app-entry-direct').scrollIntoViewIfNeeded();
      const box = await s.page.locator('#app-entry-direct').boundingBox();
      assert.ok(box.y >= 0 && box.y + box.height <= viewport.height);
      await s.page.locator('#app-entry-direct').click(); await gone();
    }
    checks.push('portrait, narrow short viewport and landscape keep entry controls reachable without horizontal overflow');
    assert.deepEqual(s.errors, []);
    if (evidence) fs.writeFileSync(path.join(evidence, 'entry-checks.json'), JSON.stringify({ build: s.config.buildId, date: new Date().toISOString(), scope: 'Actual AppShell build and native Chrome audio; controlled catalog and orientation permission boundary; no iPhone claim', checks, errors: s.errors }, null, 2) + '\n');
    console.log('PASS', JSON.stringify(checks));
  } catch (error) {
    console.error('ENTRY', await s.page.evaluate(() => ({ phase: AppShell?.services.entry?.phase, route: AppShell?.router.current?.route.name, audio: AppShell?.services.audio.state(), probe: window.entryProbe, startup: window.HomeStartup?.phase })), s.errors);
    throw error;
  } finally { await s.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
