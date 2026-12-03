// M7 双本机网关与项目草稿 OSS 的只读联验，只在专用合成用户测试服务使用。
const fs=require('node:fs'), {randomUUID,createHash}=require('node:crypto');
const {launch,visit,login,setup,modes,tokens,assert}=require('./daily_star_browser.cjs');
const api=process.env.STAR_FIXTURE_API;
if(api!=='http://127.0.0.1:52839')throw Error('请指定隔离星语网关测试服务');
const admin={Authorization:'Bearer '+JSON.parse(fs.readFileSync(process.env.STAR_ADMIN_TOKENS)).ops_admin};
const pack='lxm-night-v1';
const art=JSON.parse(fs.readFileSync('backend/constants/daily_star_tarot/artwork/'+pack+'/assets.json')).cards;
async function run(browser){
 const group=await browser.newContext(),client=group.request,opened=[];
 const roles=tokens(),report={cases:[],fault:'shared_sky_failed_without_reviewed_fallback'};
 const read=async(path,headers)=>{const r=await client.get(path,{headers});assert(r.ok(),String(r.status())+' '+path);const j=await r.json();assert.equal(j.code,0,j.message);return j.data;};
 const db='/api/admin/daily-star/decks';
 const getDeck=v=>read(api+db+'/'+v,admin);
 const act=async(v,verb,expected,value={},target=v)=>{
   const r=await client.post(api+db+'/'+v+'/'+verb,{headers:admin,data:{operation_id:randomUUID(),expected,target,value,reason:'content_review',confirmed:true}});
   const j=await r.json();assert.equal(j.code,0,j.message+' '+verb);return j.data;
 };
 const free=new Set(Object.keys(roles).map(Number).filter(uid=>uid>=33));
 async function account(mode,url){
   for(const uid of free){free.delete(uid);const headers={Authorization:'Bearer '+roles[uid]};
     if((await read(url+'/api/daily-star/me/tarot',headers)).state==='undrawn'){
       const t=await setup(browser,uid);opened.push(t.context);t.page.setDefaultTimeout(20000);
       return {...t,uid,headers,mode,url};
     }}
   throw Error('缺少未抽取的隔离测试账号');
 }
 const today=t=>read(t.url+'/api/daily-star/me/tarot',t.headers);
 const history=(t,id)=>read(t.url+'/api/daily-star/me/tarot/history/'+id,t.headers);
 const drawClick=async t=>{await t.page.getByRole('button',{name:'抽取今日卡牌'}).click();await t.page.getByRole('region',{name:'牌面解读'}).waitFor();return today(t);};
 const assetVisible=page=>page.waitForFunction(()=>[...document.querySelectorAll('.star-art img')].some(im=>im.naturalWidth===512 && im.naturalHeight===768),null,{timeout:30000});
 try{
   const existing=await read(api+db,admin);
   let firstVersion=pack;
   if(!existing.some(d=>d.version===pack))await act(pack,'create',null);
   else if((await getDeck(pack)).state!=='draft'){firstVersion='m7-first-'+Date.now();await act(firstVersion,'create',(await getDeck(pack)).revision,{from:pack});}
   let d=await getDeck(firstVersion);
   await act(firstVersion,'review',d.revision,{card:'all'});d=await getDeck(firstVersion);assert.equal(d.problems.length,0);
   const firstRelease=await act(firstVersion,'publish',d.revision,{active_version:d.active_version});
   const grid=modes(),a=await account(...grid[0]);
   const back=await client.get(a.url+(await today(a)).card_back);
   assert.equal(back.status(),200);
   assert.equal(createHash('sha256').update(await back.body()).digest('hex'),art.back.sha256);
   await visit(a.page,a.mode,a.url,'xingyu.html');
   const sign=a.page.getByRole('button',{name:'摩羯座',exact:true});
   if(!await sign.count())await a.page.getByRole('button',{name:'选择我的星座'}).click();
   await sign.click();await a.page.getByText('今天的星语还在准备中',{exact:true}).waitFor();
   const failed=(await read(api+'/api/admin/daily-star/runs/tasks?day=2026-11-29&sign=capricorn',admin)).find(t=>t.error==='calculation');assert(failed);
   const generatedLabel=page=>page.getByText('AI 生成插画',{exact:true});
   const homeArtVisible=page=>page.waitForFunction(()=>document.querySelector('.star-mini')?.naturalWidth===512);
   await homeArtVisible(a.page);
   assert.equal(await generatedLabel(a.page).count(),0);
   await a.page.getByRole('button',{name:'查看今日塔罗'}).click();await assetVisible(a.page);
   assert.equal(await generatedLabel(a.page).count(),0);
   const one=await drawClick(a);await assetVisible(a.page);assert.equal(one.deck_version,firstVersion);
   assert.equal(await generatedLabel(a.page).count(),0);
   await visit(a.page,a.mode,a.url,'xingyu.html?view=tarot');await assetVisible(a.page);
   await a.page.getByRole('region',{name:'牌面解读'}).waitFor();
   assert.equal(await generatedLabel(a.page).count(),0);
   let failedImage=false;
   await a.page.route('**'+one.image,route=>{failedImage=true;return route.abort();},{times:1});
   await visit(a.page,a.mode,a.url,'xingyu.html?view=tarot-record&id='+one.id);
   await a.page.getByText('卡面暂时加载失败',{exact:true}).waitFor();assert(failedImage);
   await a.page.getByRole('button',{name:'重试图片'}).click();await assetVisible(a.page);assert.equal((await today(a)).id,one.id);
   assert.equal(await generatedLabel(a.page).count(),0);
   await visit(a.page,a.mode,a.url,'xingyu.html');
   await homeArtVisible(a.page);
   assert.equal(await generatedLabel(a.page).count(),0);
   await a.page.getByRole('button',{name:'进入心愿簿'}).click();
   await a.page.getByRole('button',{name:'投递一个新心愿'}).click();await a.page.getByLabel('心愿内容').fill('隔离验收·留十分钟画一幅画');
   await a.page.getByRole('button',{name:'确认投递'}).click();await a.page.getByText('测试数据·愿你有好心情',{exact:true}).waitFor();
   const wishes=await read(a.url+'/api/daily-star/me/wishes',a.headers);assert(wishes.list.length===1);
   report.cases.push({case:'T06',mode:a.mode,day:'2026-11-29',sky_task:failed.id,draw_id:one.id,wish_id:wishes.list[0].id});
   const v2='m7-night-'+Date.now();d=await getDeck(firstVersion);await act(v2,'create',d.revision,{from:firstVersion});
   const cloned=await getDeck(v2);assert.equal(cloned.problems.length,0);
   const secondRelease=await act(v2,'publish',cloned.revision,{active_version:firstVersion});
   let b,two;
   do{b=await account(...grid[1]);await visit(b.page,b.mode,b.url,'xingyu.html?view=tarot');two=await drawClick(b);}while(two.asset_version===one.asset_version);
   await assetVisible(b.page);assert.equal(two.deck_version,v2);
   await act(v2,'withdraw',(await getDeck(v2)).revision,{card:two.card_id,part:'asset'});
   await visit(b.page,b.mode,b.url,'xingyu.html?view=tarot-record&id='+two.id);await b.page.getByText('这一张牌暂不可用',{exact:true}).waitFor();
   await visit(a.page,a.mode,a.url,'xingyu.html?view=tarot-record&id='+one.id);await assetVisible(a.page);
   assert.equal((await history(a,one.id)).available,true);assert.equal((await history(b,two.id)).available,false);
   assert.equal((await today(a)).id,one.id);assert.equal((await today(b)).id,two.id);
   const fresh=await account(...grid[1]);assert.equal((await today(fresh)).can_draw,false);
   const old=await client.get(a.url+one.image);assert.equal(old.status(),200);assert.equal(old.headers()['content-type'],'image/webp');
   const decoded=await old.body();
   assert.equal(createHash('sha256').update(decoded).digest('hex'),art[one.card_id].sha256);
   assert(decoded.includes(Buffer.from('"ContentPropagator":"LXM"')));
   assert.equal((await client.get(b.url+two.image)).status(),404);
   report.cases.push({case:'T07',modes:grid.map(x=>x[0]),release_ids:[firstRelease.operation_id,secondRelease.operation_id],
     draw_ids:[one.id,two.id],asset_versions:[one.asset_version,two.asset_version],unaffected_http:200,withdrawn_http:404,
     original_size:[512,768],new_draw_allowed:false,generated_label_on_home_back_and_history:false,generated_label_on_today_result:false,network_retry_restored_original:true,
     embedded_ai_source_received:true,back_sha256:art.back.sha256});
   for(const [owner,other] of [[a,b],[b,a]]){
     const prefix=owner.url+'/api/daily-star/me/';
     const before=await read(prefix+'cleanup',owner.headers);
     const note='隔离验收·'+owner.mode+'·留一页绘画笔记';
     const created=await client.post(prefix+'wishes',{headers:owner.headers,
       data:{account_id:owner.uid,generation:before.generation,request_id:randomUUID(),body:note}});
     const id=(await created.json()).data.wish.id;
     const deepLink='xingyu.html?view=wish&id='+id;
     await visit(owner.page,owner.mode,owner.url,deepLink);
     await owner.page.getByText(note,{exact:true}).waitFor();
     await login(owner.page,null);
     await visit(owner.page,owner.mode,owner.url,deepLink);
     await owner.page.getByRole('button',{name:'登录查看我的心愿'}).waitFor();
     assert.equal(await owner.page.getByText(note,{exact:true}).count(),0);
     const endpoint=prefix+'wishes/'+id;
     assert.equal((await client.get(endpoint)).status(),401);
     assert.equal((await (await client.get(endpoint,{headers:other.headers})).json()).code,10902);
     await login(owner.page,roles[owner.uid]);
     await visit(owner.page,owner.mode,owner.url,deepLink);
     await owner.page.getByText(note,{exact:true}).waitFor();
     await visit(owner.page,owner.mode,owner.url,'settings.html');
     await owner.page.getByRole('button',{name:'清理每日星语数据'}).click();
     await owner.page.getByRole('button',{name:'继续清理'}).click();
     await owner.page.getByRole('button',{name:'确认清理',exact:true}).click();
     await owner.page.getByText('每日星语数据已清理',{exact:true}).waitFor();
     const after=await read(prefix+'cleanup',owner.headers);
     assert.equal(after.generation,before.generation+1);
     assert.equal((await (await client.get(endpoint,{headers:owner.headers})).json()).code,10902);
     report.cases.push({case:'T02',mode:owner.mode,relogin_restored:true,anonymous_http:401,
       other_account_code:10902,after_cleanup_code:10902,generation_increment:1});
   }
   if(process.env.STAR_M7_EVIDENCE)fs.writeFileSync(process.env.STAR_M7_EVIDENCE,JSON.stringify(report,null,2)+'\n');
   console.log('双 Nginx、MySQL、真实 OSS 图像、两个抽取 ID、天象失败仍可投愿与撤回回归通过');
 }finally{for(const context of opened)await context.close();await group.close();}
}
(async()=>{const browser=await launch();try{await run(browser);}finally{await browser.close();}})().catch(e=>{console.error(e);process.exitCode=1;});
