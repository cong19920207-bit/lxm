const { chromium }=require(process.env.HOME_PLAYWRIGHT_PATH || 'playwright');
const fs=require('node:fs');
const assert=require('node:assert/strict');
const tokens=()=>JSON.parse(fs.readFileSync(process.env.STAR_BROWSER_TOKENS,'utf8'));
const modes=()=>Object.entries({shell:process.env.STAR_SHELL_URL,legacy:process.env.STAR_LEGACY_URL});
async function launch(){return chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});}
async function visit(page,mode,origin,path){
  await page.goto(origin+'/pages/'+path,{waitUntil:'domcontentloaded'});
  if(mode==='shell')await page.locator('#app-entry-direct').click();
}
async function login(page,value){
  await page.evaluate(token=>{
    if(window.AppShell?.services.auth){if(token)AppShell.services.auth.accept(token);else AppShell.services.auth.clear();}
    else{if(token)localStorage.setItem('token',token);else localStorage.removeItem('token');window.dispatchEvent(new StorageEvent('storage',{key:'token'}));}
  },value||null);
}
async function setup(browser,uid){
  const context=await browser.newContext({viewport:{width:402,height:874},reducedMotion:'reduce'});
  await context.addInitScript(({uid,all})=>{
    if(!sessionStorage.getItem('star-fixture-ready')){
      if(uid)localStorage.setItem('token',all[uid]);sessionStorage.setItem('star-fixture-ready','1');
    }
    sessionStorage.setItem('lxm_home_loader_done','1');
  },{uid,all:tokens()});
  const page=await context.newPage();page.setDefaultTimeout(6500);
  const calls=[];
  await page.route('**/api/**',r=>{
    const path=new URL(r.request().url()).pathname;
    if(path.startsWith('/api/daily-star/')){calls.push([r.request().method(),path]);return r.continue();}
    return r.fulfill({json:{code:0,data:path.includes('catalog')?{tracks:[]}:{list:[]},message:'success'}});
  });
  return {page,context,calls};
}
module.exports={launch,visit,login,setup,modes,tokens,assert};
