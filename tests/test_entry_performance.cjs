const {setup} = require('./appshell_browser_helpers.cjs');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const dir = process.env.ENTRY_EVIDENCE;

(async () => {
  const s = await setup({minimalRoutes:false});
  const {page, config} = s;
  const snap = async name => {
    if (!dir) return;
    fs.mkdirSync(dir,{recursive:true});
    await page.screenshot({path:dir+'/'+name+'.png'});
  };
  try {
    await page.route('**/stage',r=>r.fulfill({contentType:'text/html',body:
      '<!doctype html><link rel="stylesheet" href="'+config.baseURL+'css/app-shell.css"><section class="app-entry"></section>'}));
    await page.clock.install({time:new Date('2026-01-01T00:00:00Z')});
    await page.clock.pauseAt(new Date('2026-01-01T00:00:01Z'));
    await page.goto(s.origin+'/stage');
    await page.evaluate(async base=>{
      const {EntryPerformance}=await import(base+'js/app/entry-performance.js');
      const {loadingFor,populateLoadingParticles}=await import(base+'js/app/entry-loading.js');
      const root=document.querySelector('.app-entry');
      root.innerHTML=loadingFor(HomeDaylight.current());
      populateLoadingParticles(root,false);
      await Promise.all([...root.querySelectorAll('img')].map(img=>img.decode()));
      window.begin=async(first_text,second_text)=>{
        window.run?.clear();
        const run=window.run=new EntryPerformance();
        const start=performance.now();
        window.results=[];
        await run.ready;
        return run.play(root,{id:'BUSINESS-ID-03', first_text,second_text},status=>results.push([status,performance.now()-start]));
      };
    },config.baseURL);
    for (const [name,a,b,width,height] of [
      ['rain','我在思考。','好吧，在发呆。',390,844],
      ['short','你','呀',320,568], ['limits','一二三四五六七？','一二三四五六七八九！',320,640],
      ['long','想好开场白了。','……刚才还记得。',430,932],
    ]) {
      await page.setViewportSize({width,height});
      assert(await page.evaluate(([a,b])=>begin(a,b),[a,b]));
      let t=0;
      const at=async (ms,expected,shot) => {
        await page.clock.runFor(ms-t); t=ms;
        const out=await page.evaluate(()=>{
          const el=document.querySelector('.knock-caption'), cursor=el.querySelector('i');
          const bounds=el.getBoundingClientRect(), c=cursor.getBoundingClientRect();
          const title=document.querySelector('.home-loading-title');
          const actions=document.querySelector('.app-entry-actions').getBoundingClientRect();
          const lights=getComputedStyle(document.querySelector('.home-loading-particles'));
          return {text:el.textContent, font:getComputedStyle(el).fontFamily===getComputedStyle(title).fontFamily,
            centred:Math.abs((bounds.left+bounds.right)/2-innerWidth/2)<1, inside:bounds.left>=0 && c.right<=innerWidth,
            clear:lights.pointerEvents==='none' && lights.maskImage!=='none' && !document.querySelector('.knock-bubbles'),
            above:bounds.bottom<actions.top, end:Math.abs(bounds.right-c.left)<4, results,
            visible:document.body.innerText, wave:getComputedStyle(document.querySelector('.loading-avatar-ripple')).animationName};
        });
        assert.equal(out.text,expected);
        assert(out.font&&out.centred&&out.end&&out.inside&&out.above&&out.clear,JSON.stringify(out));
        assert(!out.visible.includes('BUSINESS-ID')&&!out.visible.includes('03'));
        assert.equal(out.wave,'knock-wave');
        assert.deepEqual(out.results,ms===10000?[['complete',10000]]:[]);
        if(shot) await snap(shot);
      };
      await at(750,'',name==='rain'?'knock-turn':null);
      await at(2450,'',name==='rain'?'knock-open':null);
      await at(4700,a,name==='rain'?'knock-first':null);
      await at(5100,a);
      if(name==='rain') await at(5500,'我在思');
      await at(5920,'',name==='rain'?'knock-empty':null);
      await at(8700,b,name==='short'?'stars-short':null);
      await at(9999,b);
      await at(10000,b,'knock-end-'+name);
      console.log(name,width,height,'complete',t);
    }
    await page.evaluate(()=>begin('你好。','你好呀！'));
    await page.clock.runFor(3200);
    await page.evaluate(()=>run.stop());
    await page.clock.runFor(11000);
    assert.deepEqual(await page.evaluate(()=>results),[['cancelled',3200]]);
    assert.equal(await page.locator('.knock-caption').count(),0);
    assert.equal(await page.locator('.home-loading-particles').evaluate(el=>getComputedStyle(el).maskImage),'none');
    await page.route('**/character.*.webp',r=>r.abort());
    await page.evaluate(()=>{window.HTMLImageElement.prototype.decode = () => Promise.reject(Error('decode error'));});
    assert(!await page.evaluate(()=>begin('你','好')));
    assert.equal(await page.locator('.knock-scene').count(),0);
    assert.deepEqual(s.errors,[]);
    console.log('cancelled, unavailable OK',config.buildId);
  } finally { await s.close(); }
})().catch(e=>{console.error(e);process.exitCode=1;});
