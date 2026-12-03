const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const{setup}=require('./appshell_browser_helpers.cjs');
const token=n=>'e30.'+Buffer.from(JSON.stringify({user_id:n})).toString('base64url')+'.fixture';
const source=Array.from({length:8},(_,i)=>({id:101+i,content_text:'动态 '+(101+i)+' #生活 '+('保留原有朋友圈正文和稳定记录。'.repeat(30)),image_urls:i===0?['/broken.png','/other.png']:[],scheduled_publish_time:'2026-10-'+String(22-i).padStart(2,'0')+'T12:30:00',city:'北京',display_likes:12,display_comments:1,user_liked:false,comments:[{id:201+i,content:'我的评论 '+(201+i),reply_to_lxm:false,lxm_reply:'回复 '+(201+i),lxm_reply_read_at:null}]}));
let loseLike=true,loseComment=true,failList=false,unauthorizedLike=false,commentId=500,events=[],writes=[];
(async()=>{
 const s=await setup({minimalRoutes:false,fault(req,res,url){if(url.pathname==='/other.png'){res.writeHead(200,{'Content-Type':'image/png'});res.end(fs.readFileSync('frontend/static/images/feed/bg_default.png'));return true}},api(req,res,url){
  const auth=!!req.headers.authorization,json=data=>{res.writeHead(200,{'Content-Type':'application/json'});res.end(JSON.stringify({code:0,data}))};
  if(url.pathname==='/api/auth/login')return json({token:token(1)});
  if(url.pathname==='/api/bgm/catalog')return json({tracks:[]});
  if(url.pathname==='/api/feed/config/header')return json({display_nickname:'林小梦',signature:'今天也在认真生活',home_city:'北京'});
  if(url.pathname==='/api/feed/list'){
   if(failList){failList=false;res.writeHead(500);return res.end(JSON.stringify({code:500,message:'当前列表失败'}))}
   const start=url.searchParams.get('cursor')==='page2'?3:0,batch=source.slice(start,start?8:4).map(p=>{const item=structuredClone(p);if(!auth){delete item.user_liked;delete item.comments}return item});return json({posts:batch,next_cursor:start?null:'page2'});
  }
  if(url.pathname==='/api/feed/events'){res.writeHead(200,{'Content-Type':'text/event-stream'});res.write(': heartbeat\n\n');events.push(res);return}
  if(req.method!=='GET'){writes.push({path:url.pathname,method:req.method});if(url.pathname==='/api/feed/enter')return json({anchor_comment_id:201});
   const like=/\/api\/feed\/(\d+)\/like$/.exec(url.pathname);if(like){if(unauthorizedLike){unauthorizedLike=false;res.writeHead(401,{'Content-Type':'application/json'});return res.end(JSON.stringify({detail:'expired'}))}const post=source.find(p=>p.id===Number(like[1]));post.user_liked=req.method==='POST';post.display_likes=post.user_liked?13:12;if(loseLike){loseLike=false;res.writeHead(200,{'Content-Type':'application/json','Content-Length':'999'});res.write('{\"code\":');return setImmediate(()=>res.destroy())}return json({user_liked:post.user_liked,display_likes:post.display_likes})}
   const comment=/\/api\/feed\/(\d+)\/comments$/.exec(url.pathname);if(comment){let raw='';req.on('data',d=>raw+=d);req.on('end',()=>{const body=JSON.parse(raw),post=source.find(p=>p.id===Number(comment[1]));post.comments.push({id:++commentId,content:body.content,reply_to_lxm:!!body.reply_to_lxm});post.display_comments++;if(loseComment){loseComment=false;res.writeHead(200,{'Content-Type':'application/json','Content-Length':'999'});res.write('{\"code\":');setImmediate(()=>res.destroy())}else json({comment_id:commentId})});return}
   return json({});
  }
  if(url.pathname==='/api/chat/unread')return json({count:2});
  return json({items:[],messages:[],has_more:false});
 }});
 try{
  await s.page.addInitScript(()=>{
   const Native=IntersectionObserver;window.feedObservers=[];window.IntersectionObserver=class{constructor(callback,options){this.callback=callback;this.options=options;this.targets=new Set();this.native=new Native(entries=>{if(!options?.threshold)callback(entries,this)},options);feedObservers.push(this)}observe(target){this.targets.add(target);this.native.observe(target)}unobserve(target){this.targets.delete(target);this.native.unobserve(target)}disconnect(){this.targets.clear();this.native.disconnect()}};
   const ES=EventSource;window.feedSources=[];window.EventSource=new Proxy(ES,{construct(target,args){const e=Reflect.construct(target,args);feedSources.push(e);return e}});
  });
  await s.page.goto(s.origin+'/pages/feed.html');await s.page.waitForFunction(()=>window.AppShell?.router.current?.phase==='mounted'&&!document.querySelector('#feed-boot-loading.is-visible'));
  assert.equal(writes.length,0);assert.equal(await s.page.locator('.comment-row').count(),0);assert.equal(await s.page.evaluate(()=>feedSources.length),0);
  await s.page.evaluate(()=>AppShell.router.navigate('/pages/settings.html'));await s.page.evaluate(()=>AppShell.router.navigate('/pages/feed.html'));
  await s.page.waitForFunction(()=>!document.querySelector('#feed-boot-loading.is-visible'));await s.page.locator('[data-feed-action=back]').click();
  await s.page.waitForFunction(()=>AppShell.router.current.route.name==='settings'&&AppShell.router.current.phase==='mounted',null,{timeout:3000});
  await s.page.evaluate(()=>AppShell.router.navigate('/pages/feed.html'));await s.page.waitForFunction(()=>!document.querySelector('#feed-boot-loading.is-visible'));
  await s.page.locator('.like-act').first().click();await s.page.locator('#auth-login-modal.is-open').waitFor();assert.equal(writes.length,0);
  await s.page.locator('#auth-modal-login-username').fill('abcdef');await s.page.locator('#auth-modal-login-password').fill('abc12345');await s.page.locator('[data-auth-modal-submit="login"]').click();
  await s.page.waitForSelector('.comment-row');await s.page.waitForFunction(()=>feedSources.length===1&&!document.querySelector('#feed-boot-loading.is-visible'));
  assert.equal(writes.filter(r=>r.path==='/api/feed/enter').length,1);assert.equal(writes.filter(r=>r.path.endsWith('/like')).length,0);
  await s.page.locator('.like-act').first().click();await s.page.waitForFunction(()=>document.querySelector('[data-post-id="101"]')?.dataset.liked==='1'&&document.querySelectorAll('.feed-item').length===4);
  await s.page.waitForTimeout(200);assert.equal(writes.filter(r=>r.path.endsWith('/like')).length,1);
  await s.page.locator('.comment-act').first().click();await s.page.locator('#comment-input').fill('丢响应但服务器已保存的评论');await s.page.locator('#comment-send').click();await s.page.waitForSelector('[data-comment-id="501"]');
  assert.equal(writes.filter(r=>r.path.endsWith('/comments')).length,1);assert.equal(await s.page.locator('[data-comment-id="501"] .comment-content').textContent(),'丢响应但服务器已保存的评论');
  await s.page.keyboard.press('Escape');assert.equal(await s.page.evaluate(()=>document.body.style.overflow),'');
  await s.page.locator('.like-act').first().click();await s.page.waitForFunction(()=>document.querySelector('[data-post-id=\"101\"]')?.dataset.liked==='0');assert.equal(writes.filter(r=>r.path.endsWith('/like')).length,2);
  await s.page.locator('[data-post-id=\"102\"] .comment-act').click();await s.page.locator('#comment-input').fill('核实后新的合法评论');await s.page.locator('#comment-send').click();await s.page.waitForSelector('[data-comment-id=\"502\"]');assert.equal(writes.filter(r=>r.path.endsWith('/comments')).length,2);
  // Actual overlay controls and keyboard navigation; slow/broken media cannot hold boot forever.
  await s.page.locator('.feed-images img').nth(1).click();await s.page.locator('.preview-close').waitFor();assert.equal(await s.page.evaluate(()=>document.body.style.overflow),'hidden');await s.page.keyboard.press('ArrowLeft');assert.equal(await s.page.locator('.preview-counter').textContent(),'1 / 2');await s.page.keyboard.press('Escape');assert.equal(await s.page.locator('.preview-overlay').count(),0);assert.equal(await s.page.evaluate(()=>document.body.style.overflow),'');
  await s.page.locator('#bottom-sentinel').scrollIntoViewIfNeeded();await s.page.waitForSelector('[data-post-id="108"]');
  const expected=source.map(p=>({id:String(p.id),content:p.content_text}));assert.deepEqual(await s.page.locator('.feed-item').evaluateAll(nodes=>nodes.map(n=>({id:n.dataset.id,content:n.querySelector('.feed-text').textContent}))),expected);
  await s.page.locator('[data-post-id=\"101\"] .feed-expand').click();assert.equal(await s.page.locator('[data-post-id=\"101\"] .feed-text').evaluate(n=>n.classList.contains('collapsed')),false);
  // 60% reply exposure, 3-second post dwell. 2.9 seconds from the old instance must not carry over.
  await s.page.evaluate(()=>{const o=feedObservers.findLast(o=>o.options?.threshold===.6),target=document.querySelector('.comment-reply');o.callback([{target,isIntersecting:true,intersectionRatio:.59}]);window.oldFeedContext=AppShell.router.current.context;window.oldFeedSource=feedSources.at(-1);window.oldFeedObserver=feedObservers.findLast(o=>o.options?.threshold===.5);window.oldFeedTarget=document.querySelector('.feed-item');oldFeedObserver.callback([{target:oldFeedTarget,isIntersecting:true,intersectionRatio:.5}])});
  assert.equal(writes.filter(r=>r.path==='/api/feed/comments/201/read').length,0);await s.page.waitForTimeout(2900);
  await s.page.evaluate(()=>AppShell.router.navigate('/pages/diary.html'));await s.page.waitForFunction(()=>AppShell.router.current.route.name==='diary'&&AppShell.router.current.phase==='mounted');
  await s.page.evaluate(()=>{oldFeedObserver.callback([{target:oldFeedTarget,isIntersecting:true,intersectionRatio:1}]);oldFeedSource.onmessage({data:JSON.stringify({type:'feed_new',delta:9})})});await s.page.waitForTimeout(250);
  assert.equal(writes.filter(r=>r.path==='/api/feed/101/read').length,0);assert.equal(await s.page.evaluate(()=>oldFeedContext.scope.inspect().resources),0);
  source[0].comments.push({id:600,content:'离开时新增',lxm_reply:'离线新增回复',lxm_reply_read_at:null});
  await s.page.goBack();await s.page.waitForSelector('[data-comment-id="600"]');await s.page.waitForSelector('[data-post-id="108"]');await s.page.waitForFunction(()=>feedSources.length===2&&!document.querySelector('#feed-boot-loading.is-visible'));
  assert.deepEqual(await s.page.locator('.feed-item').evaluateAll(nodes=>nodes.map(n=>({id:n.dataset.id,content:n.querySelector('.feed-text').textContent}))),expected);assert.equal(writes.filter(r=>r.path==='/api/feed/enter').length,2);
  await s.page.evaluate(()=>{const target=document.querySelector('.feed-item');feedObservers.findLast(o=>o.options?.threshold===.5).callback([{target,isIntersecting:true,intersectionRatio:.5}]);const reply=document.querySelector('.comment-reply');feedObservers.findLast(o=>o.options?.threshold===.6).callback([{target:reply,isIntersecting:true,intersectionRatio:.6}])});
  await s.page.waitForTimeout(2900);assert.equal(writes.filter(r=>r.path==='/api/feed/101/read').length,0);await s.page.waitForTimeout(250);assert.equal(writes.filter(r=>r.path==='/api/feed/101/read').length,1);assert.equal(writes.filter(r=>r.path==='/api/feed/comments/201/read').length,1);
  assert.equal(await s.page.locator('[data-post-id="101"] .feed-text').evaluate(n=>n.classList.contains('collapsed')),false);
  await s.page.locator('.feed-images img').nth(1).click();
  const gestures = await s.context.newCDPSession(s.page);
  await gestures.send('Emulation.setTouchEmulationEnabled', {enabled: true, maxTouchPoints: 2});
  const touch = (type, touchPoints = []) => gestures.send('Input.dispatchTouchEvent', {type, touchPoints});
  await touch('touchStart', [{id: 1, x: 100, y: 300}, {id: 2, x: 150, y: 300}]);
  await touch('touchMove', [{id: 1, x: 75, y: 300}, {id: 2, x: 175, y: 300}]);
  await touch('touchEnd');
  assert.equal(await s.page.locator('.preview-slide[aria-hidden="false"] img').evaluate(n=>n.style.transform),'scale(2)');
  await s.page.locator('.preview-close').click();
  await s.page.locator('.feed-images img').nth(1).click();
  await touch('touchStart', [{x: 220, y: 300}]);
  await touch('touchMove', [{x: 100, y: 300}]);
  await touch('touchEnd');
  assert.equal(await s.page.locator('.preview-counter').textContent(),'1 / 2');
  await s.page.locator('.preview-close').click();
  const readCount=s.requests.filter(r=>r.path==='/api/feed/list').length;await s.page.evaluate(()=>{scrollTo(0,0);for(const [type,y]of[['touchstart',100],['touchmove',200],['touchend',200]]){const event=new Event(type);Object.defineProperty(event,'touches',{value:[{clientX:100,clientY:y}]});window.dispatchEvent(event)}});await s.page.waitForTimeout(350);assert.equal(s.requests.filter(r=>r.path==='/api/feed/list').length,readCount+1);
  const before=writes.filter(r=>r.path==='/api/feed/enter').length;failList=true;events.at(-1).write('data: '+JSON.stringify({type:'feed_new',delta:2})+'\n\n');await s.page.locator('#new-feed-bar').click();await s.page.locator('#state-error').waitFor({state:'visible'});await s.page.locator('#btn-retry').click();await s.page.locator('#state-error').waitFor({state:'hidden'});assert.equal(writes.filter(r=>r.path==='/api/feed/enter').length,before);
  await s.page.evaluate(()=>AppShell.router.navigate('/pages/feed.html?focus=unread_reply'));await s.page.waitForSelector('.comment-highlighted');const epoch=await s.page.evaluate(()=>AppShell.router.current.context.routeEpoch);await s.page.evaluate(()=>AppShell.router.navigate('/pages/feed.html?focus=unread_reply'));assert.equal(await s.page.evaluate(()=>AppShell.router.current.context.routeEpoch),epoch);
  unauthorizedLike=true;await s.page.locator('.like-act').first().click();await s.page.locator('#auth-login-modal.is-open').waitFor();await s.page.waitForFunction(()=>!AppShell.services.auth.snapshot().authenticated);assert.equal(await s.page.locator('.comment-row').count(),0);assert.equal(await s.page.evaluate(()=>feedSources.every(e=>e.readyState===EventSource.CLOSED)),true);await s.page.locator('.auth-modal-close').click();
  assert.deepEqual(s.errors,[]);const out='docs/design/h5-appshell/execution/evidence/step-017';fs.mkdirSync(out,{recursive:true});await s.page.screenshot({path:path.join(out,'feed.png')});fs.writeFileSync(path.join(out,'feed-browser.json'),JSON.stringify({status:'PASS',layer:'Actual Feed module/Chrome/history/fetch with controlled business responses; native SSE; observer ratios and dwell boundary invoked explicitly. Not physical input/device or real backend SQL.',build:s.config.buildId,expected,writes,errors:s.errors},null,2)+'\n');
  console.log('PASS Feed visitor/login, single enter, original-ID truth after lost writes/offline replies, dedup/history, 60%/3s fresh exposure, disposal, overlays and same-path focus');
 }catch(e){console.error('FEED',await s.page.evaluate(()=>({route:window.AppShell?.router.current?.route.name,text:document.body.innerText.slice(-700),resources:window.AppShell?.router.current?.context.scope.inspect()})),s.errors);throw e}finally{for(const event of events)event.end();await s.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
