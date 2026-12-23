'use strict';
// 无网络。所有页面、脚本和 API 经管道读本仓库或隔离的 FastAPI 测试应用。
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const { createInterface } = require('node:readline');
const {readFileSync} = require('node:fs');

async function checkRelease(page, role) {
  assert.match(await page.innerText('#summary'), /production.*生效 V2/);
  assert.equal(await page.locator('.scope-matrix select').count(), 10);
  assert.equal(await page.locator('.scope-check summary').filter({hasText:'人工放行'}).count(), 6);
  if (role==='tech_ops') {
    await page.click('#test');
    await page.getByText('验证未通过，详见发布前核对。').waitFor();
    assert.equal(await page.locator('#manual-publish').count(), 0);
    return;
  }
  assert.equal(await page.inputValue('#reason'), '范围调整');
  for (const side of ['recording','reply']) {
    assert.equal(await page.inputValue('#wechat-'+side), 'all');
    assert.equal(await page.inputValue('#ios_chrome-'+side), 'off');
    await page.selectOption('#ios_chrome-'+side, 'all');
  }
  await page.click('#save');
  await page.getByText('草稿 R2').waitFor();
  await page.click('#test');
  await page.waitForSelector('#manual-publish:enabled');
  assert.equal(await page.locator('.cv-review li').filter({hasText:'待人工放行'}).count(), 4);
  assert(await page.isDisabled('#publish'));
  await page.fill('#manual-confirm','RELEASE V2');
  await page.click('#manual-publish');
  assert.match(await page.innerText('#message'), /请输入 RELEASE V3/);
  await page.fill('#manual-confirm','RELEASE V3');
  page.removeAllListeners('dialog');
  let dialogText;
  page.once('dialog', async d=>{ dialogText=d.message(); await d.dismiss(); });
  await page.click('#manual-publish');
  assert.match(dialogText,/微信内置浏览器/);
  assert.match(dialogText,/iOS Chrome/);
  assert.doesNotMatch(dialogText,/iPhone Safari|安卓 Chrome|桌面 Chrome/);
  assert.match(await page.innerText('#summary'),/V2/);
  page.on('dialog', d=>d.accept());
  await page.click('#manual-publish');
  await page.locator('#summary').getByText(/生效 V3/).waitFor();
  assert.equal(await page.locator('.scope-check summary').filter({hasText:'人工放行'}).count(), 10);
  await page.selectOption('#wechat-reply','off');
  await page.click('#save');
  await page.click('#test:enabled');
  await page.fill('#confirm:enabled','CONFIRM');
  await page.click('#publish');
  await page.locator('#summary').getByText(/生效 V4/).waitFor();
  assert.equal(await page.locator('.scope-check summary').filter({hasText:'人工放行'}).count(), 9);
  await page.selectOption('#wechat-reply','all');
  await page.click('#save');
  await page.click('#test:enabled');
  await page.fill('#manual-confirm','RELEASE V5');
  await page.click('#manual-publish');
  await page.locator('#summary').getByText(/生效 V5/).waitFor();
  assert.equal(await page.locator('.scope-check summary').filter({hasText:'人工放行'}).count(), 10);
  assert.equal(await page.innerText('#revision'), '暂无草稿');
}

