const assert = require('node:assert/strict');
const {chromium} = require('playwright');
const base=process.env.FEED_TEST_BASE, roles=JSON.parse(process.env.FEED_TEST_ROLES), data=JSON.parse(process.env.FEED_TEST_DATA);
const names=['route','person_single','person_group','env_single','env_group'];
const title=['配图分类路由','人物单张提炼','人物组图提炼','环境单张提炼','环境组图提炼'];
const url=(p)=>base+'/admin/pages/'+p;
const pageName=k=>'feed-image-'+k.replaceAll('_','-')+'.html';
const has=async(p,selector,needle)=>p.waitForFunction(([sel,text])=>document.querySelector(sel)?.textContent.includes(text),[selector,needle]);
const headers=role=>({Authorization:'Bearer '+roles[role]});
async function authorized(browser,role) {
  const ctx=await browser.newContext({viewport:{width:1440,height:960}});
  await ctx.addInitScript(({role,token})=>{
    sessionStorage.setItem('admin_token',token);sessionStorage.setItem('admin_role',role);sessionStorage.setItem('admin_username',role);
  },{role,token:roles[role]});
  await ctx.route('**/*',route=>route.request().url().startsWith(base+'/')?route.continue():route.abort());
  const page=await ctx.newPage();page.setDefaultTimeout(5000);page.on('pageerror',e=>console.log('page error:',e.message));
  return {ctx,page};
}
async function confirmPublish(p, selector) {
  await p.locator(selector).click();await p.locator('#__ci_input').fill('CONFIRM');await p.locator('#__ci_ok').click();
}

async function checkImageMenuIcons(page) {
  const sidebar = page.locator('.sidebar');
  const icons = sidebar.locator('.feed-image-nav-icon');
  assert.deepEqual(await icons.evaluateAll(items => items.map(el => el.parentElement.textContent)), [...title, '生图请求 Prompt']);
  const otherIcons = await sidebar.evaluate(el => (el.textContent + Array.from(
    el.querySelectorAll('[data-icon]:not(.feed-image-nav-icon)'), item => item.dataset.icon).join('')).replaceAll('\uFE0F', ''));
  const seen = new Set();
  for (const icon of await icons.all()) {
    const symbol = await icon.getAttribute('data-icon');
    const glyph = symbol.replaceAll('\uFE0F', '');
    assert.ok(glyph && !seen.has(glyph) && !otherIcons.includes(glyph), symbol);
    seen.add(glyph);
    assert.equal(await icon.getAttribute('aria-hidden'), 'true');
    assert.ok(await icon.isVisible());
    assert.ok(await icon.evaluate(el => getComputedStyle(el, '::before').content.includes(el.dataset.icon)));
  }
}

