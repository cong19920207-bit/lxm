'use strict';
// 无网络。所有页面、脚本和 API 经管道读本仓库或隔离的 FastAPI 测试应用。
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const { createInterface } = require('node:readline');


async function main() {
  const browser = await chromium.launch({headless:true, executablePath: process.env.CHROME_BIN ||
    (process.platform==='darwin'?'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome':undefined)});
  const bridge = spawn(process.env.TEST_PYTHON||'.venv-step001/bin/python',['-m','tests.chat_voice_admin_support'],
    {stdio:['pipe','pipe','inherit'],env:{...process.env,CHAT_PROMPT_BRIDGE:'1'}});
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
        if (path.startsWith('/api/') && !path.startsWith('/api/admin/prompt/')) {
          return route.fulfill({json:{code:0,data:{}}});
        }
        if (path==='/api/admin/prompt/test') assert.equal(req.postDataJSON().mode,'simulate');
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

      const edit=['super_admin','ai_trainer'].includes(role);
      const read=edit || role==='observer';
      const visit=async uri=>{
        await page.goto('http://test/admin/pages/'+uri);
        if(!read)await page.waitForURL(/error\.html/);
      };
      const waitText=async (selector,text)=>page.waitForFunction(([s,t])=>document.querySelector(s)?.innerText.includes(t),[selector,text]);
      const confirm=async ()=>{
        await page.fill('#__ci_input','CONFIRM');
        await page.click('#__ci_ok');
      };
      await visit('prompt.html');
      if(!read) {
        assert.equal(await page.locator('[data-chat-lab]').count(),0);
        await visit('memory-rules.html?nav=cp-step6');
        await page.close();
        continue;
      }
      const block=name=>'[data-chat-lab="'+name+'"]';
      const main=block('step5');
      await page.waitForSelector(main+' h3');
      await waitText('#hist5-list','缺少当前语音规则');
      assert.equal(await page.locator('#hist5-list [data-rollback]').count(),0);
      if(edit) {
        if(role==='super_admin'){
          await page.click('#hist5-list [data-restore]');
          await confirm();
          await waitText('#step5-protocol','补齐');
          assert.equal(await page.isDisabled('#btn-pub-step5'),true);
          await page.fill(main+' [data-field=guide]','慢慢说。');
          await page.click(main+' [data-lab-action=save]');
          await waitText('#step5-protocol','保存时绑定');
          await page.waitForSelector(main+'[data-dirty=false]');
          assert.equal(await page.inputValue(main+' [data-field=guide]'),'慢慢说。');
        }
        await page.click(main+' [data-lab-action=simulate]');
        await waitText(main+' .lab-preview','模拟规则');
        assert.match(await page.innerText(main),/免费.*可能计费/s);
        await page.click(main+' [data-lab-action=model]');
        await page.waitForSelector('#__ci_cancel');
        await page.click('#__ci_cancel');
      } else {
        assert.equal(await page.locator('[data-lab-action=save]').count(),0);
        await waitText(main+' .lab-preview','模拟规则');
      }
      await page.click('#tab-step55');
      const voice=block('voice');
      await page.waitForSelector(voice+' h3');
      const savePub=async (module,guide,version)=>{
        const sel=block(module);
        await page.fill(sel+' [data-field=guide]',guide);
        await page.click(sel+' [data-lab-action=save]');
        await waitText(sel+' .lab-tag','待验证');
        assert.ok(await page.isDisabled(sel+' [data-lab-action=publish]'));
        await page.click(sel+' [data-lab-action=simulate]');
        await waitText(sel+' [role=status]','组校验通过');
        assert.equal(await page.locator(sel+' .lab-preview').count(),2);
        const compare=await page.locator(sel+' .lab-preview').allTextContents();
        assert.ok(!compare[0].includes(guide) && compare[1].includes(guide));
        await page.click(sel+' [data-lab-action=publish]');
        await confirm();
        await waitText(sel+' .lab-tag','生效 V'+version);
      };
      if(role==='super_admin'){
        await savePub('voice','说慢一点。',1);
        await savePub('voice','适当留出一点停顿。',2);
        await page.locator(voice+' summary').filter({hasText:'版本历史与恢复'}).click();
        await page.click(voice+' [data-lab-action=rollback]');
        await confirm();
        await waitText(voice+' .lab-tag','生效 V3');
        const text=block('text');
        await page.click('#f55-tabs [data-k=style_rules]');
        await page.fill('#ta-f55-style_rules','表达清楚，留出停顿。');
        await page.click('#f55-tabs [data-k=system]');
        await page.click('#btn-save-f55');
        await waitText(text+' .lab-tag','待验证');
        await page.click(text+' [data-lab-action=simulate]');
        await waitText(text+' [role=status]','请先保存');
        await page.click('#f55-tabs [data-k=style_rules]');
        assert.equal(await page.inputValue('#ta-f55-style_rules'),'表达清楚，留出停顿。');
        const revision = await page.getAttribute(text,'data-revision');
        await page.click('#btn-save-f55');
        await page.waitForFunction(([q,r])=>document.querySelector(q)?.dataset.revision!==r,[text,revision]);
        await page.click(text+' [data-lab-action=simulate]');
        await waitText(text+' [role=status]','组校验通过');
        await page.click(text+' [data-lab-action=publish]');
        await confirm();
        await waitText(text+' .lab-tag','生效 V1');
      } else if(!edit) {
        await waitText(voice+' .lab-preview','预计气泡');
        assert.equal(await page.locator('[data-write-action]:visible:not(:disabled):not([readonly])').count(),0);
      }
      await visit('memory-rules.html?nav=cp-step6');
      const memory=block('memory');
      await page.waitForSelector(memory+' h3');
      if(role==='ai_trainer') await savePub('memory','记录事实时保留约定条件。',1);
      if(!edit)await waitText(memory+' .lab-preview','可采用的事实');
      await visit('chat-prompt-step3.html');
      await waitText(main+' .lab-preview','模拟规则');
      assert.equal(await page.locator(main+' [data-lab-action=save]').count(),0);
      await visit('step5-5-switch.html');
      assert.match(await page.innerText('body'),/仅影响普通聊天的文字润色抽样/);
      await page.close();
    }
    assert.deepEqual(errors,[]);
    console.log('PASS 5 roles: preview, legacy restore, test, revision checks, publish, rollback, switch');
  } finally {
    bridge.stdin.end();
    await browser.close();
  }
}
main().catch(error=>{console.error(error);process.exitCode=1;});
