// Run against the two isolated gateways with the current shell build and standalone resources.
const { chromium } = require(process.env.HOME_PLAYWRIGHT_PATH || 'playwright');
const assert = require('node:assert/strict');
const modes = {shell:process.env.STAR_SHELL_URL, legacy:process.env.STAR_LEGACY_URL};
const scope = {enabled:true, zodiac:true, tarot:true, wish:true, date:'2026-11-29',default_sign:'sagittarius'};
const token = uid => 'test.' + Buffer.from(JSON.stringify({user_id:uid})).toString('base64url') + '.test';

async function open(page, origin, path, mode) {
  await page.goto(origin + '/pages/' + path, {waitUntil:'domcontentloaded'});
  if (mode === 'shell') await page.locator('#app-entry-direct').click();
}
async function scenario(browser, mode, origin, uid) {
  const context = await browser.newContext({viewport:{width:402,height:874}, reducedMotion:'reduce'});
  const page=await context.newPage();
  try {
    await page.addInitScript(value => {
      sessionStorage.setItem('lxm_home_loader_done','1');
      if (value) localStorage.setItem('token',value);
    },uid ? token(uid) : null);
    const calls = [];
    const flags = {...scope};
    await page.route('**/api/**', async route => {
      const path = new URL(route.request().url()).pathname;
      calls.push(path);
      const data = path.endsWith('/scope') ? flags : path.includes('catalog') ? {tracks:[]} : {list:[]};
      await route.fulfill({json:{code:0,data,message:'success'}});
    });
    await open(page,origin,'index.html',mode);
    const actions = page.locator('.home-quick-btn');
    assert.deepEqual((await actions.allTextContents()).map(t=>t.trim().replace(/\s+/g,'')),
        ['语音通话','她的日记','记忆星云','一起养宠','背景音乐']);
    await page.getByRole('button',{name:'打开背景音乐面板'}).click();
    await page.getByRole('dialog',{name:'背景音乐'}).waitFor();
    await page.getByRole('button',{name:'收起音乐面板'}).click();
    if (!uid) {
      for (const name of ['语音通话','记忆星云']) {
        await page.getByRole('button',{name,exact:true}).click();
        await page.locator('#auth-login-modal.is-open').waitFor();
        await page.locator('#auth-login-modal .auth-modal-close').click();
      }
    }
    await page.locator('[data-star-entry]').click();
    await page.waitForURL(/\/pages\/xingyu\.html(?:\?|$)/);
    await page.locator('[data-star-root][data-view="home"]').waitFor();
    assert.equal(await page.locator('#auth-login-modal.is-open').count(),0);
    await open(page,origin,'xingyu.html?view=history',mode);
    await page.locator('[data-view="history"]').waitFor();
    flags.enabled = false;
    await open(page,origin,'xingyu.html?view=history',mode);
    await page.getByText('每日星语暂未开放',{exact:true}).waitFor();
    if (!uid) assert(!calls.some(p=>p.includes('/daily-star/me/')));
    await open(page,origin,'index.html',mode);
    await page.locator('[data-star-entry][data-state=closed]').waitFor({state:'hidden'});
    await page.waitForFunction(()=>document.querySelector('[data-star-entry]')?.hidden);
    await page.getByRole('button',{name:'一起养宠'}).click();
    await page.waitForURL('**/pages/pet.html');
    console.log(mode,uid?'account':'guest','home, modal, deep link, refresh and closure passed');
  } finally { await context.close(); }
}
(async()=>{
  assert(Object.values(modes).every(Boolean),'set STAR_SHELL_URL and STAR_LEGACY_URL for isolated gateways');
  const browser = await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true});
  try {
    for (const [mode,origin] of Object.entries(modes)) for (const uid of [null,21]) await scenario(browser,mode,origin,uid);
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
