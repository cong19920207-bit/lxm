// Real Chrome UI, local assets, synthetic media. All HTTP is intercepted.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const {chromium} = require(process.env.VOICE_PLAYWRIGHT_PATH || 'playwright');
const first = Date.UTC(2026,10,1,12,0,0,800);
const day = 24*60*60*1000;
const source = fs.readFileSync('frontend/static/js/voice-entry.js','utf8');
const css = fs.readFileSync('frontend/static/css/voice-entry.css','utf8');

async function scenario(browser, offset, mode, bridge=null) {
  const page = await browser.newPage();
  const errors = [], creates = [];
  try {
    page.setDefaultTimeout(5000);
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/*', async route => {
      const req = route.request(), url = new URL(req.url());
      if (url.origin !== 'http://127.0.0.1:7777') return route.abort();
      if (url.pathname === '/') return route.fulfill({contentType:'text/html',body:
        '<meta charset="utf-8"><button id="start" onclick="VoiceEntry.begin()">发起通话</button>'});
      if (bridge && req.method()==='GET' && url.pathname.startsWith('/api/voice/calls/'))
        return route.fulfill(await bridge({path:url.pathname}));
      if (url.pathname !== '/api/voice/calls' || req.method() !== 'POST') return route.abort();
      creates.push({key:req.headers()['idempotency-key'], body:req.postData()});
      if (bridge) {
        const response = await bridge({path:url.pathname,...creates.at(-1)});
        return creates.length===1 ? route.abort('connectionreset') : route.fulfill(response);
      }
      if (creates.length === 1) {
        if (mode==='gateway') return route.fulfill({status:502,json:{code:502}});
        return route.abort('connectionreset');
      }
      if (mode==='conflict' && creates.length === 2)
        return route.fulfill({status:409, json:{code:409,data:{block_reason:'IDEMPOTENCY_KEY_REUSED'}}});
      return route.fulfill({status:409, json:{code:409,data:{block_reason:'idempotency_window_expired'}}});
    });
    await page.goto('http://127.0.0.1:7777/');
    await page.addStyleTag({content:css});
    await page.evaluate(start => {
      window.now = start;
      Date.now = () => window.now;
      window.captures = [];
      window.VoiceAudioTransport = class { constructor({context}) { this.context=context; } close() { return this.context.close(); } };
      navigator.permissions.query = async () => ({state:'granted'});
      navigator.mediaDevices.getUserMedia = async () => {
        if (window.crossDuringPrompt) window.now++;
        const graph = new AudioContext(), stream = graph.createMediaStreamDestination().stream;
        captures.push(stream);return stream;
      };
    }, first);
    await page.addScriptTag({content:source});
    await page.locator('#start').click();
    const primary = page.locator('.voice-entry-primary');
    await page.waitForFunction(()=>document.querySelector('.voice-entry-primary')?.textContent==='重新检查');
    assert.equal(creates.length,1);
    assert.equal(JSON.parse(creates[0].body).dial_started_at_ms, first);
    await page.evaluate(({now,mode})=>{
      window.now = now;
      if(mode==='prompt') window.crossDuringPrompt=true;
      if(mode==='identity') localStorage.setItem('token','other-fixture');
    }, {now:first+day+offset,mode});
    await primary.click();
    const found = mode==='resolved';
    await page.waitForFunction(title=>document.querySelector('.voice-entry h1')?.textContent===title,
      found?'通话已结束':'上次通话结果未核实');
    if (bridge) {
      assert.equal(creates.length,2);
      assert.deepEqual(creates[1],creates[0]);
      if (found) assert.equal(await page.locator('.voice-call-clock').innerText(),'01:05');
      else assert.equal(await primary.innerText(),'返回');
      assert.ok(await page.evaluate(()=>captures.every(s=>s.getTracks().every(t=>t.readyState==='ended'))));
      assert.deepEqual(errors,[]);
      return;
    }
    assert.equal(await primary.innerText(),'返回');
    const retried = ['in-flight','gateway','conflict'].includes(mode);
    if (retried) {
      assert.equal(creates.length,2);
      assert.deepEqual(creates[1],creates[0]);
    } else assert.equal(creates.length,1);
    assert.equal(await page.evaluate(()=>captures.length),mode==='prompt'||retried?2:1);
    assert.ok(await page.evaluate(()=>captures.every(s=>s.getTracks().every(t=>t.readyState==='ended'))));
    await primary.click();
    const count = creates.length;
    await page.evaluate(()=>{window.crossDuringPrompt=false;window.now+=5000;});
    await page.locator('#start').click();
    await page.waitForFunction(()=>document.querySelector('.voice-entry h1')?.textContent==='上次通话结果未核实');
    assert.equal(creates.length,count+1);
    assert.notEqual(creates.at(-1).key, creates[0].key);
    assert.ok(JSON.parse(creates.at(-1).body).dial_started_at_ms>first);
    assert.deepEqual(errors,[]);
    console.log('PASS H5 '+mode+' and fresh user action');
  } finally {await page.close();}
}

// Use the same owner coordinator as the SPA. It can receive a definitive
// replay answer between the failed POST and the user's next button click.
async function handoff(browser, found) {
  const page = await browser.newPage();
  const posts = [], ends = [], reads = [], errors = [];
  try {
    page.setDefaultTimeout(5000);
    page.on('pageerror', err=>errors.push(err.message));
    await page.route('**/*', async route=>{
      const req=route.request(), url=new URL(req.url());
      if(url.origin!=='http://127.0.0.1:7777')return route.abort();
      if(url.pathname==='/')return route.fulfill({contentType:'text/html',body:
        '<meta charset="utf-8"><button id="start" onclick="VoiceEntry.begin()">发起通话</button>'});
      if(['/call-owners.js','/call-owner-protocol.js','/call-verification.js'].includes(url.pathname))
        return route.fulfill({contentType:'text/javascript',body:fs.readFileSync('frontend/static/js/app'+url.pathname)});
      if(url.pathname==='/api/voice/calls' && req.method()==='POST'){
        posts.push([req.headers()['idempotency-key'],req.postData()]);
        if(posts.length===1)return route.abort('connectionreset');
        if(!found)return route.fulfill({status:409,json:{code:409,data:{block_reason:'idempotency_window_expired'}}});
        return route.fulfill({json:{code:0,data:{call_id:'original',status:'ended',call_ticket:null}}});
      }
      if(url.pathname==='/api/voice/calls/original/end'){
        ends.push(url.search);
        return route.fulfill({json:{code:0,data:{cleanup_pending:false}}});
      }
      if(url.pathname==='/api/voice/calls/original' && req.method()==='GET'){
        reads.push(url.pathname);
        return route.fulfill({json:{code:0,data:{call_id:'original',status:'ended',has_connected:true,duration_seconds:10}}});
      }
      errors.push(url.pathname);return route.abort();
    });
    await page.goto('http://127.0.0.1:7777/');
    await page.evaluate(()=>{
      window.AppShell={};
      window.tracks=[];
      window.VoiceAudioTransport=class {constructor({context}){this.context=context;}close(){return this.context.close();}};
      navigator.permissions.query=async()=>({state:'granted'});
      navigator.mediaDevices.getUserMedia=async()=>{
        const stream=new AudioContext().createMediaStreamDestination().stream;
        tracks.push(...stream.getTracks());return stream;
      };
    });
    await page.addScriptTag({content:source});
    await page.evaluate(async()=>{
      const {CallOwners}=await import('/call-owners.js');
      window.owners=new CallOwners({acquireBlocker:()=>({release(){}})});
      const identity={principalId:1,authEpoch:1,current:()=>true,headers:v=>v};
      VoiceEntry.mount({valid:()=>true,cleanup(){},services:{voice:owners,auth:{requestContext:()=>identity}}});
    });
    await page.locator('#start').click();
    await page.waitForFunction(()=>document.querySelector('.voice-entry-primary')?.textContent==='重新检查');
    await page.evaluate(async()=>{await owners.verifyAll();await owners.verifyAll();});
    assert.equal(posts.length,2);
    assert.deepEqual(posts[0],posts[1]);
    await page.locator('.voice-entry-primary').click();
    await page.waitForFunction(title=>document.querySelector('.voice-entry h1')?.textContent===title,
      found?'通话已结束':'上次通话结果未核实');
    assert.equal(posts.length,2);
    assert.deepEqual(reads,found?['/api/voice/calls/original']:[]);
    assert.deepEqual(ends,found?['?only_if_unconnected=true']:[]);
    assert.deepEqual(await page.evaluate(()=>tracks.map(t=>t.readyState)),['ended']);
    assert.deepEqual(await page.evaluate(()=>owners.state().map(o=>o.remoteCleanup)),found?[]:['unknown']);
    assert.deepEqual(errors,[]);
    console.log('PASS H5 AppShell '+(found?'resolved ID uses GET only':'expiry stops cleanup POST and remains unknown'));
  } finally {await page.close();}
}
(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true});
  try {
    if (process.argv[2]==='--asgi') {
      // The optional Python harness supplies an in-process FastAPI transport.
      const input = require('node:readline').createInterface({input:process.stdin});
      const lines = input[Symbol.asyncIterator]();
      try {
        await scenario(browser,Number(process.argv[3]),process.argv[4],async request=>{
          process.stdout.write(JSON.stringify(request)+'\n');
          return JSON.parse((await lines.next()).value);
        });
      } finally {input.close();process.stdin.unref();}
      return;
    }
    for(const [offset,mode] of [[-1,'in-flight'],[0,'exact'],[1,'past'],[-1,'prompt'],[-500,'identity'],
                               [-1,'conflict'],[-1,'gateway'],[-day-1,'clock-backwards']])
      await scenario(browser,offset,mode);
    await handoff(browser,false);
    await handoff(browser,true);
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
