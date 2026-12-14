const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {setup}=require('./appshell_browser_helpers.cjs');
// Real AppShell and real feed rendering, with controlled badge counts and local images.
const folder=process.env.APPSHELL_EVIDENCE_DIR || require('node:path').join(require('node:os').tmpdir(),'lxm-home-feed-responsive');fs.mkdirSync(folder,{recursive:true});
(async()=>{
 let count=0;
 const news='路过一家小店，想把今天的好天气也分享给你。';
 const photos=['https://demo.invalid/one.webp','https://demo.invalid/two.webp'];
 const s=await setup({minimalRoutes:false,api(req,res,url){
  let data={};
  if(url.pathname==='/api/bgm/catalog')data={catalog_version:1,default_track_id:null,tracks:[]};
  if(url.pathname==='/api/diary/list')data={items:[]};
  if(url.pathname==='/api/feed/list')data={posts:[
    {id:3,content_text:news,scheduled_publish_time:'2026-11-06T09:30:00',image_urls:[]},
    {id:2,content_text:'较早的一条',image_urls:photos.slice(0,1)},
    {id:1,image_urls:[photos[1],'https://demo.invalid/unused.webp']}
  ]};
  if(url.pathname==='/api/feed/badge')data={unread_reply_count:count,new_post_count:count,has_new:count>0};
  if(url.pathname==='/api/chat/unread')data={count:3};
  if(url.pathname==='/api/relationship/status')data={level:2,level_name:'熟悉',current_growth:42,next_threshold:100,progress_percent:42};
  if(url.pathname==='/api/relationship/detail')data={milestones:{known_days:32}};
  res.writeHead(200,{'Content-Type':'application/json'}).end(JSON.stringify({code:0,data}));
 }});
 try{
  const p=s.page;
  await p.route('https://demo.invalid/**',r=>r.fulfill({contentType:'image/webp',body:fs.readFileSync('frontend/static/images/home-thumbnails/v2/diary_1.1ff65a5fb6c1.webp')}));
  await p.addInitScript(()=>localStorage.setItem('token','e30.'+btoa(JSON.stringify({user_id:1}))+'.fixture'));
  const after=[];
  for(count of [0,1,123]){
   await p.setViewportSize({width:375,height:667});
   await p.goto(s.origin+'/pages/index.html');
   await p.locator('#app-entry-direct').click();
   await p.waitForFunction(()=>!document.querySelector('#app-entry') && window.HomeStartup?.phase==='ready'
     && document.querySelector('[data-home-module="feedBadge"]')?.dataset.state==='success'
     && document.querySelectorAll('#feed-thumbs img').length===2);
   const shown=count>99?'99+':String(count);
   assert.equal(await p.locator('#feed-preview-text').textContent(),news);
   assert.match(await p.locator('#feed-updated').textContent(),/09:30$/);
   assert.deepEqual(await p.locator('#feed-thumbs img').evaluateAll(images=>images.map(img=>img.src)),photos);
   assert.equal(await p.locator('#feed-reply-pill').isVisible(),count>0);
   if(count){
    assert.equal(await p.locator('#feed-reply-text').textContent(),'新回复 '+shown);
    assert.equal(await p.locator('#feed-footer-text').textContent(),'新动态 '+shown);
   }
   for(const [width,height] of [[320,568],[320,667],[360,740],[360,800],[371,678],[375,667],[375,812],[377,837],[390,844],[402,874],[430,932]]){
    await p.setViewportSize({width,height});
    const item=await p.locator('#feed-entry-card').evaluate(card=>{
     const rect=selector=>card.querySelector(selector).getBoundingClientRect();
     const [a,b]=[...card.querySelectorAll('#feed-thumbs img')].map(el=>el.getBoundingClientRect());
     const body=rect('#feed-preview-text'),footer=rect('.home-feed-footer');
     const text=[...card.querySelectorAll('.home-card-title,#feed-updated,#feed-preview-text,#feed-footer-text,#feed-reply-text')];
     const cta=document.querySelector('.home-cta-btn').getBoundingClientRect();
     return {
       ordered:a.right<b.left && b.right<=card.getBoundingClientRect().right,
       photos:[a,b].map(box=>[box.width,box.height]),
       gap:a.left-Math.max(...text.map(el=>el.getBoundingClientRect().right)),
       stacked:rect('.home-feed-head-text').bottom<=body.top+.5&&body.bottom<=footer.top+.5,
       bottom:cta.bottom,overflow:document.documentElement.scrollWidth>innerWidth ||
         card.querySelector('.home-feed-left').scrollWidth>card.querySelector('.home-feed-left').clientWidth+1
     };
    });
    const name=width+'x'+height+' count '+count+' '+JSON.stringify(item);
    assert.ok(item.ordered && item.stacked && !item.overflow,name);
    assert.ok(item.gap>=6 && item.bottom<=height,name);
    for(const [w,h] of item.photos)assert.ok(w>=60 && Math.abs(w*4/3-h)<.1,name);
    after.push({width,height,count,...item});
    if(count===123 && width===375)await p.locator('#feed-entry-card').screenshot({path:path.join(folder,'feed-'+width+'x'+height+'.png')});
   }
   if(count!==1){
    await p.locator('#feed-thumbs img').first().click();
    await p.waitForFunction(()=>AppShell.router.current.route.name==='feed');
    assert.equal(new URL(p.url()).searchParams.get('focus'),count?'unread_reply':null);
   }
  }
  fs.writeFileSync(path.join(folder,'layout-check.json'),JSON.stringify({scope:'AppShell, controlled API',after},null,2));
  console.log('PASS latest post, ordered 3:4 thumbnails, counts, first screen and Feed navigation at '+after.length+' sizes/states');
 }finally{await s.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
