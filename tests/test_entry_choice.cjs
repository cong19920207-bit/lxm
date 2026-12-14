// Real AppShell, entry listeners, player, HTMLMediaElement and router.
// The catalog, tone, direction result, identity change and wait clock are controlled.
const {fixture,until,pause,open,tap,evidence}=require('./entry_v2_helpers.cjs');
const {tone}=require('./appshell_audio_fixtures.cjs');
const assert=require('node:assert/strict');
const track={id:'knock-tone',name:'开场检查',audio_url:'https://entry-media.invalid/tone.wav',
  media_version:'1',duration_seconds:2,cover_url:null,cover_version:null};
const probes=async page=>{
  const wav=tone();
  await page.route(track.audio_url,r=>r.fulfill({contentType:'audio/wav',headers:{'Access-Control-Allow-Origin':'*'},body:wav}));
  await page.addInitScript(()=>{
    const events=window.entryEvents=[];
    let source=null;
    const mark=kind=>events.push({kind,click:source,t:performance.now()});
    const listen=EventTarget.prototype.addEventListener;
    EventTarget.prototype.addEventListener=function(type,fn,opts){
      if(type==='click' && ['app-entry-primary','app-entry-direct','app-entry-skip-animation','app-entry-knock'].includes(this.id)){
        const original=fn;
        fn=function(event){
          source=event.isTrusted?this.id:'synthetic'; mark('click');
          try { return original.call(this,event); } finally { source=null; }
        };
      }
      return listen.call(this,type,fn,opts);
    };
    const play=HTMLMediaElement.prototype.play;
    HTMLMediaElement.prototype.play=function(...args){mark('play');return play.apply(this,args);};
    Object.defineProperty(window,'DeviceOrientationEvent',{configurable:true,value:class {
      static requestPermission(){
        mark('permission');
        return new Promise(resolve=>{window.answer=value=>{mark(value);resolve(value);};});
      }
    }});
    const watch=(owner,key,install)=>Object.defineProperty(owner,key,{configurable:true,set(value){
      Object.defineProperty(owner,key,{configurable:true,writable:true,enumerable:true,value});
      install(value);
    }});
    const trace=(obj,name,label)=>{
      const original=obj[name];
      obj[name]=function(...args){mark(label(...args));return original.apply(this,args);};
    };
    watch(window,'AppShell',shell=>{
      watch(shell.services,'audio',audio=>{
        trace(audio,'prepareEntry',()=> 'prepare');
        trace(audio,'enter',({music})=>music?'music':'pause');
      });
      watch(shell.services,'entry',entry=>{
        trace(entry,'reveal',()=> 'enter');
        shell.services.auth.subscribe(()=>mark('identity'));
      });
    });
  });
};

const read=async page=>page.evaluate(()=>{
  const {entry,auth,audio}=AppShell.services;
  const count=key=>entryEvents.filter(e=>e.kind===key).length;
  return {phase:entry.phase,route:AppShell.router.current?.route.name,target:location.pathname,
    prepare:count('prepare'),plays:count('play'),requests:count('permission'),enters:count('enter'),
    intent:audio.state().intent,tilt:HomePreferences.readTilt().enabled,epoch:auth.authEpoch,principal:auth.snapshot().principalId,
    overlays:document.querySelectorAll('#app-entry').length,events:[...entryEvents]};
});

