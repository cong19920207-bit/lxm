const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {setup}=require('./appshell_browser_helpers.cjs');
const evidence=process.env.APPSHELL_EVIDENCE_DIR||'docs/design/h5-appshell/execution/evidence/step-019';
const token=n=>'e30.'+Buffer.from(JSON.stringify({user_id:n})).toString('base64url')+'.fixture';
let mode='success',held=[],posts=[];
(async()=>{
 const s=await setup({minimalRoutes:false,api(req,res,url){
  const reply=(code,data,message)=>{if(res.writableEnded)return;res.writeHead(200,{'Content-Type':'application/json'});res.end(JSON.stringify({code,data,message}))};
  if(req.method==='POST'&&url.pathname.startsWith('/api/auth/')){
   let raw='';req.on('data',c=>raw+=c);req.on('end',()=>{const body=JSON.parse(raw||'{}');posts.push({path:url.pathname,keys:Object.keys(body),username:body.username});const send=()=>mode==='limit'?reply(400,{remaining_seconds:61},'限制'):reply(0,{token:token(1)});if(mode==='delay')held.push(()=>reply(0,{token:token(1)}));else setTimeout(send,120)});return;
  }
  if(url.pathname==='/api/bgm/catalog')return reply(0,{tracks:[]});
  if(url.pathname==='/api/relationship/status')return reply(0,{level:0});
  return reply(0,{items:[],messages:[],posts:[],count:0});
 }});
 const mounted=async name=>s.page.waitForFunction(n=>window.AppShell?.router.current?.route.name===n&&AppShell.router.current.phase==='mounted',name);
 const nav=async n=>{await s.page.evaluate(n=>AppShell.router.navigate('/pages/'+n+'.html'),n);await mounted(n)};
 async function enterSite() {
  await s.page.locator('#app-entry[data-phase="choice"] #app-entry-direct').click();
  await s.page.locator('#app-entry').waitFor({state:'detached'});
 }
 const fill=async(panel,user='abcdef')=>{const p=panel==='register'?'reg':panel;await s.page.locator('#'+p+'-username').fill(user);await s.page.locator('#'+p+'-password').fill('abc12345');if(panel!=='login')await s.page.locator('#'+p+'-password2').fill('abc12345')};
 try{
  await s.page.goto(s.origin+'/pages/login.html');await enterSite();await mounted('login');
  assert.equal(posts.length,0);assert.equal(await s.page.locator('#btn-login').isDisabled(),true);
  await s.page.locator('#login-username').fill('ab');await s.page.locator('#login-password').focus();assert.match(await s.page.locator('#login-username-error').textContent(),/6-20/);
  await s.page.locator('[data-login-panel=register]').click();await fill('register');await s.page.locator('[data-login-eye=reg-password]').click();assert.equal(await s.page.locator('#reg-password').getAttribute('type'),'text');await s.page.locator('[data-login-eye=reg-password]').click();
  await s.page.locator('#btn-register').evaluate(b=>{b.click();b.click()});await s.page.waitForFunction(()=>document.querySelector('#panel-login').classList.contains('active')&&document.querySelector('#login-username').value==='abcdef');
  assert.equal(posts.length,1);assert.equal(await s.page.evaluate(()=>AppShell.services.auth.snapshot().authenticated),false);assert.equal(await s.page.locator('#reg-password').inputValue(),'');assert.equal(await s.page.locator('#reg-password2').inputValue(),'');
  await s.page.locator('[data-login-panel=reset]').click();await fill('reset');await s.page.locator('#btn-reset').click();await s.page.waitForFunction(()=>document.querySelector('#panel-login').classList.contains('active'));assert.equal(posts.length,2);assert.deepEqual(posts[1].keys,['username','new_password','confirm_password']);assert.equal(await s.page.evaluate(()=>AppShell.services.auth.snapshot().authenticated),false);
  mode='limit';await fill('login');await s.page.locator('#btn-login').click();await s.page.waitForFunction(()=>document.querySelector('.toast-container:last-child')?.textContent.includes('2分钟'));assert.equal(await s.page.locator('#btn-login').isDisabled(),false);
  // Cancel a pending panel, then submit its replacement; the old response must not take over the new form.
  mode='delay';await s.page.locator('#btn-login').click();await s.page.waitForTimeout(200);await s.page.locator('[data-login-panel=register]').click();assert.equal(await s.page.locator('#login-password').inputValue(),'');held.shift()();await s.page.waitForTimeout(100);assert.equal(await s.page.evaluate(()=>AppShell.services.auth.snapshot().authenticated),false);assert.equal(await s.page.locator('#panel-register').evaluate(n=>n.classList.contains('active')),true);
  await s.page.locator('#panel-register [data-login-panel=login]').click();await fill('login');await s.page.locator('#btn-login').click();await s.page.waitForTimeout(200);await s.page.evaluate(()=>{window.oldLoginRoot=AppShell.router.current.root;window.oldLoginScope=AppShell.router.current.context.scope});await nav('settings');held.shift()();await s.page.waitForTimeout(100);assert.equal(await s.page.evaluate(()=>AppShell.services.auth.snapshot().authenticated),false);assert.equal(await s.page.evaluate(()=>oldLoginScope.inspect().resources),0);assert.equal(await s.page.evaluate(()=>oldLoginRoot.querySelector('#login-password').value),'');
  await nav('login');await fill('login');await s.page.locator('#btn-login').click();await s.page.waitForTimeout(200);await s.page.evaluate(t=>AppShell.services.auth.accept(t),token(2));held.shift()();await s.page.waitForTimeout(100);assert.equal(await s.page.evaluate(()=>AppShell.services.auth.snapshot().principalId),'2');assert.equal(await s.page.evaluate(()=>AppShell.router.current.route.name),'login');
  // Deliberate external identity change disposes the old standalone root. Refresh starts a fresh owner.
  await s.page.reload();await enterSite();await mounted('login');await s.page.evaluate(()=>{AppShell.services.auth.clear();});await mounted('login');
  mode='success';await fill('login');await s.page.locator('#remember-me').check();await s.page.evaluate(()=>{window.loginCommits=[];const commit=AppShell.router.commit.bind(AppShell.router);AppShell.router.commit=(route,prepared,options)=>{loginCommits.push(route.name);return commit(route,prepared,options)}});await s.page.locator('#btn-login').evaluate(b=>{b.click();b.click()});await mounted('index');
  assert.deepEqual(await s.page.evaluate(()=>loginCommits),['index']);assert.equal(await s.page.evaluate(()=>localStorage.getItem('remember_username')),'abcdef');assert.equal(await s.page.evaluate(()=>AppShell.services.auth.snapshot().principalId),'1');
  await nav('login');assert.equal(await s.page.locator('#login-username').inputValue(),'abcdef');assert.equal(await s.page.locator('#remember-me').isChecked(),true);assert.equal(await s.page.locator('#login-password').inputValue(),'');
  // Real private guard redirects once without reading a private page, then close/reload/Back do not loop.
  await s.page.evaluate(()=>AppShell.services.auth.clear());await mounted('login');const diaryBefore=s.requests.filter(r=>r.path==='/api/diary/list').length;await s.page.evaluate(()=>AppShell.router.navigate('/pages/diary.html'));await mounted('index');await s.page.locator('#auth-login-modal.is-open').waitFor();assert.equal(s.requests.filter(r=>r.path==='/api/diary/list').length,diaryBefore);assert.equal(await s.page.locator('#auth-login-modal.is-open').count(),1);await s.page.locator('.auth-modal-close').click();await s.page.reload();await enterSite();await mounted('index');assert.equal(await s.page.locator('#auth-login-modal.is-open').count(),0);
  await nav('login');await s.page.goBack();await mounted('index');assert.equal(await s.page.locator('#auth-login-modal.is-open').count(),0);await s.page.waitForTimeout(100);assert.equal(await s.page.evaluate(()=>AppShell.router.current.route.name),'index');
  await nav('login');await s.page.setViewportSize({width:1280,height:900});fs.mkdirSync(evidence,{recursive:true});await s.page.waitForTimeout(800);await s.page.screenshot({path:evidence+'/login-desktop.png'});await s.page.setViewportSize({width:390,height:844});await s.page.waitForTimeout(300);await s.page.screenshot({path:evidence+'/login-narrow.png'});assert.deepEqual(s.errors,[]);
  fs.writeFileSync(evidence+'/login-browser.json',JSON.stringify({status:'PASS',layer:'Actual standalone Login/Home/Settings/shared modal and Chrome; controlled authentication and late responses; media continuity separately verified.',build:s.config.buildId,posts,errors:s.errors},null,2)+'\n');console.log('PASS standalone three panels, no auto-login on registration/reset, one success navigation, stale attempts, remember and private guard/history');
 }catch(error){console.error(await s.page.evaluate(()=>({route:window.AppShell?.router.current?.route.name,text:document.body.innerText.slice(-900)})),s.errors);throw error}finally{held.forEach(send=>send());await s.close()}
})().catch(error=>{console.error(error);process.exitCode=1});
