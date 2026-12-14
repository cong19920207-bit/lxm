const {spawn} = require('node:child_process');
const {once} = require('node:events');
const {createInterface} = require('node:readline');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const {chromium} = require('playwright');
const admin = '/api/admin/entry-copy/groups';
const evidence = process.env.ENTRY_EVIDENCE;
const h5 = require('./entry_v2_helpers.cjs');

// Relay the public response from the same SQLite-backed FastAPI fixture used by
// the admin page. The guest browser has no admin storage or credentials.
async function checkPublishedRoutes(origin,pair,disable) {
  const site=await h5.fixture(), {page}=site, checks=[];
  const timeout=setTimeout(()=>site.browser.close(),60000).unref();
  try {
    let reads=0;
    await page.route('**/api/app/entry-copy',async route=>{
      const response=await page.request.get(origin+'/api/app/entry-copy');
      assert.equal(response.status(),200);
      reads++;
      await route.fulfill({response});
    });
    await h5.pause(page);
    for(const name of ['index','feed','settings','chat','login','diary','memory','relationship','pet','xingyu']) {
      const guarded=['diary','memory','relationship'].includes(name);
      await h5.open(site,name);
      assert(await page.evaluate(()=>AppShell.services.entry.catalog.updated));
      await h5.until(page,()=>AppShell.services.entry.pageReady && !AppShell.services.entry.trigger.hidden,name);
      assert.equal(await page.locator('#auth-login-modal.is-open').count(),0);
      await page.clock.fastForward(700);
      assert(await page.locator('#app-entry-knock').isVisible());
      await h5.tap(page,'#app-entry-progress');
      await page.clock.fastForward(4650);
      assert.equal(await page.locator('.knock-caption').textContent(),pair.first_text);
      await page.clock.fastForward(5350);
      assert.equal(await page.locator('.knock-caption').textContent(),pair.second_text);
      assert.equal(await page.locator('#auth-login-modal.is-open').count(),0);
      assert.equal(await page.locator('#app-entry-direct:enabled').count(),1);
      await h5.tap(page,'#app-entry-direct');
      await page.clock.fastForward(900);
      await h5.until(page,()=>AppShell.services.entry.phase==='done');
      if(guarded) await h5.until(page,()=>!!document.querySelector('#auth-login-modal.is-open'));
      const actual=await page.evaluate(()=>({route:AppShell.router.current.route.name,
        login:!!document.querySelector('#auth-login-modal.is-open'),round:JSON.parse(localStorage.getItem('lxm_entry_round_v2'))}));
      assert.equal(actual.route,guarded?'index':name);
      assert.equal(actual.round.last,pair.id);
      checks.push({requested:name,...actual});
    }
    await disable();
    await h5.open(site);
    assert(await page.evaluate(()=>AppShell.services.entry.catalog.updated));
    await page.evaluate(()=>AppShell.services.entry.scene.ready);
    await h5.until(page,()=>AppShell.services.entry.pageReady && AppShell.services.entry.audioReady);
    await page.clock.fastForward(1200);
    assert.equal(await page.locator('#app-entry-knock').isVisible(),false);
    await h5.tap(page,'#app-entry-progress');
    await page.clock.fastForward(1900);await page.clock.fastForward(550);await page.clock.fastForward(680);
    assert.equal(await page.locator('#app-entry-direct:enabled').count(),1);
    assert.equal(await page.locator('.knock-scene').count(),0);
    assert.equal(reads,11);
    assert.deepEqual(site.errors,[]);
    checks.push({pair,reads,afterDisable:'no prompt, no scene, direct entry enabled'});
    h5.evidence(site,'entry-published-routes',checks);
  } finally { clearTimeout(timeout); await site.close(); }
}
async function shot(page, name) {
  if (!evidence) return;
  fs.mkdirSync(evidence, {recursive: true});
  await page.screenshot({path: evidence + '/' + name + '.png'});
}

