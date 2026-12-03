const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),http=require('node:http'),{chromium}=require('playwright');
const root=path.resolve(__dirname,'..'),requests=[];let browser;const at='2026-11-01T01:00:00';
const petLabels=['概览','宠物与记录','规则与成本','素材与运行配置','AI 与文案','任务与修复','版本与操作日志'];

async function visibleMenuIcons(menu) {
  const links=menu.getByRole('link');
  assert.deepEqual(await links.allTextContents(),petLabels);
  const glyphs=await links.evaluateAll(items=>items.map(link=>{
    const icon=link.querySelector('[data-icon][aria-hidden="true"]');
    if(!icon || !icon.getBoundingClientRect().width) return '';
    const glyph=icon.dataset.icon;
    return getComputedStyle(icon,'::before').content.includes(glyph) ? glyph.replaceAll('\uFE0F','') : '';
  }));
  assert.ok(glyphs.every(Boolean));
  assert.equal(new Set(glyphs).size,petLabels.length);
  return glyphs;
}
const server=http.createServer((req,res)=>{const u=new URL(req.url,'http://localhost');if(u.pathname.startsWith('/api/admin/pet')){requests.push({method:req.method,path:u.pathname,query:u.search});let data;
if(u.pathname.endsWith('/permissions'))data={role:'observer',actions:[]};
else if(u.pathname.endsWith('/overview/population'))data={adopted_ids:['pet-right'],active_ids:['pet-right'],tiers:{daily:1},denominator:1,runtime:{ai_enabled:false},at};
else if(u.pathname.endsWith('/overview/requests'))data={attempt_ids:['attempt-right'],formal_ids:['attempt-right'],debug_ids:[],unknown_ids:['attempt-right'],usage_missing_ids:['attempt-right'],event_ids:['event-right'],attempts:[{id:'attempt-right',state:'unknown'}],at};
else if(u.pathname.endsWith('/overview/health'))data={issues:[],health:[{kind:'care',coverage:'not_covered',pending_ids:[]}],at};
else if(u.pathname.endsWith('/overview/budgets')){res.writeHead(500);res.end(JSON.stringify({code:500,message:'budget_read_failed'}));return;}
else if(u.pathname.endsWith('/pets'))data={list:[{id:'pet-right',name:'宠物',stage:'puppy',tier:'daily',adopted_at:at,account:'active'}],total:21,page:2,page_size:20,at};
else if(u.pathname.endsWith('/pets/pet-right'))data={profile:{id:'pet-right',name:'宠物',birth_date:'2026-10-01'},state:{stage:'puppy',settled_at:at},version_refs:[{id:'version-right',domain:'rules',version:1}],at};
else if(u.pathname.endsWith('/facts'))data={list:[{id:'event-right',event_type:'adopted',source:'actual_execution'}],total:1,page:1,page_size:20,at};
else {res.writeHead(404);res.end('{}');return;}res.setHeader('Content-Type','application/json');res.end(JSON.stringify({code:0,data}));return;}
try{const file=path.join(root,decodeURIComponent(u.pathname));res.setHeader('Content-Type',({'.html':'text/html;charset=utf-8','.js':'text/javascript','.css':'text/css'})[path.extname(file)]||'application/octet-stream');res.end(fs.readFileSync(file));}catch{res.writeHead(404);res.end();}});
(async()=>{await new Promise(r=>server.listen(0,'127.0.0.1',r));browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});const page=await browser.newPage();await page.addInitScript(()=>{sessionStorage.setItem('admin_token','fixture');sessionStorage.setItem('admin_role','observer');});const errors=[];page.on('pageerror',e=>errors.push(e.message));
await page.goto(`http://127.0.0.1:${server.address().port}/admin/pages/pet.html?section=pets&page=2&band=daily&at=${at}`);
const petMenu=page.locator('.sidebar .menu-group').filter({has:page.locator('.menu-group-title', {hasText:'养宠管理'})});
assert.equal(await petMenu.count(),1,'养宠管理 is a sidebar group');
const desktopIcons=await visibleMenuIcons(petMenu);
const existingIcons=await page.locator('.sidebar').evaluate(sidebar=>{
  const other=Array.from(sidebar.querySelectorAll('[data-icon]:not(.pet-nav-icon)'),el=>el.dataset.icon);
  return (sidebar.textContent+other.join('')).replaceAll('\uFE0F','');
});
assert.ok(desktopIcons.every(icon=>!existingIcons.includes(icon)),'pet icons are distinct from the rest of the sidebar');
assert.match(await petMenu.evaluate(node=>node.previousElementSibling.textContent),/生活流/,'养宠管理 immediately follows 生活流');
assert(await petMenu.getByRole('link',{name:'宠物与记录',exact:true}).isVisible());
assert.equal(await petMenu.locator('[aria-current="page"]').textContent(),'宠物与记录');
await page.setViewportSize({width:390,height:844});
await page.locator('.pet-mobile-nav > summary').click();
const mobileMenu=page.getByRole('navigation',{name:'养宠管理导航'});
assert.deepEqual(await visibleMenuIcons(mobileMenu),desktopIcons);
assert.equal(await mobileMenu.locator('[aria-current="page"]').textContent(),'宠物与记录');
assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
await page.setViewportSize({width:1280,height:720});
await petMenu.locator('.menu-group-title').click();assert.equal(await petMenu.getByRole('link',{name:'概览',exact:true}).isVisible(),false);
await petMenu.locator('.menu-group-title').click();assert(await petMenu.getByRole('link',{name:'概览',exact:true}).isVisible());
assert.equal(await page.locator('main #pet-nav').count(),0,'sections move out of the content area');
await page.getByRole('link',{name:'宠物',exact:true}).click();await page.getByRole('link',{name:'事实 / 日记录',exact:true}).click();await page.getByText('event-right · adopted',{exact:true}).click();assert(await page.getByText('actual_execution',{exact:true}).isVisible());await page.getByRole('link',{name:'返回宠物列表'}).click();assert(page.url().includes('page=2')&&page.url().includes('band=daily'));assert(await page.getByRole('button',{name:'退出登录'}).isVisible());assert(requests.every(x=>x.method==='GET'));await petMenu.getByRole('link',{name:'概览',exact:true}).click();await page.getByText('budget_read_failed',{exact:true}).waitFor();assert.equal(await petMenu.locator('[aria-current="page"]').textContent(),'概览');await page.getByText('请求记录与统计依据（1）',{exact:true}).click();assert(await page.getByText('attempt-right · unknown',{exact:true}).isVisible());assert(await page.getByText('care · 尚未覆盖 · 待处理 0',{exact:true}).isVisible());assert.deepEqual(errors,[]);await page.screenshot({path:'/private/tmp/lxm-pet-admin-read.png',fullPage:true});console.log('PASS actual admin HTML sidebar hierarchy/collapse/highlight, observer list/detail/source IDs/back preserves filters; GET only; fixture API');})().catch(e=>{console.error(e);process.exitCode=1;}).finally(async()=>{await browser?.close();server.close();});
