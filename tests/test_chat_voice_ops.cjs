'use strict';
// 无网络。所有页面、脚本和 API 经管道读本仓库或隔离的 FastAPI 测试应用。
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const { createInterface } = require('node:readline');
const {readFileSync} = require('node:fs');

async function main() {
  const browser = await chromium.launch({headless:true, executablePath: process.env.CHROME_BIN ||
    (process.platform==='darwin'?'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome':undefined)});
  const bridge = spawn(process.env.TEST_PYTHON||'.venv-step001/bin/python',['-m','tests.chat_voice_admin_support'],
    {env:{...process.env,CHAT_OPS_BRIDGE:'1'},stdio:['pipe','pipe','inherit']});
  const queue = [], errors=[];
  const lines=createInterface({input:bridge.stdout});
  lines.on('line', s=>{if(s.startsWith('BRIDGE')) queue.shift()(JSON.parse(s.slice(6)));});
  try {
    for(const role of ['super_admin','tech_ops','ai_trainer','ops_admin','observer']) {
      const page=await browser.newPage({viewport:{width:1440,height:1050}});
      const requested=[];
      page.setDefaultTimeout(6000);
      page.on('pageerror',e=>{console.error(e.stack);errors.push(e.message);});
      page.on('dialog',d=>d.accept());
      await page.route('**/*', async route=>{
        const req=route.request(), url=new URL(req.url()), path=url.pathname;
        if(url.origin!=='http://test' || path==='/favicon.ico') return route.abort();
        if(path.startsWith('/api/admin/chat-voice/'))requested.push(path.split('/').pop())
        if (path.startsWith('/api/admin/prompt/step5-5-switch')) {
          const data = path.endsWith('/history') ? {list:[{version:1,is_active:false},{version:2,is_active:true}]} :
            {version:2,enabled:true,has_draft:false};
          return route.fulfill({json:{code:0,data}});
        }
        const response=await new Promise(resolve=>{
          queue.push(resolve);
          bridge.stdin.write(JSON.stringify({path:path+url.search,method:req.method(),auth:req.headers().authorization,
            ticket:req.headers()['x-chat-admin-ticket'],body:req.postData()})+'\n');
        });
        const contentType=path.endsWith('.css')?'text/css':path.endsWith('.js')?'application/javascript':
          path.endsWith('.html')?'text/html; charset=utf-8':'application/json';
        await route.fulfill({...response,contentType});
      });
      await page.addInitScript(r=>{
        sessionStorage.setItem('admin_token',r); sessionStorage.setItem('admin_role',r);
      },role);
      await page.goto('http://test/admin/pages/chat-voice.html');
      await page.waitForSelector('#config h2');
      const tab=k=>page.locator('[data-pane="'+k+'"]')
      const manager=['super_admin','tech_ops'].includes(role)
      assert.equal(await page.locator('.chat-voice-menu a').count(),role==='ai_trainer'?4:role==='super_admin'?7:manager?6:5)
      assert.equal(await tab('access').isVisible(),role==='super_admin')
      assert.equal(await tab('records').isVisible(),role!=='ai_trainer')
      if(role!=='ai_trainer'){
        await tab('records').click()
        await page.locator('[data-detail]').waitFor()
        assert.equal(await page.locator('#records select[name=terminal] option[value=ios_chrome]').textContent(),'iOS Chrome')
        await page.locator('[data-detail]').first().click()
        const dlg=page.locator('#ops-detail')
        if(role==='tech_ops'){
          await dlg.getByText('故障明细').waitFor()
          assert.equal(await dlg.locator('[data-source]').count(),0)
        }else{
          await dlg.getByText(/计划 2 语音 1 文字，交付 1 语音 2 文字，第 3 条回退/).waitFor()
          assert(!((await dlg.innerHTML()).includes('专用原文')))
          await dlg.locator('[data-source]').first().click()
          await dlg.getByText('专用原文1').waitFor()
        }
        assert(!(await dlg.innerHTML()).includes('never-disclose'))
        if(role==='super_admin'){
          await dlg.locator('[data-play]').first().click()
          await dlg.getByText('你没有当前环境的播放预授权。').waitFor()
          await page.evaluate(async()=>{
            const r=await fetch('/api/admin/chat-voice/access',{method:'POST',headers:{Authorization:'Bearer peer'},
              body:JSON.stringify({action:'grant',admin_id:1,environment:'test',reason:'授权范围调整'})})
            if(!r.ok)throw Error('peer grant')
            window.Audio=class{constructor(src){this.src=src} async play(){} pause(){} load(){} removeAttribute(){}}
          })
          for(const mid of [1,2]){
            await dlg.locator('[data-message="'+mid+'"]').click()
            await dlg.locator('select[name=reason]').selectOption('用户反馈核查')
            await dlg.getByText('申请并播放').click()
            await dlg.getByText('正在播放').waitFor()
            await dlg.locator('[data-stop]').click()
          }
        }else assert.equal(await dlg.locator('[data-play]').count(),0)
        await dlg.locator('[data-close]').click()
        await page.locator('#records select[name=state]').selectOption('failed')
        await page.locator('#records form').getByText('查询').click()
        await page.getByText('当前条件下没有记录。').waitFor()
        await page.locator('[data-clear]').click()
        await page.locator('[data-detail]').waitFor()
        if(role==='super_admin'){
          await page.click('#records details summary')
          assert.equal(await page.locator('#records fieldset').count(),4)
          assert.equal(await page.locator('#records form [name]').count(),31)
          await page.fill('#records input[name=user]','1')
          await page.click('#records form .btn-primary')
          await page.locator('#records form').getByText(/账号 ID 1/).waitFor()
          await page.click('#records [data-clear]')
          await page.locator('#records [data-detail]').waitFor()
          await tab('access').click()
          await page.locator('[data-change="3"]').click()
          await page.locator('#grant-change select').selectOption('安全复核')
          await page.getByText('确认变更').click()
          await page.locator('[data-change="3"][data-mode="revoke"]').waitFor()
          await page.click('#access [data-view=audit]')
          await page.locator('#access form.ops-filters').waitFor()
          assert.equal(await page.getByText('实际读取',{exact:true}).count()>=2,true)
          assert.equal(await page.locator('[data-change="1"][data-mode="grant"]').count(),0)
        }
      }
      requested.length=0
      await tab('usage').click()
      await page.locator('#usage').getByText('当前私有存量').waitFor()
      assert.deepEqual(requested,['usage'])
      assert.deepEqual(await page.locator('#usage form [name]').evaluateAll(nodes=>nodes.map(n=>n.name)),['start','end'])
      assert.equal(await page.locator('#usage').getByText(/逐次核对/).count(),['tech_ops','ai_trainer'].includes(role)?0:1)
      const canSeeCalls=['super_admin','ops_admin','observer'].includes(role)
      assert.equal(await page.locator('#usage [data-view=calls]').isVisible(),canSeeCalls)
      if(canSeeCalls){
        await page.click('#usage [data-view=calls]')
        await page.locator('#usage').getByText(/逐次核对/).waitFor()
        assert(!await page.locator('#usage [data-result=summary]').isVisible())
      }
      requested.length=0
      await tab('stats').click()
      await page.locator('#stats [data-result=rates]').waitFor()
      assert.deepEqual(requested,['stats'])
      assert.equal(new URL(page.url()).searchParams.get('section'),'stats')
      for (const view of ['parts','times','rates']){
        await page.click('#stats [data-view='+view+']')
        assert.equal(await page.locator('#stats [data-result]:visible').getAttribute('data-result'),view)
      }
      if(['super_admin','ops_admin','observer'].includes(role)){
        const stats=page.locator('#stats')
        await stats.locator('select[name=terminal]').selectOption('iphone_safari')
        await stats.getByText('查询',{exact:true}).click()
        await stats.locator('[data-drill*="cohort=final"][data-drill*="unsatisfied"]').first().click()
        await page.locator('#records [data-detail]').waitFor()
        assert.equal(await page.locator('#records select[name=terminal]').inputValue(),'iphone_safari')
        await page.locator('[data-back]').click()
        await stats.locator('meter').first().waitFor()
        assert.equal(await stats.locator('select[name=terminal]').inputValue(),'iphone_safari')
      }
      if(role==='ai_trainer')assert.equal(await page.locator('#stats [data-drill]').count(),0)
      assert.equal(await tab('cleanup').isVisible(),manager)
      if(manager){
        await tab('cleanup').click()
        const root=page.locator('#cleanup')
        await root.locator('[data-review]').first().click()
        await page.locator('#cleanup-action button').click()
        await root.locator('[role=status]').waitFor()
        await root.locator('[data-view=jobs]').click()
        await root.locator('[data-clean]').first().waitFor()
        assert.deepEqual(await root.locator('form [name]').evaluateAll(nodes=>nodes.map(n=>n.name)),['status','trigger','job'])
        const before=await root.locator('[data-clean]').count()
        assert.equal(before,role==='super_admin'?2:1)
        await root.locator('[data-clean]').first().click()
        await page.locator('#cleanup-action select').selectOption('存储已恢复')
        await page.locator('#cleanup-action button').click()
        await root.getByText('本次处理结果为 已删除。').waitFor()
        assert.equal(await root.locator('[data-clean]').count(),before-1)
        assert(!((await root.innerHTML()).includes('.mp3')))
        await root.locator('[data-view=abandon]').click()
        await root.locator('input[name=reference]').waitFor()
        assert.equal(await root.locator('form [name]').count(),1)
      }
      requested.length=0
      await page.goto('http://test/admin/pages/chat-voice.html?section=access')
      const initial=role==='super_admin'?'access':'config'
      await page.waitForSelector('#'+initial+' h2')
      assert.deepEqual(requested,[initial])
      assert.equal(new URL(page.url()).searchParams.get('section'),initial)
      assert.equal(await tab(initial).getAttribute('aria-current'),'page')
      if(role==='super_admin'){
        await page.setViewportSize({width:390,height:844})
        const checkWidth=async()=>assert(await page.evaluate(()=>document.documentElement.scrollWidth===innerWidth))
        await page.click('#cv-menu')
        assert(await tab('records').isVisible())
        await page.keyboard.press('Escape')
        assert(!await tab('records').isVisible())
        await page.click('#cv-menu')
        await tab('records').click()
        await page.locator('[data-detail]').waitFor()
        await checkWidth()
        assert(await page.locator('#records .scroll').evaluate(el=>el.scrollWidth===el.clientWidth))
        await page.goBack()
        await page.waitForSelector('#access h2')
        await checkWidth()
        await page.goForward()
        await page.locator('#records [data-detail]').waitFor()
        await page.click('#cv-menu')
        await tab('config').click()
        await page.click('#jump-release')
        assert(await page.locator('#save').evaluate(el=>el.getBoundingClientRect().bottom<=innerHeight))
        await checkWidth()
      }
      await page.close()
      console.log('PASS',role)
    }
    assert.deepEqual(errors,[])
  }finally{bridge.stdin.end();await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1})