(async()=>{
  const s=await fixture({groups:[{id:'ACTUAL-TEST-ID',first_text:'请说暗号。',second_text:'刚才那一敲就算啦。'}],
    music:{catalog_version:1,default_track_id:track.id,tracks:[track]}});
  const {page}=s, checks=[];
  const advance=ms=>page.clock.fastForward(ms);
  const prepare=async(name,path,reload=false)=>{
    if(reload) {
      await page.reload({waitUntil:'domcontentloaded'});
      await until(page,()=>!!window.AppShell?.services.entry);
    } else await open(s,name);
    await until(page,()=>AppShell.services.entry.pageReady && AppShell.services.entry.audioReady &&
      !document.querySelector('#app-entry-knock').hidden,'ready for interaction');
    if(path==='untapped') {
      await advance(3050);await advance(550);await advance(680);
    } else {
      await advance(1200);
      if(path==='automatic') {
        assert(await page.locator('#app-entry-skip-animation').isVisible());
      } else {
        assert(await page.locator('#app-entry-knock').isVisible());
        await tap(page,'#app-entry-progress');
      }
      if(path==='skip') {await advance(3300);await tap(page,'#app-entry-skip-animation');}
      else await advance(10000);
    }
    const pre=await read(page);
    assert.equal(pre.phase,'choice',JSON.stringify(pre));
    assert.equal(pre.route,name);assert.equal(pre.target,'/pages/'+name+'.html');
    assert.deepEqual([pre.prepare,pre.plays,pre.requests,pre.enters,pre.overlays],[1,0,0,0,1],JSON.stringify(pre));
    assert(!pre.events.some(e=>e.kind==='pause'||e.kind==='music'));
    const text=await page.locator('.app-entry-actions').innerText();
    for(const label of ['背景音乐','倾斜互动','进入时开启，可随时关闭。','开启并进入','直接进入']) assert(text.includes(label));
    assert.equal(await page.locator('.app-entry-actions button:enabled').count(),2);
    assert.equal(await page.locator('.knock-scene').count(),['complete','automatic'].includes(path)?1:0);
    return pre;
  };
  const finish=async(name,primary)=>{
    await advance(900);
    const after=await read(page);
    assert.deepEqual([after.phase,after.enters,after.overlays,after.route,after.target],
      ['done',1,0,name,'/pages/'+name+'.html'],JSON.stringify(after));
    if(!primary) assert.deepEqual([after.intent,after.tilt],['pause',false]);
    return after;
  };
  const primary=async()=>{
    await tap(page,'#app-entry-primary');
    const pending=await read(page);
    assert.deepEqual([pending.phase,pending.requests,pending.enters],['permission',1,0]);
    for(const event of ['music','permission','play']) {
      const calls=pending.events.filter(e=>e.kind===event);
      assert(calls.length>0 && calls[0].click==='app-entry-primary',JSON.stringify(pending));
    }
    return pending;
  };
  const timeout=setTimeout(()=>s.browser.close(),75000).unref();
  try {
    await probes(page);
    await pause(page);
    const automatic=await prepare('index','automatic');
    await tap(page,'#app-entry-direct');
    const silent=await finish('index',false);
    assert.deepEqual([silent.plays,silent.requests],[0,0]);
    checks.push({name:'index',path:'automatic',button:'direct',pre:automatic,after:silent});
    for(const name of ['index','feed']) for(const path of ['untapped','complete','skip']) for(const button of ['primary','direct']) {
      const pre=await prepare(name,path,button==='direct');
      if(button==='primary') {
        await primary();
        await page.evaluate(()=>answer('denied'));
      } else await tap(page,'#app-entry-direct');
      const after=await finish(name,button==='primary');
      if(button==='direct'){
        assert.deepEqual([after.plays,after.requests],[0,0]);
        assert(after.events.some(e=>e.kind==='pause' && e.click==='app-entry-direct'));
      } else assert.equal(after.tilt,false);
      checks.push({name,path,button,pre,after});
    }
    // The 10-second permission clock starts after the complete performance.
    await prepare('feed','complete');
    const start=await primary();
    const direct=page.locator('#app-entry-direct');
    await advance(9999);
    const before=await read(page);
    assert.equal(before.enters,0);assert(await direct.isDisabled());
    await advance(1);
    const budget=await read(page);
    assert.equal(budget.phase,'permission');assert.equal(budget.enters,0);
    assert(await direct.isEnabled());assert(await page.locator('#app-entry-primary').isDisabled());
    await tap(page,'#app-entry-direct');
    const after=await finish('feed',false);
    await page.evaluate(()=>answer('granted'));
    assert.deepEqual(await page.evaluate(()=>[HomePreferences.readTilt().enabled,AppShell.services.entry.phase]),[false,'done']);
    checks.push({scenario:'permission wait',start,at9999:before,at10000:budget,after,late:await read(page)});

    // Isolate identity invalidation from a lifecycle freeze and from navigation.
    await prepare('feed','skip');
    const old=await primary();
    await page.clock.resume();
    await page.evaluate(()=>{
      window.initialOpening=AppShell.services.entry;
      const token='stub.'+btoa(JSON.stringify({user_id:407}))+'.stub';
      AppShell.services.auth.accept(token);
    });
    await until(page,()=>AppShell.router.current?.phase==='mounted' && AppShell.router.current.context.valid(),'new principal mounted');
    const changed=await read(page);
    assert.equal(changed.principal,'407');assert(changed.epoch>old.epoch);
    assert.equal(changed.phase,'choice'); assert.equal(changed.enters,0);
    await page.evaluate(()=>answer('granted'));
    await page.waitForTimeout(150);
    const late=await read(page);
    assert.deepEqual([late.tilt,late.enters,late.phase,late.route,late.overlays],[false,0,'choice','feed',1]);
    assert(await page.evaluate(()=>initialOpening===AppShell.services.entry && !AppShell.lifecycle.frozen));
    assert.deepEqual(late.events.filter(e=>['permission','identity','granted'].includes(e.kind)).map(e=>e.kind),['permission','identity','granted']);
    await tap(page,'#app-entry-direct');
    await until(page,()=>AppShell.services.entry.phase==='done');
    checks.push({scenario:'identity change',old,changed,late,final:await read(page)});
    assert.deepEqual(s.errors,[]);
    evidence(s,'entry-choice',checks);
  } finally {clearTimeout(timeout);await s.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
