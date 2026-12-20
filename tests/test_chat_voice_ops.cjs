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
      page.setDefaultTimeout(6000);
      page.on('pageerror',e=>{console.error(e.stack);errors.push(e.message);});
      page.on('dialog',d=>d.accept());
      await page.route('**/*', async route=>{
        const req=route.request(), url=new URL(req.url()), path=url.pathname;
        if(url.origin!=='http://test' || path==='/favicon.ico') return route.abort();
        if (path.startsWith('/api/admin/prompt/step5-5-switch')) {
          const data = path.endsWith('/history') ? {list:[{version:1,is_active:false},{version:2,is_active:true}]} :
            {version:2,enabled:true,has_draft:false};
          return route.fulfill({json:{code:0,data}});
        }
        const response=await new Promise(resolve=>{
          queue.push(resolve);
          bridge.stdin.write(JSON.stringify({path:path+url.search,method:req.method(),auth:req.headers().authorization,body:req.postData()})+'\n');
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
      assert.equal(await tab('records').isVisible(),role!=='ai_trainer')
      if(role!=='ai_trainer'){
        await tab('records').click()
        await page.locator('[data-detail]').waitFor()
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
        await dlg.locator('[data-close]').click()
        await page.locator('#records select[name=state]').selectOption('failed')
        await page.locator('#records form').getByText('查询').click()
        await page.getByText('当前条件下没有记录。').waitFor()
        await page.locator('[data-clear]').click()
        await page.locator('[data-detail]').waitFor()
      }
      await page.close()
      console.log('PASS',role)
    }
    assert.deepEqual(errors,[])
  }finally{bridge.stdin.end();await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1})
