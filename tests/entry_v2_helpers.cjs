// Local Chrome against an isolated, versioned AppShell build.
const {setup} = require('./appshell_browser_helpers.cjs');
const fs = require('node:fs');
const out = process.env.ENTRY_EVIDENCE;
const {setTimeout:delay} = require('node:timers/promises');
async function fixture(options={}) {
  const s=await setup({minimalRoutes:false, async api(req,res,url) {
    res.setHeader('Content-Type','application/json');
    const data = url.pathname==='/api/app/entry-copy' ? {groups:await options.groups || []} :
      url.pathname==='/api/bgm/catalog' && options.music ? options.music :
      {catalog_version:1,default_track_id:null,tracks:[],items:[],posts:[],messages:[],total:0,count:0,has_more:false};
    res.end(JSON.stringify({code:0,data}));
  }});
  if(out) fs.mkdirSync(out,{recursive:true});
  return s;
}
async function until(page,predicate,message='condition') {
  const start=Date.now();
  while (Date.now()-start<6000) {
    if(await page.evaluate(predicate)) return;
    await delay(30);
  }
  throw Error(message+': '+JSON.stringify(await page.evaluate(()=>({
    phase:window.AppShell?.services.entry?.phase,current:window.AppShell?.router.current?.phase,
    page:window.AppShell?.router.current?.route.name, error:window.AppShell?.router.current?.error?.message,
    visible:document.querySelector('#app-entry')?.innerText
  }))));
}
async function pause(page) {
  await page.clock.install({time:new Date('2026-01-01T00:00:00Z')});
  await page.clock.pauseAt(new Date('2026-01-01T00:00:01Z'));
}
async function open(s,name='index',page=s.page) {
  await page.goto(s.origin+'/pages/'+name+'.html',{waitUntil:'domcontentloaded'});
  await until(page,()=>!!window.AppShell?.services.entry,'entry');
}
async function tap(page, selector) {
  const element=page.locator(selector);
  const box=await element.boundingBox();
  if(!box) throw Error('no hit target '+selector);
  await page.mouse.click(box.x+box.width/2,box.y+box.height/2);
}
async function shot(page,name) {
  if(out) await page.screenshot({path:out+'/'+name+'.png'});
}
function evidence(s,name,checks) {
  if(out) fs.writeFileSync(out+'/'+name+'.json',JSON.stringify({build:s.config.buildId, date:new Date().toISOString(), checks},null,2)+'\n');
  console.log('PASS',name,checks.length,s.config.buildId);
}
module.exports={fixture,until,pause,open,tap,shot,evidence};
