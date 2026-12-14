const {fixture,until,pause,open,tap,shot,evidence}=require('./entry_v2_helpers.cjs');
const assert=require('node:assert/strict');
const group=(id,a,b)=>({id:'NOT-FOR-DISPLAY-'+id,first_text:a,second_text:b});
const original=group('08','我在思考。','好吧，在发呆。');
const round=page=>page.evaluate(()=>JSON.parse(localStorage.getItem('lxm_entry_round_v2')));
const skip='#app-entry-skip-animation';
const advance=(page,ms)=>page.clock.fastForward(ms);
const start=async page=>{
  await until(page,()=>document.querySelector('#app-entry-knock')?.hidden===false);
  await advance(page,2000);
  assert(await page.locator('#app-entry-knock').isVisible());
  await tap(page,'#app-entry-progress');
  assert(await page.locator(skip).isVisible());
  assert.equal(await page.locator('.knock-scene').count(),1);
  const box=await page.locator(skip).boundingBox();
  assert(box.x>190 && box.y<40);
  assert.equal(await page.locator('.app-entry-actions:visible').count(),0);
  return round(page);
};
const state=page=>page.evaluate(()=>{
  const e=AppShell.services.entry;
  return {t:Date.now()-e.startedAt,phase:e.phase,playing:e.playing,outcome:e.outcome,
    deadline:!!e.deadlineReached,ready:e.pageReady,retry:!e.retryButton.hidden,buttons:e.element.querySelectorAll('.app-entry-actions button:enabled').length,
    caption:e.element.querySelector('.knock-caption')?.textContent??null,visible:e.element.innerText};
});
const choice=async (page,skipped,pair=original)=>{
  const s=await state(page);
  assert.equal(s.phase,'choice',JSON.stringify(s));
  assert.equal(s.buttons,2);
  assert(!s.visible.includes('NOT-FOR-DISPLAY') && !s.visible.includes('08'));
  assert.equal(await page.locator('.app-entry-actions:visible').count(),1);
  assert.equal(await page.locator(skip).isVisible(),false);
  assert.equal(s.caption,skipped?null:pair.second_text);
  if(skipped) {
    assert(!s.visible.includes(pair.second_text) && s.visible.includes('林小梦'));
    assert.equal(await page.locator('.home-loading-brand').evaluate(el=>getComputedStyle(el).opacity),'1');
    assert(await page.locator('#loading-avatar').isVisible());
  } else {
    assert.equal(await page.locator('.knock-scene.is-still').count(),1);
    assert.equal(await page.locator('.knock-body').isVisible(),true);
  }
  return s;
};
(async()=>{
  const options={groups:[original]};
  const s=await fixture(options), {page}=s, checks=[];
  const timeout=setTimeout(()=>s.browser.close(),60000).unref();
  try {
    await pause(page);
    // These manual scenarios deliberately start the animation at t=2s.
    const recent=await page.evaluate(()=>Date.now());
    await page.addInitScript(at=>{
      if (!localStorage.getItem('lxm_entry_last_played_at_v2')) localStorage.setItem('lxm_entry_last_played_at_v2',String(at));
    },recent);
    for(const skipped of [false,true]){
      await open(s);
      await until(page,()=>AppShell.services.entry.pageReady);
      const before=await start(page);
      await advance(page,3300);
      const middle=await state(page);
      assert(middle.caption && original.first_text.startsWith(middle.caption) && middle.caption!==original.first_text);
      // Repeated preparation notifications straddle skip/completion.
      await page.evaluate(()=>AppShell.services.entry.prepared());
      if(skipped) await tap(page,skip);
      else await advance(page,6700);
      await page.evaluate(()=>AppShell.services.entry.prepared());
      const result=await choice(page,skipped);
      assert.equal(result.t,skipped?5300:12000);
      await page.waitForTimeout(400);
      await shot(page,skipped?'entry-skipped':'entry-complete');
      await advance(page,11000);
      await choice(page,skipped);
      assert.deepEqual(await round(page),before);
      checks.push({before,middle,result,after:await round(page)});
    }
    for(const skipped of [false,true]){
      const gate=Promise.withResolvers(), times=[];
      await page.route('**/templates/feed.html',async r=>{await gate.promise;await r.continue().catch(()=>{});},{times:1});
      try {
        await open(s,'feed');
        const before=await start(page);
        times.push(await state(page));
        await advance(page,3000);
        if(skipped) await tap(page,skip);
        const at5=await state(page);
        assert.equal(at5.playing,!skipped); assert.equal(at5.buttons,0); assert(!at5.retry);
        if(skipped) {
          assert(at5.visible.includes('正在准备页面') && at5.caption===null);
          await shot(page,'entry-skip-wait');
        }
        times.push(at5);
        await advance(page,2999); const t=await state(page);
        assert(!t.deadline && !t.retry && t.buttons===0);
        times.push(t); await advance(page,1);
        const at8=await state(page);
        assert.equal(at8.t,8000); assert(at8.deadline && !at8.ready && at8.buttons===0);
        assert.equal(at8.retry,skipped); assert.equal(at8.playing,!skipped);
        times.push(at8);
        if(!skipped) {
          await advance(page,4000);
          const at12=await state(page);
          assert.equal(at12.t,12000);
          assert(at12.retry && at12.buttons===0 && !at12.playing && at12.caption===original.second_text);
          times.push(at12);
          await shot(page,'entry-complete-retry');
        }
        await tap(page,'#app-entry-retry');
        await until(page,()=>AppShell.services.entry.phase==='choice','retry recovers');
        times.push(await choice(page,skipped));
        assert.equal(await page.evaluate(()=>AppShell.router.current.route.name),'feed');
        assert.deepEqual(await round(page),before);
        checks.push({before,times,after:await round(page)});
      } finally {gate.resolve();}
    }

    // A basic homepage is mounted, but its separate decoration still hasn't decoded.
    for (const skipped of [false,true]) {
      const gate=Promise.withResolvers();
      const hold=async r=>{await gate.promise;await r.continue().catch(()=>{});};
      await page.route('**/js/pages/home.js',hold);
      try {
        await open(s);
        await page.evaluate(()=>{
          const decode=HTMLImageElement.prototype.decode;
          HTMLImageElement.prototype.decode=function(){
            return this.classList.contains('home-scene-core')?new Promise(()=>{}):decode.call(this);
          };
        });
        const before=await start(page);
        await advance(page,2000);
        gate.resolve();
        await until(page,()=>AppShell.router.current?.phase==='mounted');
        await advance(page,1000);
        if(skipped) await tap(page,skip);
        const at5=await state(page);
        assert(!at5.ready && !at5.buttons && !at5.retry && at5.playing===!skipped);
        await advance(page,2999);
        assert.equal(await page.evaluate(()=>HomeStartup.phase),'loading');
        await advance(page,1);
        const at8=await state(page);
        assert.equal(at8.t,8000);
        assert(at8.deadline && at8.playing===!skipped && !at8.retry);
        assert.deepEqual(await page.evaluate(()=>[HomeStartup.phase,HomeStartup.forced]),['ready',true]);
        assert.equal(at8.buttons,skipped?2:0);
        if(!skipped) await advance(page,4000);
        const result=await choice(page,skipped);
        assert.deepEqual(await round(page),before);
        checks.push({basicHome:true,before,at5,at8,result,after:await round(page)});
      } finally { gate.resolve();await page.unroute('**/js/pages/home.js',hold); }
    }
    // The public response edits the line actually drawn, without scripting the RNG.
    const z=group('Z','已用过。','下一轮见。'), c=group('C','新来的。','欢迎我吗？');
    const old=[z,group('P','刚刚是谁？','你的敲窗声。'),group('Q','今天有雨？','好像是的。')];
    await page.evaluate(([z,groups])=>{
      localStorage.setItem('lxm_entry_catalog_v2',JSON.stringify({at:Date.now(),groups}));
      localStorage.setItem('lxm_entry_round_v2',JSON.stringify({used:[z.id],last:z.id}));
    },[z,old]);
    const response=Promise.withResolvers();
    options.groups=response.promise;
    await open(s,'feed');
    const first=await start(page);
    const a=old.find(g=>g.id===first.last),b=old.find(g=>g!==z&&g!==a);
    assert(a && a!==z);
    await advance(page,3400);
    const during=await state(page);
    assert(during.caption && a.first_text.startsWith(during.caption) && during.caption!==a.first_text);
    const edited={...a,second_text:'听见你啦！'};
    options.groups=[z,edited,c];
    response.resolve(options.groups);
    assert(await page.evaluate(()=>AppShell.services.entry.catalog.updated));
    const active=await page.evaluate(()=>AppShell.services.entry.catalog.groups().map(g=>g.id));
    assert.deepEqual(active,[z.id,a.id,c.id]);
    assert.deepEqual(await round(page),first);
    await advance(page,1300);
    assert.equal((await state(page)).caption,a.first_text);
    await advance(page,5300);
    const end=await choice(page,false,a);
    await shot(page,'entry-before-edit');
    const later=[];
    for(let i=0;i<4;i++) {
      await open(s,'feed');
      await page.evaluate(()=>AppShell.services.entry.catalog.updated);
      const current=await start(page);
      if(!i) assert.deepEqual(current.used,[z.id,a.id,c.id]);
      if(i===1) assert.notEqual(current.last,c.id);
      assert.notEqual(current.last,b.id);
      const pair=options.groups.find(g=>g.id===current.last);
      await advance(page,4600);
      assert.equal((await state(page)).caption,pair.first_text);
      await advance(page,5400);
      const result=await choice(page,false,pair);
      later.push({current,result});
      if(current.last===a.id) break;
    }
    assert.equal(later.at(-1).current.last,a.id);
    assert.equal(later.at(-1).result.caption,edited.second_text);
    await shot(page,'entry-after-edit');
    checks.push({first,a,b,c,during,active,end,later});

    // AC10 continues across an actual remount. Keep the original queued callback.
    await page.clock.resume();
    await page.evaluate(()=>localStorage.removeItem('lxm_entry_round_v2'));
    await page.addInitScript(()=>{
      window.writes=0; window.starts=0;
      const set=Storage.prototype.setItem, append=Element.prototype.append;
      Storage.prototype.setItem=function(key,value){if(key==='lxm_entry_round_v2') writes++;return set.apply(this,arguments);};
      Element.prototype.append=function(el){if(el?.classList?.contains('knock-scene')) starts++;return append.apply(this,arguments);};
    });
    await open(s,'feed');
    await until(page,()=>AppShell.services.entry.pageReady && !AppShell.services.entry.trigger.hidden);
    await tap(page,'#app-entry-progress');
    await page.locator('#app-entry-knock').dispatchEvent('click');
    const before=await round(page);
    const recovered=await page.evaluate(async()=>{
      const opening=AppShell.services.entry;
      window.late=opening.scene.onEnd;
      AppShell.lifecycle.freeze('hidden');
      await AppShell.lifecycle.resume();
      return {same:opening===AppShell.services.entry,first:opening.scene.first.join(''),second:opening.scene.second.join('')};
    });
    const pair=options.groups.find(g=>g.id===before.last);
    assert.deepEqual(recovered,{same:true,first:pair.first_text,second:pair.second_text});
    assert.deepEqual(await round(page),before);
    await tap(page,skip);
    const skipped=await choice(page,true,pair);
    await tap(page,'#app-entry-direct');
    await until(page,()=>AppShell.services.entry.phase==='done');
    const final=await page.evaluate(()=>{
      late('complete');
      const e=AppShell.services.entry;
      e.prepared();e.ready(true);e.finishLoading();
      return {starts,writes,phase:e.phase,overlays:document.querySelectorAll('#app-entry,.app-entry-actions,.knock-scene').length,route:AppShell.router.current.route.name};
    });
    assert.deepEqual(final,{starts:1,writes:1,phase:'done',overlays:0,route:'feed'});
    assert.deepEqual(await round(page),before);
    checks.push({scenario:'AC10',before,recovered,skipped,final,after:await round(page)});
    assert.deepEqual(s.errors,[]);
    evidence(s,'entry-outcome',checks);
  } finally {clearTimeout(timeout);await s.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