async function rolesAndNavigation(browser) {
  for(const role of Object.keys(roles)){
    const {ctx,page}=await authorized(browser,role);
    for(const [i,name] of names.entries()){
      await page.goto(url(pageName(name)));await page.reload();
      if(['tech_ops','ops_admin'].includes(role)){
        await page.waitForURL('**/error.html?type=403');assert.equal(await page.locator('#cfg-save').count(),0);
      }else{
        await has(page,'.menu-group.expanded .menu-sub.active',title[i]);await page.locator('#edit-prompt_feed_image_'+name).waitFor();
        if (i === 0) await checkImageMenuIcons(page);
        assert.equal(await page.locator('#cfg-save').count(),role==='observer'?0:1);
        assert.equal(await page.locator('#edit-prompt_feed_image_'+name).evaluate(e=>e.readOnly),role==='observer');
      }
    }
    await page.goto(url('feed-image-request.html'));
    if (['tech_ops','ops_admin'].includes(role)) {
      await page.waitForURL('**/error.html?type=403');
    } else {
      await has(page,'.menu-group.expanded .menu-sub.active','生图请求 Prompt');
      await page.locator('#edit-prompt_feed_image_request').waitFor();
      assert.equal(await page.locator('#debug-preview').count(), role==='observer'?0:1);
    }
    await page.goto(url(role==='tech_ops'?'life-feed-system.html':'feed-posts.html'));
    assert.equal(await page.locator('.menu-sub').filter({hasText:'人物单张提炼'}).count(),['ops_admin','tech_ops'].includes(role)?0:1);
    if(role==='observer'){
      await page.goto(url('feed-posts.html?post='+data.hist.pid));
      await page.getByRole('tab',{name:'生图请求'}).click();
      assert.ok(await page.getByText('实际提交的提示词',{exact:true}).isVisible());
      assert.equal(await page.getByRole('link',{name:/草稿试跑/}).count(),0);
    }
    assert.equal((await page.request.get(base+'/api/admin/life-config?keys=prompt_feed_image_route',{headers:headers(role)})).status(),200);
    await ctx.close();
  }
}
async function configAndTrials(page) {
  let submittedTrials=0;
  page.on('request',r=>{if(r.method()==='POST' && r.url().endsWith('/image-trials'))submittedTrials++;});
  for(const name of names){
    const {pid,bid}=data[name], prompt='prompt_feed_image_'+name, model='deepseek_model_feed_image_'+name;
    const previousTrials=submittedTrials;
    await page.goto(url('feed-posts.html?post='+pid+'&batch='+bid));
    await page.getByRole('link',{name:(name==='route'?'分类路由':title[names.indexOf(name)])+'草稿试跑'}).click();
    await has(page,'#trial-context','正式输入快照');
    await page.locator('#edit-'+prompt).fill('页面草稿 '+name);
    await page.locator('#edit-'+model).fill('draft-M-'+name);
    await page.locator('#trial-run').click();await has(page,'#trial-status','先保存');
    if(name==='route'){
      await page.route('**/life-config/draft',r=>r.request().postDataJSON().config_key===model
        ?r.fulfill({json:{code:4001,message:'模拟模型草稿写入失败'}}):r.continue());
      await page.locator('#cfg-save').click();await has(page,'#config-feedback','失败');
      assert.equal(await page.locator('#edit-'+model).inputValue(),'draft-M-route');
      await page.unroute('**/life-config/draft');
    }
    await page.locator('#cfg-save').click();await has(page,'#version-'+model,'已保存草稿');
    await page.locator('#trial-preview').click();await has(page,'#trial-input','draft-M-'+name);
    await page.locator('#trial-run').click();await has(page,'#trial-status','已受理文本试跑');
    await page.locator('#trial-refresh').click();await has(page,'#trial-result','草稿试跑结果');
    assert.match(await page.locator('#trial-result').innerText(),name==='route'?/原正式任务未执行自动路由/:/原正式结果/);
    await page.reload();await has(page,'#trial-result','草稿试跑结果');
    if(name==='route'){
      await page.route('**/life-config/publish',r=>r.request().postDataJSON().config_key===model
        ?r.fulfill({json:{code:4001,message:'模型发布失败'}}):r.continue());
      await confirmPublish(page,'#cfg-publish');await has(page,'#config-feedback','模型发布失败');
      await has(page,'#active-'+prompt,'页面草稿');await page.unroute('**/life-config/publish');
    }
    await confirmPublish(page,'#cfg-publish');await has(page,'#active-'+model,'draft-M-'+name);
    await page.getByRole('link',{name:'返回原帖配图记录'}).click();await has(page,'#image-record-body','记录概况');
    assert.equal(await page.locator('#image-formal').inputValue(),bid);
    if(name==='person_single'){
      await page.getByRole('tab',{name:'提炼结果'}).click();
      const plan=page.getByRole('tabpanel',{name:'提炼结果'});
      assert.match(await plan.innerText(),/历史深蓝风衣/);
      assert.match(await plan.innerText(),/清晨树影/);
    }
    await page.locator('#image-history').selectOption({index:1});await has(page,'#image-record-body','草稿试跑结果');
    assert.equal(await page.getByRole('tab',{name:'生图请求'}).count(),0);
    await page.getByRole('button',{name:'关闭配图记录'}).click();
    await page.locator('.menu-sub').filter({hasText:title[names.indexOf(name)]}).click();
    await page.locator('#trial-post').waitFor();assert.equal(await page.locator('#trial-post').inputValue(),'');
    assert.equal(submittedTrials,previousTrials+1);
  }
}
async function moreRecords(page) {
  const h=data.hist;
  await page.goto(url('feed-posts.html?post='+h.pid));await has(page,'#image-record-body','运营修改后的新正文');
  assert.equal(await page.locator('#image-formal').inputValue(),h.second);
  const tab = name => page.getByRole('tab',{name,exact:true});
  const panel = name => page.getByRole('tabpanel',{name,exact:true});
  const recordReads = [];
  const onRead = request => { if(request.url().includes('/image-trace')) recordReads.push(request.url()); };
  page.on('request',onRead);
  await tab('分类路由').click();
  await page.getByText('画面主体 · 模型评估值',{exact:true}).click();
  await has(page,'#image-record-body details[open]','0.9');
  await tab('提炼结果').click();
  assert.match(await panel('提炼结果').innerText(), /A visible action in the same setting/);
  assert.equal(await panel('提炼结果').getByText(/^画面计划 [1-3]$/).count(),3);
  assert.doesNotMatch(await panel('提炼结果').innerText(), /请生成 3 张独立的朋友圈画面/);
  await tab('提炼结果').press('ArrowRight');
  assert.equal(await tab('生图请求').getAttribute('aria-selected'),'true');
  const request=panel('生图请求');
  assert.match(await request.innerText(), /请生成 3 张独立的朋友圈画面。\n自然生活随拍的构图/);
  assert.match(await request.innerText(), /ark-history-2/);
  assert.match(await request.innerText(), /1728x2304/);
  await request.getByText('实际提交的完整请求（1 份）',{exact:true}).click();
  const raw=JSON.parse(await request.locator('details[open] pre').innerText());
  assert.equal(raw.parameters.sequential_image_generation_options.max_images,3);
  // 使用隔离的剪贴板捕获复制内容，保留操作者的系统剪贴板。
  await page.evaluate(()=>Object.defineProperty(navigator,'clipboard',{configurable:true,value:{
    writeText:async text=>{window.copiedImageText=text;}
  }}));
  await request.getByRole('button',{name:'复制提示词'}).click();
  assert.equal(await page.evaluate(()=>window.copiedImageText),raw.parameters.prompt);
  await request.getByRole('button',{name:'复制请求'}).click();
  assert.deepEqual(JSON.parse(await page.evaluate(()=>window.copiedImageText)),raw);
  const desktop=page.viewportSize();
  await page.setViewportSize({width:390,height:720});
  for(const name of ['生图请求','提炼结果']) {
    await tab(name).click();
    const fits=await panel(name).evaluate(el=>{
      const box=el.getBoundingClientRect();
      return box.left>=0 && box.right<=innerWidth && el.scrollWidth<=el.clientWidth+1;
    });
    assert.ok(fits,name+' should wrap within the dialog');
  }
  await page.setViewportSize(desktop);
  await tab('图片结果').click();
  assert.equal(recordReads.length,0);
  page.off('request',onRead);
  assert.equal(await page.locator('#image-record-body figure img').count(),2);
  await has(page,'#image-record-body','error2，读取 https://assets.example/a.png?view=large 失败。');
  assert.match(await panel('图片结果').innerText(),/返回 1[\s\S]*返回 2[\s\S]*返回 3/);
  assert.ok(!(await page.locator('#image-record-body').textContent()).includes('private-test-signature'));
  await page.locator('#image-formal').selectOption(h.first);await has(page,'#image-record-body','error1');
  assert.equal(await tab('图片结果').getAttribute('aria-selected'),'true');
  assert.equal(await page.locator('#image-record-body figure img').count(),2);
  await page.route('**/image-trace*',r=>r.abort());
  await page.locator('#image-record-refresh').click();await has(page,'#image-record-body','读取失败');
  await page.unroute('**/image-trace*');await page.getByRole('button',{name:'重读记录'}).click();
  await has(page,'#image-record-body','error1');
  await tab('生图请求').click();
  assert.match(await request.innerText(),/一个总请求/);
  await page.goto(url('feed-posts.html?post='+data.prepared));await tab('生图请求').click();
  assert.match(await request.innerText(),/待提交/);
  assert.match(await request.innerText(),/等待提交的单图提示词/);
  assert.doesNotMatch(await request.innerText(),/实际提交的完整请求|已提交/);
  await page.goto(url('feed-posts.html?post='+data.extract_failed));await tab('生图请求').click();
  assert.match(await request.innerText(),/上游提炼失败/);
  assert.equal(await request.getByRole('button',{name:'复制请求'}).count(),0);
  await page.goto(url('feed-posts.html?post='+data.expired));await has(page,'#image-record-body','供应商结果未确认');
  assert.equal(await page.getByRole('button',{name:'补图'}).count(),0);
  await page.goto(url('feed-posts.html?post='+data.unknown));await has(page,'#image-record-body','原因未知');
  assert.equal(await tab('生图请求').count(),0);
  assert.equal(await page.locator('#image-record-body nav a').count(),0);
  await page.goto(url(pageName('route')));await page.locator('#trial-post').fill(String(data.legacy));
  await page.locator('#trial-post').press('Tab');await has(page,'#trial-context','当前正文试跑');
  await page.locator('#trial-n').fill('1');
  await page.locator('#trial-run').click();await has(page,'#trial-status','已保存草稿');
  await page.locator('#cfg-save').click();await has(page,'#version-prompt_feed_image_route','已保存草稿');
  await page.locator('#trial-run').click();await has(page,'#trial-status','已受理');
  await page.locator('#trial-refresh').click();await has(page,'#trial-result','无原正式输入与结果');
  const prior=await page.locator('#trial-history').inputValue();
  await page.locator('#cfg-discard').click();await page.locator('#__confirm_ok').click();
  await has(page,'#version-prompt_feed_image_route','无已保存草稿');
  await page.reload();await has(page,'#trial-result','草稿试跑结果');
  assert.equal(await page.locator('#trial-history').inputValue(),prior);
  await page.locator('#edit-prompt_feed_image_route').fill('未保存的编辑');
  await page.locator('.menu-sub').filter({hasText:'人物单张提炼'}).click();
  await page.locator('#leave-stay').click();assert.equal(await page.locator('#edit-prompt_feed_image_route').inputValue(),'未保存的编辑');
  await page.locator('.menu-sub').filter({hasText:'人物单张提炼'}).click();await page.locator('#leave-discard').click();
  await page.waitForURL('**/'+pageName('person_single'));
  await page.locator('#edit-prompt_feed_image_person_single').fill('保存离开时的临时草稿');
  await page.locator('.menu-sub').filter({hasText:'环境单张提炼'}).click();await page.locator('#leave-save').click();
  await page.waitForURL('**/'+pageName('env_single'));
  await page.locator('.menu-sub').filter({hasText:'人物单张提炼'}).click();
  await page.waitForFunction(()=>document.getElementById('edit-prompt_feed_image_person_single')?.value==='保存离开时的临时草稿');
  await page.locator('#edit-prompt_feed_image_person_single').fill('页面草稿 person_single');
  // 无需试跑可直接发布当前输入。
  await confirmPublish(page,'#cfg-publish');await has(page,'#config-feedback','已发布');
  await page.goto(url('life-feed-prompts.html'));
  const keys=await page.evaluate(()=>CONTENT_KEYS.map(x=>x.key));
  await page.route('**/life-config/publish',r=>r.request().postDataJSON().config_key===keys[1]?
    r.fulfill({json:{code:4001,message:'第二项失败'}}):r.continue());
  await confirmPublish(page,'#btn-publish-content');await has(page,'#prompt-feedback','第二项失败');
  await has(page,'#prompt-feedback','未执行');await page.unroute('**/life-config/publish');
}
async function trialFailures(page) {
  const {pid,bid}=data.env_group;
  await page.goto(url(pageName('route')+'?post='+pid+'&batch='+bid));
  await page.locator('#edit-prompt_feed_image_route').fill('延时结构失败');
  await page.locator('#cfg-save').click();await has(page,'#version-prompt_feed_image_route','已保存草稿');
  await page.locator('#trial-run').click();await has(page,'#trial-status','已受理');
  const first=await page.locator('#trial-history').inputValue();
  await has(page,'#trial-result','试跑中');assert.ok(await page.locator('#trial-run').isDisabled());
  const address=page.url();await page.goto(url('feed-posts.html'));await page.goto(address);
  await has(page,'#trial-result','模型返回结构无效');assert.equal(await page.locator('#trial-history').inputValue(),first);
  await page.reload();await has(page,'#trial-result','试跑失败');
  await page.locator('#edit-prompt_feed_image_route').fill('页面草稿 route');
  await page.locator('#cfg-save').click();await has(page,'#config-feedback','草稿已保存');
  await page.locator('#trial-run').click();await has(page,'#trial-status','已受理');
  assert.notEqual(await page.locator('#trial-history').inputValue(),first);
  await has(page,'#trial-result','试跑成功');
  await page.goto(url(pageName('person_single')+'?post='+pid+'&batch='+bid));await has(page,'#trial-context','正式输入快照');
  await page.locator('#trial-run').click();await has(page,'#trial-status','不匹配');
  await page.goto(url(pageName('env_group')+'?post='+data.failed));await has(page,'#trial-context','类型待确定');
  await page.locator('#trial-run').click();await has(page,'#trial-status','指定');
  await page.goto(url(pageName('env_single')+'?post='+data.zero));await has(page,'#trial-context','目标 0');
  await page.locator('#trial-run').click();await has(page,'#trial-status','无配图提炼输入');
  await page.goto(url(pageName('route')+'?post='+pid+'&batch='+bid));await has(page,'#trial-context','正式输入快照');
  await page.locator('#trial-post').fill(String(data.unknown));await page.locator('#trial-post').press('Tab');
  await has(page,'#trial-context','原因未知');await page.reload();await has(page,'#trial-context','原因未知');
  assert.ok(await page.locator('#trial-run').isDisabled());
}
async function posts(page){
  await page.goto(url('feed-posts.html'));await page.getByRole('button',{name:/查看配图记录/}).first().waitFor();
  assert.ok(await page.evaluate(()=>Math.abs(document.querySelector('.sidebar').getBoundingClientRect().right-
    document.querySelector('.admin-header').getBoundingClientRect().left)<1));
  for(const [status,pid,reason] of [
    ['route_failed',data.failed,'路由失败'], ['extract_failed',data.extract_failed,'提炼失败'],
    ['images_failed',data.images_failed,'图片全部失败'], ['auto_zero',data.zero,'自动任务抽到零张'],
    ['manual_unchecked',data.unchecked,'手动未勾选']]){
    await page.locator('#image-filter-stage').selectOption(status);
    const read=page.waitForResponse(r=>new URL(r.url()).pathname==='/api/admin/feed/posts' && new URL(r.url()).searchParams.get('stage')===status);
    await page.locator('#btn-search').click();await read;
    await page.waitForFunction(([id,label])=>Array.from(document.querySelectorAll('#posts-tbody tr')).some(
      tr=>tr.cells[0]?.textContent===String(id) && tr.querySelector('.image-state')?.textContent.includes(label)),[pid,reason]);
    const row=page.getByRole('row').filter({has:page.getByRole('cell',{name:String(pid),exact:true})});
    const summary=row.locator('.image-state');
    assert.doesNotMatch(await summary.innerText(),/已提供原描述|直接正文|路由 成功|提炼 成功/);
    assert.ok((await summary.innerText()).trim().split('\n').length<=2);
    await summary.getByRole('button',{name:/查看配图记录/}).click();
    await has(page,'#image-record-body',reason);
    await page.getByRole('button',{name:'关闭配图记录'}).press('Escape');
    assert.ok(await summary.getByRole('button').evaluate(el=>el===document.activeElement));
  }
  await page.goto(url('feed-posts.html?post='+data.uploaded));await has(page,'#image-record-body','上传已有媒体');
  await page.getByRole('button',{name:'关闭配图记录'}).click();
  await page.locator('#image-filter-branch').selectOption('env_group');await page.locator('#btn-search').click();
  await has(page,'#posts-tbody','1/3 张');
  assert.match(await page.getByRole('button',{name:/已存 1\/3 张/}).first().innerText(),/环境组图/);
  await page.goto(url('feed-posts.html?post='+data.zero));await has(page,'#image-record-body','自动任务抽到零张');
  await page.getByRole('button',{name:'关闭配图记录'}).click();
  let count=0;
  page.on('request',r=>{if(r.method()==='POST' && r.url()===base+'/api/admin/feed/posts')count++;});
  for(const [mode, id] of [['upload','text'],['ai','ai']]){
    for(const selection of ['auto','manual','off']){
      await page.locator('#btn-add-'+id).click();
      const field=page.locator(mode==='ai'?'#ai-description':'#up-content');
      await field.fill(mode==='ai'?'场景描述':'  浏览器逐字正文  ');
      if(selection!=='off'){
        await page.locator('#'+mode+'-need-image').check();
        const type=page.locator('#'+mode+'-image-type');
        assert.equal(await type.inputValue(),'');
        await type.selectOption('selfie');
        if(selection==='auto')await type.selectOption('');
        assert.equal(await page.locator('#'+mode+'-modal input[type=number]').count(),0);
      }
      if(selection==='manual') await page.locator(mode==='ai'?'#ai-sched':'#up-sched').fill('2099-12-02T12:00');
      const before=count;
      const response=page.waitForResponse(r=>r.request().method()==='POST' && r.url()===base+'/api/admin/feed/posts');
      await page.locator('#'+mode+'-modal-submit').evaluate(e=>{e.click();e.click();});
      const receipt=await response, payload=receipt.request().postDataJSON(), created=(await receipt.json()).data;
      assert.equal(payload.image_type,selection==='manual'?'selfie':undefined);
      assert.equal(payload.selection,selection==='off'?undefined:selection);
      assert.equal(payload.target_count,undefined);
      const feedback='#'+mode+'-feedback';
      await has(page,feedback,'刷新进度');
      if(selection==='off'){
        assert.equal(payload.image_enabled,undefined);assert.equal(created.batch_id,null);
        await has(page,feedback,'手动未勾选');
      }else{
        assert.equal(created.generation_status,'generating');assert.ok(created.id && created.batch_id);
        // 每次操作都从页面发起只读回查，后台执行结果可早于或晚于首次读取。
        const expected=selection==='auto'?'部分成功':'配图失败 · 生图';
        const refresh=page.locator(feedback).getByRole('button',{name:'刷新进度'});
        for(let attempt=0;attempt<15 && !(await page.locator(feedback).innerText()).includes(expected);attempt++){
          const query=page.waitForResponse(r=>r.url().includes('/'+created.id+'/image-trace'));
          await refresh.click();await query;
        }
        await has(page,feedback,expected);
        for(const item of selection==='auto'?['目标 4／成功 1','自动选型','环境组图提炼','已公开']:['目标 4／成功 0','人工指定','人物组图提炼','待公开'])
          await has(page,feedback,item);
      }
      assert.equal(count,before+1);await page.locator('#'+mode+'-modal-cancel').click();
    }
  }
  // 响应返回前断线。服务端实际完成建帖，仅丢失客户端响应。
  await page.route('**/api/admin/feed/posts',async r=>{if(r.request().method()==='POST'){await r.fetch();await r.abort();}else await r.continue();});
  await page.locator('#btn-add-text').click();await page.locator('#up-content').fill('丢失响应时创建的帖子');
  const before=count;await page.locator('#upload-modal-submit').click();await has(page,'#upload-feedback','结果待核实');
  assert.equal(count,before+1);await page.reload();await has(page,'#image-receipt','结果待核实');
  await page.locator('#image-receipt').getByText('已核实，关闭提示').click();
  await page.unroute('**/api/admin/feed/posts');
  await page.route('**/image-trace*',r=>r.abort());
  await page.locator('#btn-add-text').click();await page.locator('#up-content').fill('已知 ID 回查');
  await page.locator('#upload-modal-submit').click();await has(page,'#upload-feedback','进度读取失败');
  const known=count;await page.unroute('**/image-trace*');await page.locator('#upload-feedback button').click();await has(page,'#upload-feedback','已公开');
  assert.equal(count,known);
}
async function usage(page) {
  await page.goto(url('life-feed-system.html'));await has(page,'#image-usage','3.5 API 积分');
  await has(page, '#seedream-heading', '配图生成用量');
  await has(page, '#seedream-target', '单图（1 张） doubao-seedream-5-5-261028');
  await has(page, '#seedream-target', '组图（2～4 张，一次请求） doubao-seedream-4-0-20260415');
  await has(page, '#seedream-target', '可见水印 关闭');
  const t=await page.locator('#image-usage').innerText();for(const label of ['0 API 积分','未取得','读取失败'])assert.ok(t.includes(label));
  await page.route('**/image-usage?*',r=>r.abort());await page.locator('#usage-refresh').click();await has(page,'#usage-message','读取失败');
  await page.unroute('**/image-usage?*');await page.locator('#usage-refresh').click();await has(page,'#image-usage','3.5 API 积分');
  for(const input of await page.locator('input[id^="cfg-liblib_"]').all())await input.fill('1');
  await page.route('**/life-config/draft',r=>r.request().postDataJSON().config_key==='liblib_img2img_template_uuid'
    ?r.fulfill({json:{code:4001,message:'保留失败参数'}}):r.continue());
  await page.locator('#btn-save-liblib-cfg').click();await has(page,'#liblib-feedback','保留失败参数');
  assert.equal(await page.locator('#cfg-liblib_img2img_template_uuid').inputValue(),'1');await page.unroute('**/life-config/draft');
  await page.route('**/life-config/publish',r=>r.request().postDataJSON().config_key==='liblib_img2img_template_uuid'?
    r.fulfill({json:{code:4001,message:'部分参数发布失败'}}):r.continue());
  await confirmPublish(page,'#btn-publish-liblib-cfg');await has(page,'#liblib-feedback','部分参数发布失败');
  await has(page,'#liblib-feedback','未执行');await page.unroute('**/life-config/publish');
  await page.route('**/image-usage?*',r=>r.fulfill({json:{code:0,data:{has_more:false,list:[]}}}));
  await page.locator('#usage-refresh').click();await has(page,'#usage-message','暂无批次用量记录');await page.unroute('**/image-usage?*');
}
async function imageRequestActions(page) {
  const post = data.images_failed;
  await page.goto(url('feed-posts.html?post='+post));
  await page.locator('#image-retry').waitFor();
  await page.getByRole('button',{name:'重跑配图全流程'}).waitFor();
  await has(page,'#image-record-totals','重试 0 次，累计失败 1 次');
  const source = await page.locator('#image-formal').inputValue();
  let runs = 0;
  page.on('request', r => {
    if (r.method()==='POST' && /\/(image-request\/debug|image-retry)$/.test(r.url())) runs++;
  });
  await page.getByRole('link',{name:'生图请求调试'}).click();
  await page.locator('#debug-preview').click();
  await page.locator('#debug-prompt').waitFor();
  const original = await page.locator('#debug-prompt').inputValue();
  assert.ok(original.length > 0);
  await page.locator('#edit-prompt_feed_image_request').fill('草稿画面 {{summary_zh}}');
  await page.locator('#cfg-save').click();
  await has(page,'#version-prompt_feed_image_request','已保存草稿');
  await page.locator('#debug-template').selectOption('draft');
  await page.locator('#debug-preview').click();
  await page.waitForFunction(()=>document.querySelector('#debug-prompt')?.value.startsWith('草稿画面'));
  assert.equal(runs,0);
  await page.locator('#debug-prompt').fill('本次单独试生成');
  await page.locator('#debug-run').click();
  await has(page,'#debug-result','已手动修改');
  await has(page,'#debug-result','本次单独试生成');
  const debug = await page.locator('#debug-history').inputValue();
  await page.reload();
  await has(page,'#debug-result',debug);
  assert.equal(runs,1);
  await page.getByRole('link',{name:'查看来源正式批次'}).click();
  await page.locator('#image-retry').click();
  await page.waitForFunction(id => {
    const active=document.querySelector('#image-formal')?.value;
    return active && active!==id;
  },source);
  const latest = await page.locator('#image-formal').inputValue();
  // 独立后台请求完成后，通过正常打开记录与刷新入口核对最终图和历史。
  await page.waitForFunction(async ({post,latest}) => {
    const res=await adminRequest('GET','/api/admin/feed/posts/'+post+'/image-trace?batch_id='+latest,null,false);
    return res?.data?.record?.closed_at && res.data.current.successful===1;
  },{post,latest});
  await page.locator('#image-record-refresh').click();
  await page.getByRole('tab',{name:'分类路由'}).click();
  const routing = page.getByRole('tabpanel',{name:'分类路由'});
  await routing.getByText('人工指定，未执行自动路由',{exact:true}).waitFor();
  assert.match(await routing.innerText(),/沿用首次正式批次/);
  await page.getByRole('tab',{name:'提炼结果'}).click();
  const extraction = page.getByRole('tabpanel',{name:'提炼结果'});
  await extraction.getByRole('heading',{name:'画面计划 1'}).waitFor();
  assert.match(await extraction.innerText(),/中文画面要点/);
  assert.equal(await page.locator('#image-formal').inputValue(),latest);
  await page.getByRole('tab',{name:'生图请求'}).click();
  await has(page,'#image-record-body',original);
  assert.equal(await page.locator('#image-retry').count(),0);
  await page.locator('#image-formal').selectOption(source);
  await has(page,'#image-record-body','当前正式批次已变更');
  await has(page,'#image-record-totals','重试 1 次，累计失败 1 次');
  assert.equal(runs,2);

  // 分类失败的批次还没有生图请求，仍可从正文重新配图。
  await page.goto(url('feed-posts.html?post='+data.failed));
  await page.locator('#image-pipeline-retry').waitFor();
  assert.equal(await page.locator('#image-retry').count(),0);
  const failedRoute = await page.locator('#image-formal').inputValue();
  const requestIds = [];
  let releaseSubmit;
  const submitGate = new Promise(resolve => { releaseSubmit = resolve; });
  await page.route('**/image-pipeline-retry', async route => {
    requestIds.push(route.request().postDataJSON().request_id);
    if (requestIds.length === 1) {
      await route.fulfill({status:500,body:'模拟受理事务失败'});
      return;
    }
    await submitGate;
    await route.continue();
  });
  await page.getByRole('button',{name:'重跑配图全流程'}).click();
  await has(page,'#image-action-status','上次提交尚未查到新批次');
  await has(page,'#image-record-totals','重试 0 次，累计失败 0 次');
  await page.getByRole('button',{name:'重跑配图全流程'}).click();
  await has(page,'#image-action-status','正在创建全流程重试批次');
  assert.ok(await page.locator('#image-pipeline-retry').isDisabled());
  releaseSubmit();
  await page.waitForFunction(id => {
    const selected = document.querySelector('#image-formal')?.value;
    return selected && selected !== id;
  },failedRoute);
  await has(page,'#record-panel-overview','重跑配图全流程');
  await has(page,'#image-record-totals','重试 1 次，累计失败 0 次');
  await has(page,'.record-run-status','分类路由中');
  assert.ok(await page.locator('#image-pipeline-retry').isDisabled());
  assert.ok(await page.locator('#image-retry').isDisabled());
  await page.reload();
  await has(page,'.record-run-status','分类路由中');
  assert.ok(await page.locator('#image-pipeline-retry').isDisabled());
  assert.ok(await page.locator('#image-retry').isDisabled());
  await page.getByRole('tab',{name:'提炼结果'}).click();
  await page.locator('#image-pipeline-retry').evaluate(el => el.click());
  assert.equal(requestIds.length,2);
  assert.equal(new Set(requestIds).size,1);
  await page.request.post(base+'/fixture/release-route');
  await has(page,'.record-run-status','全流程重跑已结束 · 部分成功');
  await page.getByRole('heading',{name:'画面计划 1'}).waitFor();
  assert.equal(await page.getByRole('tab',{name:'提炼结果'}).getAttribute('aria-selected'),'true');
  assert.equal(await page.locator('#image-pipeline-retry').count(),0);
  await page.locator('#image-formal').selectOption(failedRoute);
  await has(page,'#image-record-body','当前正式批次已变更');
}
(async()=>{
 const browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking']});
 try{
   await rolesAndNavigation(browser);console.log('五角色导航和刷新通过');
   const {ctx,page}=await authorized(browser,'super_admin');
   await configAndTrials(page);console.log('五配置页草稿、文本试跑、发布与回跳通过');
   await moreRecords(page);console.log('双历史批次、到期、草稿丢弃、旧帖与未保存离开通过');
   await trialFailures(page);console.log('试跑运行中与失败重开、重新运行和模板不匹配通过');
   await posts(page);console.log('内容筛选、双入口、两种断线及只读回查通过');
   await imageRequestActions(page);console.log('模板草稿、独立生图调试和按原请求重试通过');
   await usage(page);console.log('用量四态、重读和部分失败通过');await ctx.close();
 }finally{await browser.close();}
})().catch(e=>{console.error(e.message);process.exitCode=1;});
