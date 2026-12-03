/* Real built/standalone pet pages, canvas gestures and room controls; business API fixtures only. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {setup} = require('./appshell_browser_helpers.cjs');
const output = process.env.PET_RESPONSIVE_OUTPUT || '/private/tmp/lxm-pet-responsive';
const pet = {pet_id:'responsive',name:'糯米',stage:'puppy',age_days:30,life_days:1,
  adoption_date:'2026-11-01',record_version:1,values:{satiety:100,energy:80,mood:0},
  interactions_enabled:true,preferences:{}};

(async () => {
  fs.mkdirSync(output, {recursive:true});
  const s = await setup({minimalRoutes:false,
    fault(req,res,url) {
      const standalone = url.pathname === '/pages/pet.html' && url.searchParams.has('standalone');
      if (!standalone && (!url.pathname.startsWith('/static/') || url.pathname.startsWith('/static/app-builds/'))) return false;
      const file = path.resolve('frontend', '.' + url.pathname);
      if (!file.startsWith(path.resolve('frontend') + path.sep)) return false;
      try {
        res.setHeader('Content-Type', ({'.html':'text/html; charset=utf-8','.js':'text/javascript',
          '.css':'text/css','.json':'application/json','.png':'image/png','.webp':'image/webp','.svg':'image/svg+xml','.ttf':'font/ttf'})[path.extname(file)] || 'application/octet-stream');
        res.end(fs.readFileSync(file)); return true;
      } catch { return false; }
    },
    api(req,res,url) {
      let data = null;
      if (url.pathname === '/api/pet/me') data = pet;
      if (url.pathname === '/api/pet/intro') data = {adoption_enabled:true};
      if (url.pathname === '/api/pet/view-sessions') data = {id:'responsive-view'};
      if (url.pathname === '/api/pet/joint/invitations') data = {id:'round',kind:'joint_ball',state:'invited',pet};
      if (url.pathname === '/api/pet/joint/round/accept') data = {id:'round',kind:'joint_ball',state:'pending',pet};
      if (url.pathname === '/api/pet/joint/round/pass') data = {id:'round',kind:'joint_ball',state:'pending',pet};
      if (url.pathname === '/api/pet/joint/round/resolve') data = {id:'round',kind:'joint_ball',state:'done',pet};
      if (url.pathname === '/api/bgm/catalog') data = {catalog_version:1,default_track_id:'test',tracks:[
        {id:'test',name:'测试音乐',media_version:'v1',audio_url:'https://media.invalid/pet.m4a',
          duration_seconds:120,cover_url:null,cover_version:null}]};
      res.writeHead(200, {'Content-Type':'application/json'}); res.end(JSON.stringify({code:0,data}));
    }
  });
  const failures = [];let activePage;
  async function check(name, run) {
    try { await run(); console.log('PASS', name); }
    catch (error) {
      failures.push(name + ': ' + error.message); console.error('FAIL', name, error.message);
      if(activePage){console.error(await activePage.evaluate(()=>({bubble:window.BgmBubble?.current()?.inspect(),
        mode:document.querySelector('.pet-feature')?.dataset.interactionMode,
        grip:document.querySelector('.ball-grip')?.getBoundingClientRect().toJSON(),
        gripStyle:document.querySelector('.ball-grip')?.style.cssText,
        gripComputed:(()=>{const g=document.querySelector('.ball-grip'),c=g&&getComputedStyle(g);return c&&{left:c.left,top:c.top,transform:c.transform,transition:c.transition,position:c.position,parent:g.parentElement.className};})(),
        phase:window.petScene?.inspect().phase,
        canvas:document.querySelector('canvas')?.getBoundingClientRect().toJSON()})));
        await activePage.screenshot({path:path.join(output,'failure-'+name.split(' ')[0]+'.png')});}
    }
  }
  try {
    for (const standalone of [false,true]) {
      const context = await s.browser.newContext({viewport:{width:320,height:568},reducedMotion:'reduce',deviceScaleFactor:standalone?2:1});
      const page = await context.newPage(), errors = [];activePage=page;
      page.on('pageerror', error => errors.push(error.message));
      await page.addInitScript(() => {
        localStorage.setItem('token','fixture.'+btoa(JSON.stringify({user_id:1}))+'.signature');
        localStorage.setItem('lxm_bgm_autoplay_enabled',JSON.stringify({version:1,value:false,revision:1}));
        document.addEventListener('pet:render', event => { window.petScene = event.detail.scene; }, true);
      });
      try {
        await page.goto(s.origin + '/pages/pet.html' + (standalone?'?standalone=1':''));
        if (!standalone) { await page.locator('#app-entry-direct').click(); await page.locator('#app-entry').waitFor({state:'detached'}); }
        await page.getByRole('button',{name:'查看我们的回忆',exact:true}).waitFor();
        await page.waitForFunction(() => petScene?.inspect().available);
        const mode = standalone?'standalone':'shell';
        // A known circular texture must remain circular in CSS pixels at every aspect ratio.
        await page.evaluate(async () => {
          const marker = document.createElement('canvas'); marker.width = marker.height = 120;
          const ctx = marker.getContext('2d'); ctx.fillStyle='#ff00ff'; ctx.beginPath();ctx.arc(60,60,56,0,Math.PI*2);ctx.fill();
          await petScene.retryResources({ball:marker.toDataURL()});
          void petScene.play('play');petScene.setBall({x:425.5,y:924});
        });
        for (const size of [{width:320,height:568},{width:375,height:667},{width:393,height:852},
          {width:360,height:800},{width:440,height:956},{width:667,height:375}]) {
          await page.setViewportSize(size);
          await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
          await check(`${mode} ${size.width}x${size.height} round pixels and square icons`, async () => {
            const shape = await page.locator('canvas').evaluate(canvas => {
              const rect = canvas.getBoundingClientRect(),ctx=canvas.getContext('2d');
              const pixels=ctx.getImageData(0,0,canvas.width,canvas.height).data;
              let left=canvas.width,right=-1,top=canvas.height,bottom=-1;
              for(let y=0;y<canvas.height;y++)for(let x=0;x<canvas.width;x++){
                const n=(y*canvas.width+x)*4;
                if(pixels[n]>245&&pixels[n+1]<15&&pixels[n+2]>245){left=Math.min(left,x);right=Math.max(right,x);top=Math.min(top,y);bottom=Math.max(bottom,y);}
              }
              return {width:(right-left+1)*rect.width/canvas.width,height:(bottom-top+1)*rect.height/canvas.height};
            });
            assert(shape.width>10&&shape.height>10,'the test ball is visible on the real canvas');
            assert(Math.abs(shape.width-shape.height)<=1.5, `circular ball distorted to ${shape.width}x${shape.height}`);
            const icons=await page.locator('.room-header .pet-icon,.state-meters .pet-icon,.interaction-hub .pet-icon').evaluateAll(nodes=>nodes.map(n=>({loaded:n.complete&&n.naturalWidth>0,rect:n.getBoundingClientRect().toJSON()})));
            assert.equal(icons.length,10);
            assert(icons.every(i=>i.loaded&&i.rect.width>0&&Math.abs(i.rect.width-i.rect.height)<.5),'the Figma icons load and retain their square viewports');
            const readings=await page.getByRole('meter').evaluateAll(nodes=>nodes.map(n=>{
              const value=n.querySelector('strong'),rv=value.getBoundingClientRect(),label=n.querySelector('.meter-heading span').getBoundingClientRect();
              return [n.getAttribute('aria-label'),value.textContent,getComputedStyle(value).color,rv.left>=label.right-.5&&rv.right<=n.getBoundingClientRect().right+.5];
            }));
            assert.deepEqual(readings,[['饱腹','100','rgb(153, 80, 25)',true],['精力','80','rgb(52, 93, 159)',true],['心情','0','rgb(163, 62, 107)',true]]);
            const nav=page.locator('.room-icon');
            assert((await nav.evaluateAll(nodes=>nodes.every(n=>n.offsetWidth===44&&n.offsetHeight===44&&getComputedStyle(n).borderRadius==='22px'))),'round navigation buttons retain a 44px target');
            assert.equal((await nav.first().innerText()).trim(),'');
            assert((await nav.first().locator('img').getAttribute('src')).endsWith('/back.svg'));
            assert((await page.locator('.dock-grid').evaluate(n=>getComputedStyle(n,'::before').backdropFilter)).includes('blur'));
            assert.equal(await page.locator('.bgm-bubble[data-page="pet"]:visible .bgm-record').count(),1);
          });
        }
        await page.setViewportSize({width:320,height:568});
        await page.evaluate(async()=>{petScene.skipVisual();await petScene.retryResources({ball:'/static/pet-assets/v4/ball.webp'});});
        await page.screenshot({path:path.join(output,mode+'-320.png')});
        await check(`${mode} touch follows the displayed puppy`,async()=>{
          const hits=await page.evaluate(()=>[petScene.hitTest({clientX:164.7,clientY:350.2}),petScene.hitTest({clientX:5,clientY:5})]);
          assert.deepEqual(hits,[true,false],'touch hits the visible body and rejects room background');
        });
        await check(`${mode} shared audio and pet controls`, async () => {
          await page.locator('.bgm-record').click();
          await page.getByRole('button',{name:'播放音乐',exact:true}).waitFor();
          await page.getByRole('button',{name:'收起音乐控制'}).click();
          await page.locator('[data-pet-action="play"]').click();
          await page.locator('[data-pet-action="joint-invite"]').click();
          await page.locator('[data-pet-action="joint-accept"]').click();
          await page.locator('[data-pet-action="joint-pass"]').waitFor();
          assert.equal(await page.locator('[data-photo="start"]:visible').count(),0);
          const grip=page.getByRole('button',{name:'拖动小球到小梦手边',exact:true});
          const box=await grip.boundingBox();
          // Hand-checked 851x1848 artwork at 320x568, centered cover: ball (625,1415), hand (490,1360).
          assert(Math.abs(box.x+box.width/2-235)<2&&Math.abs(box.y+box.height/2-469)<2,'drag target follows the displayed ball: '+JSON.stringify(box));
          await page.mouse.move(box.x+box.width/2,box.y+box.height/2);await page.mouse.down();
          await page.mouse.move(184.3,448,{steps:8});await page.mouse.up();
          await page.getByRole('button',{name:'再来一次',exact:true}).waitFor({timeout:5000});
          await page.getByRole('button',{name:'好啦',exact:true}).click();
          await page.locator('[data-photo="start"]').waitFor();
          assert.equal(await page.locator('.bgm-bubble:visible .bgm-record').count(),1,'one music control after finishing the round');

        });
        assert.deepEqual(errors,[],'no browser runtime errors');
      } finally { await context.close(); }
    }
    assert.deepEqual(failures,[]);
    console.log('PASS real pet pages, small/tall/landscape aspect ratios, SVGs, BGM and drag interaction');
  } finally { await s.close(); }
})().catch(error=>{console.error(error);process.exitCode=1;});
