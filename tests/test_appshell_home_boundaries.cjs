const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');const{setup}=require('./appshell_browser_helpers.cjs');
(async()=>{
 const results=[];
 for(const mode of ['failed-core-and-avatar','pending-core','watchdog','native-startup-resume']){
  const s=await setup({minimalRoutes:false,nativeBfcache:true,api(req,res,url){res.writeHead(200,{'Content-Type':'application/json'});res.end(JSON.stringify({code:0,data:url.pathname==='/api/feed/list'?{posts:[]}:{catalog_version:1,tracks:[]}}))},fault(req,res,url){
   if(url.pathname==='/away'){res.writeHead(200,{'Content-Type':'text/html'}).end('<!doctype html><title>Away</title><p>Independent document</p>');return true}
   const core=/\/home-scene\/v4\/(background|character)\./.test(url.pathname),avatar=url.pathname.includes('/home-thumbnails/');
   if(['pending-core','watchdog'].includes(mode)&&core)return true;
   if(mode==='failed-core-and-avatar'&&(core||avatar)){res.writeHead(404).end();return true}
  }});
  try{
   if(mode==='watchdog')await s.page.addInitScript(()=>{
    // Simulate a stalled five-second core gate while preserving the independent eight-second watchdog.
    const native=window.setTimeout;
    window.setTimeout=(callback,ms,...args)=>ms>=4000&&ms<=5000?0:native(callback,ms,...args);
   });
   if(mode==='native-startup-resume')await s.page.addInitScript(()=>{
    const decode=HTMLImageElement.prototype.decode;
    HTMLImageElement.prototype.decode=function(){
     return this.matches('.home-scene-core') ? new Promise(resolve=>setTimeout(resolve,1700)) : decode.call(this);
    };
   });
   await s.page.goto(s.origin+'/pages/index.html',{waitUntil:'domcontentloaded'});
   let originalStart;
   if(mode==='native-startup-resume'){
    await s.page.waitForFunction(()=>window.AppShell?.lifecycle&&window.HomeStartup?.phase==='loading');
    originalStart=await s.page.evaluate(()=>HomeStartup.startedAt);await s.page.goto(s.origin+'/away');await s.page.goBack({waitUntil:'commit'});
    await s.page.waitForFunction(()=>window.AppShell?.lifecycle?.events.some(e=>e.type==='pageshow'&&e.persisted)&&!AppShell.lifecycle.frozen);
    assert.equal(await s.page.evaluate(()=>HomeStartup.startedAt),originalStart,'BFCache cannot restart the absolute startup deadline');
   }
   await s.page.waitForFunction(()=>window.HomeStartup?.phase==='ready',null,{timeout:10000});
   const result=await s.page.evaluate(()=>({elapsed:HomeStartup.releasedAt-HomeStartup.startedAt,releases:HomeStartup.releases,forced:HomeStartup.forced,mode:HomeStartup.sceneMode,avatar:document.querySelector('#linxiaomeng-avatar').style.visibility,scene:HomeScene.current.inspect()}));
   assert.equal(result.releases,1);
   if(mode==='failed-core-and-avatar'){assert.equal(result.mode,'legacy');assert.equal(result.avatar,'hidden');assert.equal(result.scene.running,false)}
   if(mode==='pending-core'){assert.ok(result.elapsed>=5000&&result.elapsed<7500);assert.equal(result.forced,false)}
   if(mode==='watchdog'){assert.ok(result.elapsed>=7900&&result.elapsed<8500);assert.equal(result.forced,true)}
   await s.page.locator('#app-entry-direct').click();
   await s.page.getByRole('button',{name:'语音通话',exact:true}).click();await s.page.waitForSelector('#auth-login-modal.is-open');assert.deepEqual(s.errors,[]);results.push({mode,result,build:s.config.buildId});
  }catch(error){console.error('HOME_BOUNDARY',mode,await s.page.evaluate(()=>({text:document.body.innerText,phase:window.HomeStartup?.phase,route:window.AppShell?.router?.current?.phase,errors:window.AppShell?.router?.current?.error?.stack})),s.errors);throw error}finally{await s.close()}
 }
 if(process.env.APPSHELL_EVIDENCE_DIR){fs.mkdirSync(process.env.APPSHELL_EVIDENCE_DIR,{recursive:true});fs.writeFileSync(path.join(process.env.APPSHELL_EVIDENCE_DIR,'home-boundaries.json'),JSON.stringify({layer:'Actual Home module, real Chrome timers; controlled image failures/stalls and stalled core gate',results},null,2)+'\n')}
 console.log('PASS failed core/finite avatar fallback, real 5s image budget, real absolute 8s watchdog and usable guest entry');
})().catch(e=>{console.error(e);process.exitCode=1});
