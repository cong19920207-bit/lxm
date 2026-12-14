// Real AppShell/Chrome controls and native audio; business API data is controlled.
const assert = require('node:assert/strict'), fs = require('node:fs');
const {setup} = require('./appshell_browser_helpers.cjs');
const {tone} = require('./appshell_audio_fixtures.cjs');
const out = process.env.APPSHELL_EVIDENCE_DIR || require('node:path').join(require('node:os').tmpdir(),'lxm-compact-controls');
const sample = tone(), audio = Buffer.concat([sample.subarray(0,44), ...Array(30).fill(sample.subarray(44))]);
audio.writeUInt32LE(audio.length-8,4); audio.writeUInt32LE(audio.length-44,40);
const longName = '夜晚的风轻轻吹过窗边 · 一首陪你读完日记的很长很长的歌';
(async () => {
  let count = 2;
  const s = await setup({minimalRoutes:false, api(req,res,url) {
    let data = {items:[],posts:[]};
    if(url.pathname === '/api/bgm/catalog') data = {catalog_version:1,default_track_id:'one',tracks:[
      {id:'one',name:longName,audio_url:'https://controls.invalid/one.wav',media_version:'1',duration_seconds:60,cover_url:null,cover_version:null},
      {id:'two',name:'晚安',audio_url:'https://controls.invalid/two.wav',media_version:'1',duration_seconds:60,cover_url:null,cover_version:null}
    ].slice(0,count)};
    if(url.pathname === '/api/diary/list') data = {items:[2,1].map(id=>({id,content:'日记正文 '+id,covers_beijing_date:`2026-10-0${id}`,is_read:true})),total:2,page_size:50};
    if(url.pathname === '/api/relationship/status') data = {level:2,level_name:'熟悉',ai_current_emotion:'开心',current_growth:42,next_threshold:100,progress_percent:42};
    if(url.pathname === '/api/relationship/detail') data = {milestones:{known_days:32}};
    if(url.pathname === '/api/chat/unread') data = {count:9};
    if(url.pathname === '/api/feed/badge') data = {unread_reply_count:1,new_post_count:1,has_new:true};
    if(url.pathname === '/api/feed/events') {res.writeHead(200,{'Content-Type':'text/event-stream'}).end(': idle\n\n');return;}
    res.writeHead(200,{'Content-Type':'application/json'}).end(JSON.stringify({code:0,data}));
  }});
  const p=s.page, state=()=>p.evaluate(()=>AppShell.services.audio.state());
  try {
    fs.mkdirSync(out,{recursive:true});
    await p.route('https://controls.invalid/**',r=>r.fulfill({contentType:'audio/wav',headers:{'Access-Control-Allow-Origin':'*'},body:audio}));
    await p.addInitScript(()=>localStorage.setItem('token','e30.'+btoa(JSON.stringify({user_id:1}))+'.fixture'));
    await p.goto(s.origin+'/pages/diary.html'); await p.locator('#app-entry-direct').click();
    await p.waitForFunction(()=>!document.querySelector('#app-entry') && window.BgmBubble?.current()?.inspect().visible);
    const anchor=await p.locator('.bgm-bubble>.bgm-record').boundingBox();
    await p.locator('.bgm-bubble>.bgm-record').click();
    const opened=await p.locator('.bgm-bubble>.bgm-record').boundingBox();
    assert.ok(Math.abs(opened.x-anchor.x)<1&&Math.abs(opened.y-anchor.y)<1,'展开时唱片保持原位置');
    assert.equal(await p.getByRole('button',{name:'下一首',exact:true}).count(),1,'展开音乐应提供下一首');
    await p.getByRole('button',{name:'下一首',exact:true}).click();
    await p.waitForFunction(()=>AppShell.services.audio.state().track?.id==='two');
    assert.equal((await state()).intent,'pause','暂停时切歌不能开始播放');
    assert.equal(await p.locator('.bgm-bubble-title').textContent(),'晚安');
    await p.getByRole('button',{name:'下一首',exact:true}).click();
    await p.waitForFunction(()=>AppShell.services.audio.state().track?.id==='one');
    await p.getByRole('button',{name:'播放音乐',exact:true}).click();
    await p.waitForFunction(()=>AppShell.services.audio.state().actual==='playing');
    await p.getByRole('button',{name:'收起音乐控制',exact:true}).click();
    assert.equal(await p.locator('.bgm-bubble-actions').isVisible(),false,'叉号只收起面板');
    assert.equal((await state()).actual,'playing','收起不暂停音乐');
    assert.equal((await state()).closed,false,'收起不写入关闭意图');
    const folded=await p.locator('.bgm-bubble>.bgm-record').boundingBox();
    assert.ok(Math.abs(folded.x-anchor.x)<1&&Math.abs(folded.y-anchor.y)<1,'收起后唱片仍在原位');
    await p.locator('.bgm-bubble>.bgm-record').click();
    await p.locator('.bgm-bubble>.bgm-record').click();
    assert.equal(await p.locator('.bgm-bubble-actions').isVisible(),false,'再次点唱片也能收起');
    assert.equal((await state()).actual,'playing');
    await p.locator('.bgm-bubble>.bgm-record').click();await p.mouse.click(3,200);
    assert.equal(await p.locator('.bgm-bubble-actions').isVisible(),false,'点面板外收起');
    assert.equal((await state()).actual,'playing');await p.locator('.bgm-bubble>.bgm-record').click();
    await p.waitForFunction(()=>document.querySelector('.bgm-bubble-title-text').getAnimations().some(a=>a.playState==='running'));
    for(const width of [320,390,430,1280]) {
      await p.setViewportSize({width,height:844}); await p.waitForTimeout(100);
      const rect=await p.locator('.bgm-bubble-actions').boundingBox();
      assert.ok(rect.x>=12 && rect.x+rect.width<=width-12,'展开面板不溢出窄屏');
      const disc=await p.locator('.bgm-bubble>.bgm-record').boundingBox();
      const name=await p.locator('.bgm-bubble-title').boundingBox();
      const controls=await p.locator('.bgm-bubble-controls').boundingBox();
      assert.ok(rect.x+rect.width<=disc.x,'控制面板从唱片左侧伸出');
      assert.ok(name.x>=rect.x && name.x+name.width<=rect.x+rect.width,'歌名在面板内完整布局');
      assert.ok(controls.x>=rect.x && controls.x+controls.width<=rect.x+rect.width,'控制按钮不溢出面板');
      await p.screenshot({path:`${out}/music-${width}.png`});
    }
    const panelWidth=(await p.locator('.bgm-bubble-actions').boundingBox()).width;
    await p.getByRole('button',{name:'下一首',exact:true}).click();
    await p.waitForFunction(()=>AppShell.services.audio.state().track?.id==='two' && AppShell.services.audio.state().actual==='playing');
    assert.equal((await p.locator('.bgm-bubble-actions').boundingBox()).width,panelWidth,'短歌名不改变面板宽度');
    assert.equal(await p.locator('.bgm-bubble-title-text').evaluate(el=>el.getAnimations().length),0,'短歌名不滚动');
    await p.getByRole('button',{name:'下一首',exact:true}).click();
    await p.waitForFunction(()=>AppShell.services.audio.state().track?.id==='one' && AppShell.services.audio.state().actual==='playing');
    await p.keyboard.press('Escape');
    assert.equal(await p.locator('.bgm-bubble-title-text').evaluate(el=>el.getAnimations().length),0,'收起时取消滚动');
    await p.locator('.bgm-bubble>.bgm-record').click();
    await p.emulateMedia({reducedMotion:'reduce'});
    await p.waitForFunction(()=>document.querySelector('.bgm-bubble-title-text').getAnimations().length===0);
    await p.emulateMedia({reducedMotion:'no-preference'});
    await p.getByRole('button',{name:'暂停音乐',exact:true}).click();
    await p.waitForFunction(()=>AppShell.services.audio.state().actual==='paused');
    assert.equal(await p.locator('.bgm-bubble-title-text').evaluate(el=>el.getAnimations().length),0);
    const dragStart=await p.locator('.bgm-bubble>.bgm-record').boundingBox();
    await p.mouse.move(dragStart.x+22,dragStart.y+22); await p.mouse.down();
    await p.mouse.move(dragStart.x+22,dragStart.y-48,{steps:8}); await p.mouse.up();
    assert.equal(await p.evaluate(()=>BgmBubble.current().inspect().expanded),false,'拖动展开唱片时收起');
    assert.equal((await state()).intent,'pause','拖动不改变播放意图');
    assert.ok((await p.locator('.bgm-bubble>.bgm-record').boundingBox()).y<dragStart.y-30,'拖动后仍能竖直移动');
    await p.keyboard.press('Escape'); await p.setViewportSize({width:390,height:844});
    await p.locator('[data-diary-action="previous"]').click();
    await p.waitForFunction(()=>document.querySelector('#diary-paper').dataset.diaryId==='1' && document.querySelector('#diary-reader').getAttribute('aria-busy')==='false');
    await p.getByRole('button',{name:'回到最新一篇',exact:true}).click();
    await p.waitForFunction(()=>document.querySelector('#diary-paper').dataset.diaryId==='2');
    assert.equal(await p.locator('#empty-date').isVisible(),false);
    await p.screenshot({path:`${out}/diary.png`});
    await p.evaluate(()=>AppShell.router.navigate('/pages/feed.html'));
    await p.waitForSelector('#feed-boot-loading',{state:'hidden'});
    await p.screenshot({path:`${out}/feed.png`});
    await p.getByRole('button',{name:'消息',exact:true}).click();
    await p.waitForFunction(()=>AppShell.router.current.route.name==='chat');
    await p.evaluate(()=>AppShell.router.navigate('/pages/index.html'));
    await p.waitForFunction(()=>window.HomeStartup?.phase==='ready');
    await p.waitForFunction(()=>document.querySelector('#unread-badge')?.textContent==='9' && document.querySelector('#unread-badge').style.display!=='none');
    for(const [width,height] of [[371,678],[377,837],[320,667],[430,932]]) {
      await p.setViewportSize({width,height});await p.locator('.home-cta-btn').scrollIntoViewIfNeeded();
      const layout=await p.locator('.home-cta-btn').evaluate(el=>{
        const box=el.getBoundingClientRect(),text=el.querySelector('.home-cta-text').getBoundingClientRect(),icon=el.querySelector('.home-cta-icon').getBoundingClientRect(),badge=el.querySelector('.unread-badge').getBoundingClientRect();
        return{height:box.height,bottom:box.bottom,noOverlap:icon.right<=text.left,badgeInside:badge.width>0&&badge.left>=text.left&&badge.right<=text.right,overflow:document.documentElement.scrollWidth>innerWidth};
      });
      assert.ok(layout.height>=44&&layout.height<=64,'主入口保持可触控且不过厚');
      assert.equal((await p.locator('.home-cta-text').innerText()).replace(/\s/g,''),'查看9条新消息');
      assert.ok(layout.noOverlap&&layout.badgeInside);assert.equal(layout.overflow,false);assert.ok(layout.bottom<=height);
      await p.screenshot({path:`${out}/home-${width}x${height}.png`});
    }
    await p.setViewportSize({width:390,height:844});
    await p.locator('.home-cta-btn').scrollIntoViewIfNeeded(); await p.screenshot({path:`${out}/home.png`});
    await p.locator('.home-cta-btn').click(); await p.waitForFunction(()=>AppShell.router.current.route.name==='chat');
    await p.locator('.bgm-bubble>.bgm-record').click(); await p.getByRole('button',{name:'关闭本次音乐',exact:true}).click();
    assert.equal((await state()).closed,true); assert.equal(await p.locator('.bgm-bubble').count(),0);
    count=1; await p.evaluate(()=>sessionStorage.removeItem('lxm_bgm_catalog_v1')); await p.reload(); await p.locator('#app-entry-direct').click();
    await p.waitForFunction(()=>!document.querySelector('#app-entry'));
    await p.evaluate(()=>AppShell.services.audio.player.play('home'));
    await p.waitForFunction(()=>window.BgmBubble?.current()?.inspect().visible);
    await p.locator('.bgm-bubble>.bgm-record').click(); assert.equal(await p.getByRole('button',{name:'下一首',exact:true}).isDisabled(),true);
    assert.deepEqual(s.errors,[]);
    fs.writeFileSync(`${out}/result.json`,JSON.stringify({status:'PASS',build:s.config.buildId,scope:'Desktop Chrome; controlled business APIs and native WAV audio; no phone/production claim'},null,2));
    console.log('PASS compact controls: latest diary, chat entrances, music next/pause/close, marquee, reduced motion, narrow screens, one-track disabled');
  } finally {await s.close();}
})().catch(error=>{console.error(error);process.exitCode=1});