async function main() {
  const browser = await chromium.launch({headless:true, executablePath: process.env.CHROME_BIN ||
    (process.platform==='darwin'?'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome':undefined)});
  const bridge = spawn(process.env.TEST_PYTHON||'.venv-step001/bin/python',['-m','tests.chat_voice_admin_support'],
    {stdio:['pipe','pipe','inherit']});
  const queue = [], errors=[];
  const lines=createInterface({input:bridge.stdout});
  lines.on('line', s=>{if(s.startsWith('BRIDGE')) queue.shift()(JSON.parse(s.slice(6)));});
  try {
    const release=process.env.CHAT_MANUAL_BRIDGE==='1';
    for(const role of release?['tech_ops','super_admin']:['super_admin','tech_ops','ai_trainer','ops_admin','observer']) {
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
          bridge.stdin.write(JSON.stringify({path,method:req.method(),auth:req.headers().authorization,body:req.postData()})+'\n');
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
      if (release) {
        await checkRelease(page,role);
        await page.close();
        console.log(role,'manual release OK');
        continue;
      }
      assert.match(await page.innerText('.sidebar'),/聊天语音消息/);
      assert.equal(await page.locator('.chat-voice-menu [aria-current=page]').innerText(),'开放与发布');
      assert.equal(await page.locator('#cv-rules').evaluate(n=>n.open),false);
      await page.click('#cv-rules summary');
      assert.match(await page.innerText('#config'),/step5_5_enabled.*开启/);
      assert.match(await page.innerText('#cv-rules'),/Step5.*90 秒/);
      await page.click('#cv-rules summary');
      assert.doesNotMatch(await page.content(),/test-credential|S_synthetic/);
      const write=['tech_ops','super_admin'].includes(role);
      assert.equal(await page.locator('#save').count(),Number(write));
      assert.equal(await page.locator('#fact-check').count(),Number(write));
      assert.equal(await page.locator('#voice-consistency').count(),Number(write));
      assert.match(await page.innerText('#cv-fact'),/已关闭/);
      assert.match(await page.innerText('#cv-consistency'),/语音加工一致性校验[\s\S]*已关闭/);
      if(role==='super_admin') {
        await page.locator('#config .scope-check summary').first().click();
        assert.match(await page.innerText('#config'),/不可用，缺少采集及本人回放/);
        await page.locator('#config .scope-check summary').first().click();
        await page.selectOption('#desktop_chrome-recording','accounts');
        await page.fill('#desktop_chrome-recording-ids','2');
        for (const value of ['true','false']) {
          await page.getByRole('switch',{name:'语音加工一致性校验'}).click();
          await page.waitForSelector('#voice-consistency[aria-checked="'+value+'"]:enabled');
          assert.equal(await page.getAttribute('#fact-check','aria-checked'),'false');
          assert.equal(await page.inputValue('#desktop_chrome-recording-ids'),'2');
          assert.equal(await page.innerText('#revision'),'未保存');
        }
        for (const value of ['true','false']) {
          await page.getByRole('switch',{name:'事实校验'}).click();
          await page.waitForSelector('#fact-check[aria-checked="'+value+'"]:enabled');
          assert.equal(await page.inputValue('#desktop_chrome-recording-ids'),'2');
          assert.equal(await page.innerText('#revision'),'未保存');
        }
        await page.click('[data-pane=service]');
        assert(await page.locator('#config').isVisible());
        assert.equal(await page.inputValue('#desktop_chrome-recording-ids'),'2');
        assert.match(await page.innerText('#message'),/未保存/);
        await page.click('#save');
        await page.getByText(/账号 2 不存在/).first().waitFor();
        await page.fill('#desktop_chrome-recording-ids','1');
        await page.selectOption('#desktop_chrome-reply','all');
        await page.click('#save');
        await page.waitForSelector('#test:enabled');
        await page.click('#test');
        await page.waitForSelector('#publish:enabled');
        await page.fill('#confirm','CONFIRM'); await page.click('#publish');
        await page.waitForSelector('#rollback');
        await page.selectOption('#direction','reply'); await page.click('#rollback');
        await page.waitForSelector('#test:enabled');
        assert.equal(await page.inputValue('#desktop_chrome-recording'),'accounts');
        assert.equal(await page.inputValue('#desktop_chrome-reply'),'off');
        await page.click('#test');
        await page.waitForSelector('#publish:enabled');
        await page.fill('#confirm','CONFIRM'); await page.click('#publish');
        await page.waitForFunction(()=>document.querySelector('#summary').textContent.includes('V2'));
      } else if (write) {
        await page.selectOption('#wechat-reply','all');
        await page.click('#save'); await page.waitForSelector('#test:enabled');
        await page.click('#test'); await page.waitForSelector('#config section[data-write-action] .warn');
        assert.match(await page.innerText('#config'),/播放与恢复/);
        assert(await page.isDisabled('#publish'));
      } else {
        assert.equal(await page.locator('#config input,#config select').count(),0);
        assert.doesNotMatch(await page.innerText('#config'),/chat_asr|草稿 R1/);
        await page.locator('#config .scope-check summary').filter({hasText:'缺'}).nth(1).click();
        assert.match(await page.innerText('#config'),/不可用，缺少播放与恢复/);
      }
      if(process.env.ADMIN_SCREENSHOT && role==='super_admin') {
        await page.evaluate(()=>window.scrollTo(0,0));
        await page.screenshot({path:process.env.ADMIN_SCREENSHOT});
      }
      await page.click('[data-pane=service]');
      await page.waitForSelector('#service-status h2');
      assert.equal(await page.locator('#compare').count(),Number(write));
      if(write) {
        assert.match(await page.innerText('#cost'),/可能计费/);
        await page.click('#recognize');
        await page.waitForSelector('#trial-result b');
        assert.match(await page.innerText('#trial-result'),/合成测试短句.*|happy/);
        await page.click('#compare');
        await page.waitForSelector('[data-letter=C]');
        assert.equal(await page.locator('[data-letter]').count(),3);
        assert.equal(await page.locator('#trial-result table').count(),0);
        await page.click('#recover');
        await page.waitForFunction(()=>!document.getElementById('recover').disabled);
        for(const letter of 'ABC'){
          await page.click('[data-letter='+letter+']');
          await page.click('.play');
          await page.locator('[data-letter='+letter+'] span').getByText('待评分').waitFor();
          for(const v of ['yes','natural','good','neutral'])
            await page.click('button[data-value='+v+']');
        }
        await page.click('[data-send]');
        await page.waitForSelector('#trial-result table');
        assert.match(await page.innerText('#trial-result'),/seed-tts-2.0-expressive/);
        assert.match(await page.innerText('#trial-result'),/不启用/);
        await page.click('#recover');
        await page.waitForSelector('#listening audio');
        assert.equal(await page.locator('#listening audio').count(),3);
      } else {
        assert.equal(await page.locator('#service button').count(),0);
        assert.doesNotMatch(await page.innerText('#service'),/chat_asr|doubao_s2s|test-secret/);
      }
      await page.click('[data-pane=config]');
      await page.waitForSelector('#config h2');
      const switchRead=['super_admin','ai_trainer','observer'].includes(role);
      assert.equal(await page.locator('#config a[href="step5-5-switch.html"]').count(),Number(switchRead));
      if (['super_admin','ops_admin','observer'].includes(role)) {
        const html=readFileSync('admin/pages/user-detail.html','utf8');
        const renderer=html.slice(html.indexOf('function buildConversationsHtml'),html.indexOf('function updateConvEarlierButton'));
        await page.addScriptTag({content:'const esc=escapeAdminHtml;'+renderer});
        const body=await page.evaluate(()=>buildConversationsHtml([
          {id:1,role:'user',message_type:'voice',voice_status:'available',content:'<b>转写</b>',duration_ms:1210},
          {id:2,role:'assistant',message_type:'voice',voice_status:'available',content:'合成',duration_ms:2000},
          {id:3,role:'assistant',message_type:'voice',voice_status:'revoked',content:'撤销正文'}]));
        assert.match(body,/1.21 秒.*查看转写.*&lt;b&gt;.*查看合成稿.*已撤销/);
        assert.doesNotMatch(body,/撤销正文|<audio|<b>/);
      }
      if(switchRead) {
        await page.goto('http://test/admin/pages/step5-5-switch.html');
        await page.waitForSelector('#hist-list strong');
        assert.equal(await page.locator('[data-restore]').count(),Number(role!=='observer'));
      }
      await page.close();
      console.log(role,'OK');
    }
    assert.deepEqual(errors,[]);
  } finally {
    bridge.stdin.end();
    await browser.close();
  }
}
main().catch(e=>{console.error(e);process.exitCode=1;});
