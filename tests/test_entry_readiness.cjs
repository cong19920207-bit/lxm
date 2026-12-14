const {fixture,until,pause,open,tap,shot,evidence}=require('./entry_v2_helpers.cjs');
const assert=require('node:assert/strict');

(async()=>{
  const s=await fixture(), page=s.page, checks=[];
  const advance=t=>page.clock.fastForward(t);
  const mounted=()=>until(page,()=>AppShell.router.current?.phase==='mounted','mount');
  const choice=async()=>{
    await advance(550);
    await advance(680);
    await until(page,()=>AppShell.services.entry.phase==='choice','choice');
    assert.equal(await page.locator('#app-entry-primary:enabled').count(),1);
  };
  const retry=async()=>{
    assert(await page.locator('#app-entry-retry').isVisible());
    assert.equal(await page.locator('.app-entry-actions:visible').count(),0);
    assert.equal(await page.locator('#app-entry-primary:enabled,#app-entry-direct:enabled').count(),0);
  };
  const leave=async()=>{
    await tap(page,'#app-entry-direct'); await advance(900);
    assert.equal(await page.locator('#app-entry').count(),0);
  };
  try {
    await pause(page);
    await open(s,'settings');
    await mounted();
    await until(page,()=>AppShell.services.entry.audioReady);
    await advance(3001);
    await choice();
    await leave();
    await tap(page,'[aria-label="返回首页"]');
    await until(page,()=>AppShell.router.current?.route.name==='index','home link');
    checks.push('settings mounted before 3s, choices before 8s, guest can return home');

    // Delay mounting until t=4s, then hold the decorative scene beyond t=8s.
    const moduleGate=Promise.withResolvers(), imageGate=Promise.withResolvers();
    await page.route('**/js/pages/home.js',async r=>{await moduleGate.promise; await r.continue();});
    await page.route('**/home-scene/v4/*.webp',async r=>{await imageGate.promise; await r.continue().catch(()=>{});});
    await open(s);
    await advance(2000); await tap(page,'#app-entry-progress');
    await advance(2000);
    assert.equal(await page.locator('#app-entry-progress').getAttribute('aria-valuenow'),'100');
    assert.equal(await page.locator('.app-entry-actions:visible').count(),0);
    moduleGate.resolve();
    await mounted();
    await advance(3999);
    assert.equal(await page.evaluate(()=>HomeStartup.phase),'loading');
    await advance(1);
    assert.deepEqual(await page.evaluate(()=>[HomeStartup.phase,HomeStartup.forced,AppShell.services.entry.deadlineReached]),['ready',true,true]);
    await choice(); await leave();
    imageGate.resolve();
    await page.unroute('**/home-scene/v4/*.webp'); await page.unroute('**/js/pages/home.js');
    await tap(page,'[data-home-action="chat"]');
    await until(page,()=>AppShell.router.current?.route.name==='chat','chat after fallback');
    checks.push('4s 100% no module, 7999ms home waiting, 8000ms mounted basic page released, chat reachable');

    const gate=Promise.withResolvers();
    await page.route('**/js/pages/feed.js',async r=>{await gate.promise;await r.continue().catch(()=>{});});
    await open(s,'feed');
    await advance(5000);
    assert.equal(await page.locator('#app-entry-retry').isVisible(),false);
    await advance(2999);
    assert.equal(await page.locator('.app-entry-actions:visible').count(),0);
    await advance(1); await retry(); await shot(page,'entry-timeout');
    gate.resolve(); await mounted(); await page.unroute('**/js/pages/feed.js');
    await choice(); await leave();
    assert.equal(await page.evaluate(()=>AppShell.router.current.route.name),'feed');
    checks.push('feed module absent at 8000ms: retry, both entry actions disabled; late mount recovers');

    await page.route('**/templates/settings.html',r=>r.abort(),{times:1});
    await open(s,'settings');
    await until(page,()=>AppShell.router.current?.phase==='error','error');
    await retry();
    assert.equal(await page.locator('.app-route-error').count(),1);
    await tap(page,'#app-entry-retry');
    await mounted(); await advance(3100); await choice(); await leave();
    assert.equal(await page.evaluate(()=>AppShell.router.current.route.name),'settings');
    checks.push('failed template: immediate retry, same target mounted and one choice set');
    const lost=Promise.withResolvers();
    await page.route('**/templates/feed.html', async r=>{
      await lost.promise;
      await r.continue().catch(()=>{});
    },{times:1});
    await open(s,'feed');
    try {
      await advance(8000); await retry(); await tap(page,'#app-entry-retry');
      await mounted(); await choice(); await leave();
      assert.equal(await page.evaluate(()=>AppShell.router.current.route.name),'feed');
      checks.push('retry obtains a fresh response while original template request remains pending');
    } finally { lost.resolve(); }
    assert.deepEqual(s.errors,[]);
    evidence(s,'entry-readiness',checks);
  } finally { await s.close(); }
})().catch(error=>{console.error(error);process.exitCode=1;});