async function check(browser, {port,tokens}, role) {
  const page = await browser.newPage({viewport: {width: 1360, height: 790}});
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  page.setDefaultTimeout(5000);
  await page.addInitScript(({role,token}) => {
    sessionStorage.setItem('admin_role', role);
    sessionStorage.setItem('admin_username', role);
    sessionStorage.setItem('admin_token', token);
  }, {role, token: tokens[role]});
  const origin = 'http://127.0.0.1:' + port;
  async function read(path = admin) {
    const resp = await page.request.get(origin + path, {headers:{Authorization:'Bearer ' + tokens[role]}});
    assert.equal(resp.status(), 200);
    const result = await resp.json();
    assert.equal(result.code, 0);
    return result.data;
  }
  const el = s => page.locator(s);
  const click = s => el(s).click();
  const text = async s => el(s).textContent();
  await page.goto(origin + '/admin/pages/entry-copy.html');
  await el('.menu-item.active').filter({hasText: '入场动画文案配置'}).click();
  await el('#page-number').getByText('第 1 页').waitFor();
  if (role === 'observer') {
    assert.equal((await read()).total, 2);
    await el('#groups tr').first().waitFor();
    assert.equal(await el('#groups button, #add:visible').count(), 0);
    await el('#add').dispatchEvent('click');
    assert.equal(await el('#editor').isVisible(), false);
    await shot(page, 'admin-readonly');
    await click('#deleted');
    await el('#empty').waitFor();
    assert.equal(await el('#groups button, #add:visible').count(), 0);
  } else {
    const first = '一二三四五六七？', second = '一二三四五六七八九！';
    await click('#add');
    await page.fill('#first_text', '　 ');
    await page.fill('#second_text', second);
    assert.match(await text('#first_text-error'), /空格/);
    assert(await el('#save').isDisabled());
    await page.fill('#first_text', first + '！');
    assert.equal(await text('#first_text-count'), '9 / 8');
    assert.match(await text('#first_text-error'), /最多/);
    assert(await el('#save').isDisabled());
    await page.fill('#first_text', first);
    await page.fill('#second_text', second + '。');
    assert.equal(await text('#second_text-count'), '11 / 10');
    assert.match(await text('#second_text-error'), /最多/);
    assert(await el('#save').isDisabled());
    await page.fill('#second_text', second);
    assert.equal(await text('#first_text-count'), '8 / 8');
    assert.equal(await text('#second_text-count'), '10 / 10');
    assert(await el('#save').isEnabled());
    await shot(page, 'admin-limit');
    await click('#save');
    await page.getByText(/已新增文案组/).waitFor();
    const group = (await read()).list.find(g => g.first_text === first);
    assert(group && !group.enabled && group.second_text === second);
    const row = el('#groups tr').filter({hasText: group.id});
    await row.getByText('编辑').click();
    assert((await text('#editor-hint')).includes(group.id));
    await page.fill('#first_text', role === 'super_admin' ? '你在吗？' : '我在思考。');
    await page.fill('#second_text', '好吧，在发呆。');
    await page.route('**/groups/' + group.id, route => route.fulfill({status:500}), {times:1});
    await click('#save');
    await page.getByText(/保存失败/).waitFor();
    assert.equal(await el('#second_text').inputValue(), '好吧，在发呆。');
    assert.deepEqual((await read()).list.find(g => g.id === group.id), group);
    assert((await row.textContent()).includes(first));
    await shot(page, 'admin-failed');
    await click('#save');
    await page.getByText('文案组已保存').waitFor();
    const changed = (await read()).list.find(g => g.id === group.id);
    assert.deepEqual(changed, {...group, first_text: role === 'super_admin' ? '你在吗？' : '我在思考。', second_text:'好吧，在发呆。'});
    assert((await row.textContent()).includes(changed.second_text));
    await shot(page, 'admin-saved');
    const delivered = async () => (await read('/api/app/entry-copy')).groups;
    const deliveredPair = [{id:group.id, first_text:changed.first_text, second_text:changed.second_text}];
    const state = async (operation, message, expected) => {
      await row.getByRole('button', {name:operation, exact:true}).click();
      await el('#feedback').getByText(message, {exact:true}).waitFor();
      assert.deepEqual(await delivered(), expected);
    };
    await state('启用','已启用',deliveredPair);
    const disable=()=>state('停用','已停用',[]);
    if(role==='ops_admin') await checkPublishedRoutes(origin,deliveredPair[0],disable);
    else await disable();
    await state('启用','已启用',deliveredPair);
    await row.getByRole('button',{name:'删除'}).click();
    assert.equal(await text('#remove-first'),changed.first_text);
    assert.equal(await text('#remove-second'),changed.second_text);
    await shot(page,'admin-confirm');
    await click('#keep');
    assert.deepEqual(await delivered(), deliveredPair);
    await row.getByRole('button',{name:'删除'}).click();
    await page.route('**/groups/*/delete', route=>route.fulfill({status:500}), {times:1});
    await click('#remove');
    await el('#remove-error').getByText(/操作失败/).waitFor();
    assert.deepEqual(await delivered(), deliveredPair);
    await click('#remove');
    await page.getByText('已移至「已删除」').waitFor();
    assert.equal(await row.count(),0);
    assert.deepEqual(await delivered(),[]);
    await click('#deleted');
    await row.getByRole('button',{name:'恢复'}).waitFor();
    await shot(page,'admin-deleted');
    await state('恢复','已恢复，当前为停用',[]);
    assert.equal((await read()).list.find(g=>g.id===group.id).enabled,false);
    await shot(page,'admin-restored');
    await state('启用','已启用',deliveredPair);
    const logs = (await read('/api/admin/operation-logs?module=entry_copy&admin_username='+role)).list;
    const ordered = logs.sort((a,b)=>a.id-b.id);
    assert.deepEqual(ordered.map(l=>l.action),['create','edit','enable','disable','enable','delete','restore','enable']);
    let previous = null;
    for (const log of ordered) {
      const detail = await read('/api/admin/operation-logs/'+log.id);
      assert(detail.admin_username===role && detail.created_at);
      assert.deepEqual(JSON.parse(detail.before_value), previous);
      previous = JSON.parse(detail.after_value);
      assert.equal(previous.id,group.id);
    }
    assert.deepEqual(previous,{...changed,enabled:true});
    if (role === 'ops_admin') {
      await row.getByRole('button',{name:'编辑'}).click();
      await page.fill('#second_text','未保存，别发出。');
      await page.evaluate(async group=>{
        const {entryRound}=await import('/static/js/app/entry-copy.js');
        entryRound(window,()=>0)([group,{...group,id:'B'}],()=>true);
      },changed);
      const snapshot=async()=>({
        admin:(await read()).list.find(g=>g.id===changed.id), public:await delivered(),
        round:await page.evaluate(()=>JSON.parse(localStorage.getItem('lxm_entry_round_v2'))),
        lastPlay:await page.evaluate(()=>localStorage.getItem('lxm_entry_last_played_at_v2')),
      });
      const before=await snapshot();
      assert(Number(before.lastPlay)>0);
      assert.deepEqual(before,{admin:{...changed,enabled:true},public:deliveredPair,round:{used:[changed.id],last:changed.id},lastPlay:before.lastPlay});
      const writes=[];
      page.on('request',request=>{ if(request.method()!=='GET') writes.push(request.method()); });
      await click('#preview');
      await el('.knock-scene').waitFor();
      await click('#close-preview');
      await el('.knock-scene').waitFor({state:'detached'});
      assert.deepEqual(await snapshot(),before);
      await page.evaluate(()=>{
        const root=document.querySelector('#preview-stage').shadowRoot;
        const observer=new MutationObserver(()=>{
          const scene=root.querySelector('.knock-scene');
          if(!scene) return;
          window.previewStarted ??= performance.now();
          if(scene.classList.contains('is-still')){
            window.previewElapsed=performance.now()-previewStarted;
            observer.disconnect();
          }
        });
        observer.observe(root,{childList:true,subtree:true,attributes:true,attributeFilter:['class']});
      });
      await click('#preview');
      await el('.knock-scene').waitFor();
      await el('.knock-caption span').getByText('我在思考。',{exact:true}).waitFor({timeout:6000});
      assert(await el('#preview-stage .home-loading-particle').count()>0);
      assert.equal(await el('#preview-stage .knock-bubbles').count(),0);
      await shot(page,'admin-preview-first');
      assert.deepEqual(await snapshot(),before);
      await page.waitForFunction(()=>document.querySelector('#preview-stage').shadowRoot.querySelector('.knock-caption span').textContent==='');
      await el('.knock-caption span').getByText('未保存，别发出。',{exact:true}).waitFor();
      await el('#preview-status').getByText('预览结束').waitFor();
      const elapsed=await page.evaluate(()=>previewElapsed);
      console.log('Preview duration from first observed scene in ms',elapsed);
      assert(elapsed>=9700 && elapsed<10500);
      await shot(page,'admin-preview-end');
      await click('#close-preview');
      assert.deepEqual(await snapshot(),before);
      assert.equal(await el('#second_text').inputValue(),'未保存，别发出。');
      await page.route('**/character.*.webp', r=>r.abort());
      await click('#preview');
      await el('#preview-status').getByText(/素材加载失败/).waitFor();
      await click('#close-preview');
      await page.unroute('**/character.*.webp');
      assert.equal(await el('#second_text').inputValue(),'未保存，别发出。');
      await click('#cancel');
      await click('#add');
      await page.fill('#first_text',first);
      await page.fill('#second_text',second);
      for(let n=0;n<2;n++){
        await click('#preview');
        await el('.knock-scene').waitFor();
        await click('#close-preview');
        await el('.knock-scene').waitFor({state:'detached'});
      }
      await click('#cancel');
      assert.deepEqual(await snapshot(),before);
      assert.equal((await read()).total,2);
      assert.deepEqual(writes,[]);
      await shot(page,'admin-unchanged');
    }
    await state('停用','已停用',[]);
  }
  assert.deepEqual(errors, []);
  console.log(role, 'OK');
  await page.close();
}

(async () => {
  const server = spawn(process.env.ENTRY_PYTHON || '.venv-step001/bin/python', ['-m','tests.entry_copy_server'], {stdio:['ignore','pipe','inherit']});
  const lines = createInterface({input:server.stdout});
  let browser;
  try {
    const [line] = await Promise.race([once(lines,'line'),once(server,'exit').then(()=>{throw Error('server exited');})]);
    const config = JSON.parse(line);
    browser = await chromium.launch({executablePath:process.env.HOME_CHROME_PATH || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
    for (const role of ['super_admin','ops_admin','observer']) await check(browser, config, role);
  } finally {
    if (browser) await browser.close();
    if (server.exitCode == null) server.kill();
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
