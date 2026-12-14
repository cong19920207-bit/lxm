// Actual AppShell with an isolated origin, a controlled clock and a public catalog fixture.
const assert=require('node:assert/strict');
const {fixture,until,open,tap,evidence}=require('./entry_v2_helpers.cjs');

(async()=>{
  const {fallbackGroups}=await import('../frontend/static/js/app/entry-copy.js');
  const options={groups:fallbackGroups}, s=await fixture(options), {page}=s;
  const checks=[], interval=3*60*60*1000;
  const advance=ms=>page.clock.fastForward(ms);
  const state=()=>page.evaluate(()=>{
    const e=AppShell.services.entry;
    const last=JSON.parse(localStorage.getItem('lxm_entry_last_played_at_v2'));
    const round=JSON.parse(localStorage.getItem('lxm_entry_round_v2'));
    return {opened:e.startedAt,now:Date.now(),last,used:round?.used.length||0,phase:e.phase,
      playing:!!e.playing,prompt:!e.trigger.hidden,skip:!e.skipAnimation.hidden,
      scenes:document.querySelectorAll('.knock-scene').length,writes:window.startWrites};
  });
  const ready=async()=>{
    await until(page,()=>!!window.AppShell?.services.entry);
    assert(await page.evaluate(()=>AppShell.services.entry.catalog.updated));
    await until(page,()=>AppShell.services.entry.pageReady && AppShell.services.entry.audioReady &&
      !AppShell.services.entry.trigger.hidden,'ready to play');
    return state();
  };
  const reload=async()=>{
    await page.reload({waitUntil:'domcontentloaded'});
    return ready();
  };
  const checkStart=async(label,before,manual=false)=>{
    const start=await state();
    assert.equal(start.last,start.now,label);
    assert.equal(start.used,before.used+1,label);
    assert.deepEqual([start.playing,start.skip,start.prompt,start.scenes,start.writes],[true,true,false,1,1],label);
    if(!manual) assert(start.last-start.opened>=1000 && start.last-start.opened<=1100,JSON.stringify(start));
    await advance(200);
    await tap(page,'#app-entry-skip-animation');
    await advance(1300);
    const after=await state();
    assert.deepEqual([after.phase,after.last,after.used,after.scenes,after.writes],
      ['choice',start.last,start.used,0,1],label);
    checks.push({label,before,start,after});
    return after;
  };
  const auto=async(label,before)=>{
    await advance(999);
    const preview=await state();
    assert.deepEqual([preview.playing,preview.prompt,preview.last,preview.writes],[false,true,before.last,0],label);
    await advance(61);
    return checkStart(label,before);
  };
  const noAuto=async(label,before)=>{
    await advance(1500);
    const prompt=await state();
    assert.deepEqual([prompt.prompt,prompt.playing,prompt.writes],[true,false,0],label);
    await advance(1600); await advance(550); await advance(680);
    const after=await state();
    assert.deepEqual([after.phase,after.scenes,after.writes,after.last,after.used],
      ['choice',0,0,before.last,before.used],label);
    checks.push({label,before,after});
  };
  const timeout=setTimeout(()=>s.browser.close(),60000).unref();
  try {
    await page.addInitScript(()=>{
      window.startWrites=0;
      const set=Storage.prototype.setItem;
      Storage.prototype.setItem=function(key,value) {
        if(key==='lxm_entry_last_played_at_v2') window.startWrites++;
        return set.apply(this,arguments);
      };
    });
    await page.clock.install({time:new Date(2026,0,1,8,59,59)});
    await page.clock.pauseAt(new Date(2026,0,1,9,0,0));
    await open(s);
    const fresh=await ready();
    assert.equal(fresh.last,null);
    const first=await auto('first open, skip counts once',fresh);
    const recent=await reload();
    assert.equal(recent.last,first.last);
    await noAuto('immediate reload',recent);

    await open(s,'feed');
    const next=await ready();
    await advance(1500);
    assert((await state()).prompt);
    await tap(page,'#app-entry-progress');
    const manual=await checkStart('manual within three hours resets the interval',next,true);
    assert(manual.last>first.last);
    await advance(manual.last+interval-1-manual.now);
    const almost=await reload();
    assert.equal(almost.opened-almost.last,interval-1);
    await noAuto('one millisecond early, no delayed start while open',almost);
    await page.evaluate(ms=>localStorage.setItem('lxm_entry_last_played_at_v2',String(Date.now()-ms)),interval);
    const exact=await reload();
    assert.equal(exact.opened-exact.last,interval);
    await auto('exactly three hours',exact);

    const toNight=await page.evaluate(()=>{
      const d=new Date(); d.setHours(23,59,50,0);
      return d.getTime()-Date.now();
    });
    await advance(toNight);
    assert.equal((await state()).phase,'choice');
    const night=await auto('over three hours, new open only',await reload());
    await advance(11000);
    const tomorrow=await reload();
    assert(tomorrow.opened-night.last<15000);
    await auto('first open after local midnight',tomorrow);

    await page.evaluate(()=>localStorage.clear());
    const cleared=await reload();
    assert.equal(cleared.last,null);
    await auto('storage cleared',cleared);
    await page.evaluate(()=>localStorage.clear());
    const early=await reload();
    await advance(700);
    await tap(page,'#app-entry-progress');
    await checkStart('early tap takes precedence, no second play',early,true);

    await page.evaluate(()=>localStorage.clear());
    const pending=await reload();
    await page.evaluate(()=>{AppShell.lifecycle.freeze('hidden');void AppShell.lifecycle.resume();});
    await noAuto('suspend and resume cannot start a pending performance',pending);

    await reload();
    const other=await s.context.newPage();
    try {
      await other.goto(s.origin+'/api/app/entry-copy');
      const now=await page.evaluate(()=>Date.now());
      await other.evaluate(at=>localStorage.setItem('lxm_entry_last_played_at_v2',String(at)),now);
      await noAuto('a start in another tab cancels the pending auto play',await state());
    } finally { await other.close(); }

    await page.evaluate(()=>localStorage.clear());
    options.groups=[];
    await page.reload({waitUntil:'domcontentloaded'});
    await until(page,()=>!!window.AppShell?.services.entry);
    assert(await page.evaluate(()=>AppShell.services.entry.catalog.updated));
    await until(page,()=>AppShell.services.entry.pageReady && AppShell.services.entry.audioReady);
    await advance(3100); await advance(550); await advance(680);
    const off=await state();
    assert.deepEqual([off.phase,off.playing,off.writes,off.last,off.used],['choice',false,0,null,0]);
    checks.push({label:'empty catalog, no play and no charge',off});
    options.groups=fallbackGroups;
    await auto('re-enabled after empty catalog',await reload());
    assert.deepEqual(s.errors,[]);
    evidence(s,'entry-auto',checks);
  } finally {clearTimeout(timeout);await s.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
