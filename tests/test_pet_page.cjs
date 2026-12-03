/* Real Chrome component with an explicitly controlled API fixture. */
const assert=require('node:assert/strict'),http=require('node:http'),fs=require('node:fs'),path=require('node:path');
const {chromium}=require('playwright');
const root=path.resolve(__dirname,'..');let server,browser;
(async()=>{
 server=http.createServer((req,res)=>{const u=new URL(req.url,'http://fixture');if(u.pathname==='/'){res.setHeader('Content-Type','text/html');res.end('<meta charset=utf-8><link rel=stylesheet href=/static/css/pages/pet.css><main id=pet></main>');return;}
 const file=path.resolve(root,'frontend','.'+u.pathname);if(!file.startsWith(root+'/frontend/static/')){res.writeHead(404);res.end();return;}
 try{res.setHeader('Content-Type',({'.js':'text/javascript','.css':'text/css','.webp':'image/webp','.png':'image/png','.svg':'image/svg+xml','.ttf':'font/ttf'})[path.extname(file)]||'application/octet-stream');res.end(fs.readFileSync(file));}catch{res.writeHead(404);res.end();}});
 await new Promise(r=>server.listen(0,'127.0.0.1',r));browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
 const page=await browser.newPage({viewport:{width:393,height:900}});await page.goto('http://127.0.0.1:'+server.address().port);
 await page.evaluate(async()=>{const {mountPet}=await import('/static/js/pet/page.js');window.mountPet=mountPet;window.calls=[];window.known=null;window.api={call:async path=>path==='/intro'?{adoption_enabled:true}:null,read:async()=>known,adoptionResult:async()=>{calls.push('query');return known;},adopt:async body=>{calls.push(body);known={pet_id:'fixture',name:body.name,age_days:30,life_days:1,adoption_date:'2026-10-31',stage:'puppy',values:{energy:80},relationship:'慢慢变熟悉'};throw new Error('response_lost');},rename:async body=>{known.name=body.name;return known;}};window.view=await mountPet({root:document.querySelector('main'),api,principalId:null,login:()=>calls.push('login')});});
 await page.getByRole('button',{name:'和小狗打个招呼',exact:true}).click();await page.getByText('登录后，接它回家',{exact:true}).click();assert.deepEqual(await page.evaluate(()=>calls),['login']);
 await page.evaluate(async()=>{await view.unmount();view=await mountPet({root:document.querySelector('main'),api,principalId:1});});
 await page.getByText('认识它，准备接回家',{exact:true}).click();await page.getByLabel('它的名字').fill('小满');await page.getByText('下一步，核对信息',{exact:true}).click();
 assert.equal(await page.locator('input[type=date]').count(),0);await page.getByText('确认领养，接它回家',{exact:true}).click();assert.equal(await page.evaluate(()=>calls.length),1);
 await page.locator('[name=acknowledged]').check();await page.getByText('确认领养，接它回家',{exact:true}).click();await page.getByText('查询领养结果',{exact:true}).waitFor();
 await page.evaluate(async()=>{await view.unmount();view=await mountPet({root:document.querySelector('main'),api,principalId:1});});
 await page.getByText('先看看它的房间',{exact:true}).click();assert.equal(await page.locator('main').getAttribute('data-route'),'home');
 assert.equal(await page.evaluate(()=>calls.filter(x=>typeof x==='object').length),1);assert.equal(await page.evaluate(()=>calls.filter(x=>x==='query').length),1);
 await page.evaluate(()=>{window.renameSends=0;const original=api.rename;api.rename=async body=>{renameSends++;return original(body);};});
 await page.locator('[data-action=profile]').click();await page.getByText('换一个名字',{exact:true}).click();
 for(const invalid of ['', '   ']){await page.getByLabel('新的名字').fill(invalid);await page.getByText('保存名字',{exact:true}).click();await page.getByLabel('新的名字').waitFor();assert.equal(await page.evaluate(()=>renameSends),0,'empty or whitespace names must not send a mutation');assert.equal(await page.getByRole('button',{name:'查询改名结果',exact:true}).count(),0);}
 await page.getByLabel('新的名字').fill('小圆');await page.getByText('保存名字',{exact:true}).click();await page.getByRole('heading',{name:'小圆',exact:true}).waitFor();
 await page.evaluate(()=>{window.renamePosts=0;const prior=api.call;api.rename=async body=>{renamePosts++;known={...known,name:body.name};throw Error('rename_receipt_lost');};api.call=async(path,...args)=>path.startsWith('/rename-requests/')?{event_id:'rename-original',pet:known,name:known.name}:prior?.(path,...args);});await page.getByRole('button',{name:'换一个名字',exact:true}).click();await page.getByLabel('新的名字').fill('只改一次');await page.getByRole('button',{name:'保存名字',exact:true}).click();await page.getByRole('button',{name:'查询改名结果',exact:true}).click();await page.getByRole('heading',{name:'只改一次',exact:true}).waitFor();assert.equal(await page.evaluate(()=>renamePosts),1);
 await page.evaluate(()=>{window.renameBindings=[];const prior=api.call;api.rename=async body=>{renameBindings.push({...body});if(renameBindings.length===1)throw Error('offline_before_send');known={...known,name:body.name};return known;};api.call=async(path,...args)=>path.startsWith('/rename-requests/')?null:prior(path,...args);});await page.getByRole('button',{name:'换一个名字',exact:true}).click();await page.getByLabel('新的名字').fill('同次安全重试');await page.getByRole('button',{name:'保存名字',exact:true}).click();await page.getByRole('button',{name:'查询改名结果',exact:true}).click();await page.getByRole('button',{name:'重试这次改名',exact:true}).click();await page.getByRole('heading',{name:'同次安全重试',exact:true}).waitFor();assert.equal(await page.evaluate(()=>new Set(renameBindings.map(x=>x.request_key)).size),1);
 await page.evaluate(()=>view.unmount());console.log('PASS guest demo/login; name-only draft/consent; lost-response reload queries once; skip no touch; rename profile');
 await page.evaluate(async()=>{window.attempts=[];window.finishes=[];api.call=async(path,method,body)=>{
  if(path==='/interactions'){const a={id:'attempt-'+attempts.length,kind:body.kind,state:'pending',payload:{minimum_seconds:body.kind==='play'?3:.8,merge_seconds:.1},pet:known};attempts.push(a);return a;}
  const a=attempts.at(-1);if(path.endsWith('/finish')){finishes.push(body);a.state=body.cancel?'cancelled':'done';a.result={reaction:{type:'lean_towards_hand'}};return a;}return a;
 };view=await mountPet({root:document.querySelector('main'),api,principalId:1});view.go('success');});
 await page.getByText('轻轻摸摸它',{exact:true}).click();await page.getByText('在它身上轻轻滑动',{exact:true}).waitFor();
 let rect=await page.locator('canvas').boundingBox();await page.mouse.move(rect.x+2,rect.y+2);await page.mouse.down();await page.mouse.move(rect.x+10,rect.y+12);await page.mouse.up();
 assert.equal(await page.evaluate(()=>finishes.length),0);
 await page.getByText('帮我摸一下',{exact:true}).click();await page.waitForFunction(()=>document.querySelector('main').dataset.route==='home');
 assert.equal(await page.evaluate(()=>finishes.filter(x=>!x.cancel).length),1);
 await page.getByText('摸摸',{exact:true}).click();await page.getByText('在它身上轻轻滑动',{exact:true}).waitFor();
 await page.locator('canvas').scrollIntoViewIfNeeded();rect=await page.locator('canvas').boundingBox();const x=rect.x+rect.width*.5,y=rect.y+rect.height*.65;
 await page.mouse.move(x,y);await page.mouse.down();await page.mouse.move(x+15,y+4);await page.waitForTimeout(850);await page.mouse.move(x-10,y+8);await page.mouse.up();
 await page.waitForFunction(()=>finishes.filter(x=>!x.cancel).length===2);await page.waitForFunction(()=>view.interactions.inspect().attempt===null);
 await page.getByText('摸摸',{exact:true}).click();await page.getByRole('button',{name:'先歇一会儿',exact:true}).click();await page.waitForFunction(()=>finishes.at(-1)?.cancel===true);
 await page.evaluate(()=>{const original=api.call;window.lost=false;api.call=async(path,method,body)=>{const result=await original(path,method,body);if(path.endsWith('/finish')&&!body.cancel&&!lost){lost=true;throw new Error('response_lost');}return result;};view.go('success');});
 await page.getByText('轻轻摸摸它',{exact:true}).click();await page.getByText('帮我摸一下',{exact:true}).click();await page.getByText('查询结果',{exact:true}).waitFor();
 const submitted=await page.evaluate(()=>finishes.length);
 await page.evaluate(async()=>{await view.unmount();view=await mountPet({root:document.querySelector('main'),api,principalId:1});});
 await page.waitForFunction(()=>view.interactions.inspect().attempt===null);assert.equal(await page.evaluate(()=>finishes.length),submitted);
 await page.evaluate(()=>{window.feedCount=0;const previous=api.call;api.call=async(path,method,body)=>path==='/feed'?{id:'feed-'+(++feedCount),kind:'feed',state:feedCount===1?'done':'refused',pet:known,result:{reason:'already_full'}}:previous(path,method,body);});
 await page.getByText('喂食',{exact:true}).click();await page.waitForFunction(()=>view.scene.inspect().phase==='feed');await page.waitForFunction(()=>view.interactions.inspect().attempt===null);
 await page.getByText('喂食',{exact:true}).click();await page.waitForFunction(()=>view.scene.inspect().phase==='refuse');await page.waitForFunction(()=>view.scene.inspect().phase==='idle');assert.equal(await page.evaluate(()=>feedCount),2);
 await page.getByText('玩球',{exact:true}).click();await page.getByText('自己玩',{exact:true}).click();const toy=page.getByRole('button',{name:'拖动小球陪它玩',exact:true});await toy.waitFor();await toy.scrollIntoViewIfNeeded();const ball=await toy.boundingBox();
 const beforePlay=await page.evaluate(()=>finishes.length);await page.mouse.move(ball.x+ball.width/2,ball.y+ball.height/2);await page.mouse.down();await page.mouse.move(ball.x+30,ball.y+3);await page.waitForTimeout(3100);await page.mouse.up();
 await page.waitForFunction(()=>view.interactions.inspect().attempt===null);assert.equal(await page.evaluate(()=>finishes.length),beforePlay+1);assert.equal(await toy.isVisible(),false);assert.equal(await page.evaluate(()=>view.scene.inspect().phase),'idle');
 await page.evaluate(()=>{window.jointCalls=[];const previous=api.call;api.call=async(path,method,body)=>{if(!path.startsWith('/joint/'))return previous(path,method,body);jointCalls.push(path);if(path.endsWith('/invitations'))return window.jointAttempt={id:'joint',kind:'joint_ball',state:'invited',payload:{},pet:known};jointAttempt.state=path.endsWith('/accept')||path.endsWith('/pass')?'pending':path.endsWith('/resolve')?'done':'cancelled';jointAttempt.result={};return {...jointAttempt};};});
 await page.getByText('玩球',{exact:true}).click();await page.getByRole('button',{name:'和小梦一起',exact:true}).click();await page.getByText('好呀',{exact:true}).click();await page.getByText('帮我递过去',{exact:true}).click();await page.getByText('再来一次',{exact:true}).waitFor();
 await page.waitForFunction(()=>view.scene.inspect().phase==='hand');await page.getByText('跳过演出',{exact:true}).click();await page.getByText('好啦',{exact:true}).click();assert.equal(await page.evaluate(()=>jointCalls.filter(x=>x.endsWith('/resolve')).length),1);
 await page.evaluate(()=>{known={...known,tired:true,record_version:12};view.setPet(known);window.photoArchives=0;const previous=api.call;api.call=async(path,method,body)=>{
  if(path.startsWith('/album'))return {items:[],next_cursor:null};if(path==='/photos')return window.photo={id:'photo',state:'pending',kind:'photo',pet:known,payload:{}};
  if(path.startsWith('/photos/photo/')){if(path.endsWith('/prepare'))photo.payload.prepared=true;
   if(path.endsWith('/capture')){window.actualCapture=body.snapshot;photo.payload={prepared:true,captured:true};photo.photo={state:'ready',url:body.snapshot.data_url};}
   if(path.endsWith('/archive')){photoArchives++;photo.state='done';}return {...photo};}return previous(path,method,body);
 };});
 await page.locator('[data-photo=start]').click();await page.getByText('等它看向镜头',{exact:true}).click();await page.getByText('一起留一张',{exact:true}).click();await page.getByAltText('刚刚拍下的照片').waitFor();
 assert.equal(await page.evaluate(()=>actualCapture.record_version),12);assert.equal(await page.evaluate(()=>view.scene.inspect().pose),'low-energy');assert((await page.evaluate(()=>actualCapture.data_url.length))>1000);
 await page.getByText('收进共同事件册',{exact:true}).click();await page.waitForFunction(()=>view.photos.inspect().attempt===null);assert.equal(await page.evaluate(()=>photoArchives),1);await page.getByRole('button',{name:'回房间',exact:true}).first().click();
 await page.evaluate(()=>{known.preferences={touch:{value:'gentle'}};view.setPet(known);const previous=api.call;api.call=async(path,...args)=>path==='/preferences/touch'?{status:'confirmed',value:'gentle',evidence:[{occurred_at:'2026-10-31T12:00:00+08:00',reaction:{type:'lean_towards_hand'}}]}:previous(path,...args);});
 await page.locator('[data-action=profile]').click();await page.getByRole('button',{name:/轻抚.*已了解/}).click();await page.getByText('它喜欢轻柔的抚摸。',{exact:true}).waitFor();assert.equal(await page.locator('li').filter({hasText:'轻抚后靠向你的手'}).count(),1);
 await page.evaluate(()=>{const previous=api.call;api.call=async(path,...args)=>{
  if(path.startsWith('/records')){const day=new URL(path,'http://fixture').searchParams.get('day')||'2026-10-31';return {date:day,today:'2026-10-31',interaction_counts:{touch:1},participants:{player:1},mood_observation:null,snapshots:[],state_changes:[],coverage_until:null,timeline:[{event_id:'source-1',title:'轻轻抚摸',source:'actual_execution',participants:['player'],occurred_at:day+'T12:00:00+08:00'}],summaries:[{body:'已经保存的总结'}]};}
  if(path.startsWith('/events/source-1'))return {event_id:'source-1',title:'轻轻抚摸',source:'actual_execution',participants:['player'],business_date:'2026-10-20',occurred_at:'2026-10-20T12:00:00+08:00',recorded_at:'2026-10-20T12:00:00+08:00',return_context:{surface:'daily',date:'2026-10-20'}};
  return previous(path,...args);};known={...known,record_version:13};view.setPet(known);view.go('home');});
 await page.getByRole('button',{name:'查看我们的回忆',exact:true}).click();await page.getByLabel('记录日期').fill('2026-10-20');await page.locator('[data-event="source-1"]').click();await page.getByText('返回当天记录',{exact:true}).click();assert.equal(await page.getByLabel('记录日期').inputValue(),'2026-10-20');
 await page.getByText('展开阅读',{exact:true}).click();await page.getByText('已经保存的总结',{exact:true}).waitFor();assert.equal(await page.getByText('当天没有状态快照，无法判断全日心情。',{exact:true}).count(),1);
 await page.evaluate(()=>{const previous=api.call;api.call=async(path,...args)=>{
  if(path.startsWith('/album')){const second=path.includes('cursor');return {items:[{event_id:second?'old':'new',title:second?'到家了':'自然长大',source:second?'actual_execution':'rule_settlement',participants:second?['player']:[],business_date:second?'2026-10-01':'2026-10-31'}],next_cursor:second?null:'page-two'};}
  if(path.startsWith('/events/old'))return {event_id:'old',title:'到家了',source:'actual_execution',participants:['player'],business_date:'2026-10-01',historical:{available:true,name:'旧名字',stage:'puppy',image_url:'/static/pet-assets/v4/puppy.webp'},return_context:{surface:'album',date:'2026-10-01'}};
  return previous(path,...args);};known={...known,record_version:13};view.setPet(known);view.go('home');});
 await page.getByRole('button',{name:'查看我们的回忆',exact:true}).click();await page.getByRole('tab',{name:'共同事件册',exact:true}).click();await page.getByText('下一页',{exact:true}).click();await page.getByText('到家了',{exact:true}).click();await page.getByAltText('当时的外观').waitFor();assert((await page.getByAltText('当时的外观').getAttribute('src')).endsWith('/puppy.webp'));
 await page.getByText('返回事件册',{exact:true}).click();assert.equal(await page.locator('[data-event=old]').count(),1);assert.equal(await page.getByText('上一页',{exact:true}).count(),1);
 await page.evaluate(async()=>{await view.unmount();view=await mountPet({root:document.querySelector('main'),api,principalId:1,sharedAvailable:false});});
 const beforePreview=await page.evaluate(()=>jointCalls.length);await page.getByText('玩球',{exact:true}).click();assert(await page.getByRole('button',{name:'和小梦一起',exact:true}).isDisabled());assert.equal(await page.evaluate(()=>jointCalls.length),beforePreview);await page.getByText('玩球',{exact:true}).click();assert.equal(await page.getByText('摸摸',{exact:true}).count(),1);
 await page.evaluate(async()=>{await view.unmount();const previous=api.call;api.call=async(path,...args)=>path==='/birthday'?{event_id:'birthday',date:'2026-10-31',body:'今天是小满的生日纪念日。',note:'这是按估算出生日期记录的游戏内生日纪念。日期到来不代表已经举行庆祝。'}:previous(path,...args);view=await mountPet({root:document.querySelector('main'),api,principalId:1});});
 await page.getByText('今天是小满的生日纪念日。',{exact:true}).waitFor();assert.equal(await page.locator('main').getAttribute('data-route'),'birthday');await page.getByText('回去陪陪它',{exact:true}).click();assert.equal(await page.locator('main').getAttribute('data-route'),'home');
 await page.evaluate(()=>view.unmount());console.log('PASS touch/unknown recovery; feed/refusal; real short play; joint visible hand + retained completion + solo preview');
 await page.evaluate(()=>{
  window.viewPromise=mountPet({root:document.querySelector('main'),principalId:null,api:{call:()=>new Promise(resolve=>{window.finishIntro=resolve;})}});
 });
 await page.getByText('正在打开它的房间…',{exact:true}).waitFor();
 await page.waitForFunction(()=>typeof window.finishIntro==='function');
 await page.evaluate(async()=>{finishIntro({adoption_enabled:false});view=await viewPromise;});
 assert(await page.getByRole('button',{name:'领养暂未开放'}).isDisabled());
 await page.setViewportSize({width:320,height:568});
 await page.evaluate(async()=>{
  await view.unmount();let first=true,lastSnapshot=null,archiving=false;window.archiveWrites=0;
  const owner={...known,stage:'puppy',tired:false,record_version:20,interactions_enabled:true};
  const pending=payload=>({id:'storage-test',request_key:'storage-key',kind:'photo',state:'pending',pet:owner,payload});
  const api={read:async()=>{if(first){first=false;throw Error('offline');}return owner;},call:async(path,method,body)=>{
   if(path==='/intro')return {adoption_enabled:true};
   if(path==='/photos')return pending({});
   if(path.endsWith('/prepare'))return pending({prepared:true});
   if(path.endsWith('/capture')){lastSnapshot=body.snapshot.data_url;return {...pending({prepared:true}),photo:{state:'uploading'}};}
   if(path.endsWith('/archive')){archiveWrites++;archiving=true;throw Error('lost response');}
   if(path==='/photos/storage-test')return archiving?{id:'storage-test',kind:'photo',state:'done',pet:owner}:{...pending({prepared:true,captured:true}),photo:{state:'ready',url:lastSnapshot}};
   if(path==='/album')return {items:[{event_id:'missing',title:'从前的照片',type:'joint_photo',business_date:'2026-11-01',participants:[]}],next_cursor:null};
   if(path.startsWith('/events/missing'))return {event_id:'missing',title:'从前的照片',historical:{available:false,kind:'photo',name:'以前的名字',stage:'puppy'},return_context:{surface:'album'}};
   return null;
  }};
  view=await mountPet({root:document.querySelector('main'),api,principalId:1});
 });
 await page.getByText('暂时没能读取它的近况',{exact:true}).waitFor();await page.getByRole('button',{name:'重新读取'}).click();
 await page.locator('[data-photo=start]').click();await page.locator('[data-photo=prepare]').click();await page.locator('[data-photo=capture]').click();
 await page.getByRole('heading',{name:'照片正在确认'}).waitFor();
 await page.getByRole('button',{name:'查询留影结果'}).click();await page.getByAltText('刚刚拍下的照片').waitFor();
 const caption=await page.locator('[data-photo-preview] .body-copy').boundingBox(),footer=await page.locator('.page-footer').boundingBox();
 assert(caption.y+caption.height<=footer.y,'the photo caption fits above both actions on a 320px phone');
 await page.locator('[data-photo=archive]').click();await page.getByRole('button',{name:'查询留影结果'}).waitFor();
 assert.equal(await page.locator('.photo-corners').isVisible(),false);
 await page.locator('[data-photo=recover]').click();await page.getByRole('heading',{name:'共同事件册',exact:true}).waitFor();
 assert.equal(await page.evaluate(()=>archiveWrites),1,'recovering a lost archive response never resubmits the archive');
 await page.getByRole('button',{name:'从前的照片',exact:true}).click();await page.getByText('当时的外观资源暂不可用。',{exact:true}).waitFor();
 assert.equal(await page.locator('.record-event img:not(.pet-icon)').count(),0);
 await page.getByRole('button',{name:'返回事件册'}).click();await page.evaluate(()=>view.unmount());
 console.log('PASS loading, closed adoption, retry, photo storage and lost-receipt recovery, compact photo review and unavailable historical art');
})().catch(e=>{console.error(e);process.exitCode=1;}).finally(async()=>{await browser?.close();server?.close();});
