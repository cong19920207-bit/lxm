// A cancelled opening must stay cancelled when preparation or queued callbacks finish.
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path');
const { setup } = require('./appshell_browser_helpers.cjs');
(async () => {
  const checks = [];
  const s = await setup({ minimalRoutes: false, api(req, res) {
    res.writeHead(200, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify({ code: 0, data: { groups: [], catalog_version: 1, default_track_id: null, tracks: [], items: [], posts: [], messages: [], total: 0 } }));
  } });
  const snapshot = () => s.page.evaluate(() => ({
    pending: AppShell.services.entry.pending, phase: AppShell.services.entry.phase,
    audioReady: AppShell.services.entry.audioReady, pageReady: AppShell.services.entry.pageReady,
    marker: document.documentElement.dataset.appEntry || null,
    overlay: !!document.getElementById('app-entry'),
    fillTimer: AppShell.services.entry.progressFillTimer ?? null,
    fadeTimer: AppShell.services.entry.progressFadeTimer ?? null,
    inert: document.getElementById('app-root').inert
  }));
  try {
    let release;
    const gate = new Promise(resolve => { release = resolve; });
    const hold = async route => { await gate; await route.continue().catch(() => {}); };
    await s.page.route('**/api/bgm/catalog', hold);
    await s.page.goto(s.origin + '/pages/index.html');
    await s.page.waitForFunction(() => window.AppShell?.services?.entry?.pageReady && AppShell.services.entry.phase === 'loading' && Date.now() - AppShell.services.entry.startedAt >= 3100);
    await s.page.evaluate(() => {
      window.preparationFinished = AppShell.services.audio.prepareEntry();
      AppShell.services.entry.destroy();
    });
    const destroyed = await snapshot();
    assert.equal(destroyed.pending, false); assert.equal(destroyed.marker, null);
    assert.equal(destroyed.overlay, false); assert.equal(destroyed.inert, false);
    release();
    await s.page.evaluate(async () => { await preparationFinished; await new Promise(requestAnimationFrame); });
    await s.page.unroute('**/api/bgm/catalog', hold);
    assert.deepEqual(await snapshot(), destroyed, 'late preparation must not restore phase/marker, schedule footer timers or re-lock the page');
    checks.push('destroy during pending preparation: late completion leaves terminal state, global marker, timers and page interaction unchanged');

    await s.page.goto(s.origin + '/pages/index.html');
    await s.page.waitForFunction(() => window.AppShell?.services?.entry?.phase === 'settling');
    await s.page.evaluate(() => AppShell.services.entry.destroy());
    const settled = await snapshot();
    await s.page.evaluate(() => {
      // These can already be queued when cleanup runs.
      const opening = AppShell.services.entry;
      opening.prepared(); opening.ready(true); opening.finishLoading();
    });
    assert.deepEqual(await snapshot(), settled, 'queued preparation/fade callbacks must not revive a destroyed opening');
    checks.push('destroy during footer transition: late prepared/ready/finishLoading callbacks cannot revive the opening');

    await s.page.evaluate(() => { document.documentElement.dataset.appEntry = 'new-owner'; AppShell.services.entry.destroy(); });
    assert.equal(await s.page.evaluate(() => document.documentElement.dataset.appEntry), 'new-owner', 'repeated destroy must not clear a later owner marker');
    checks.push('repeated destroy is idempotent and does not remove a later owner marker');
    assert.deepEqual(s.errors, []);
    if (process.env.APPSHELL_EVIDENCE_DIR) {
      const out = process.env.APPSHELL_EVIDENCE_DIR; fs.mkdirSync(out, { recursive: true });
      fs.writeFileSync(path.join(out, 'entry-destroy-checks.json'), JSON.stringify({ build: s.config.buildId, date: new Date().toISOString(), scope: 'Actual AppShell lifecycle with controlled catalog delay; no source/API changes or device-permission claim', checks, errors: s.errors }, null, 2) + '\n');
    }
    console.log('PASS', JSON.stringify(checks));
  } finally { await s.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
