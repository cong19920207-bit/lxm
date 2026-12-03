const escape=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

function watchRoomButtons(root, scope, deferWelcome) {
 const pressed = new Set();
 let activation, resolveActivation;
 function start(event) {
  if (!event.target.closest?.('button')) return;
  if (event.type === 'keydown' && event.key !== 'Enter' && event.key !== ' ') return;
  deferWelcome();
  if (event.type !== 'click') {
   pressed.add(event.pointerId ?? event.key);
   if (!activation) activation = new Promise(resolve => { resolveActivation = resolve; });
  }
 }
 function finish() {
  if (pressed.size) return;
  resolveActivation?.();
  activation = resolveActivation = null;
 }
 function release(event) {
  // Settle after the control's click, or on the next task if the release produced no click.
  if (pressed.delete(event.pointerId ?? event.key) && !pressed.size) scope.timeout(finish, 0);
 }
 function cancel() { pressed.clear(); finish(); }
 const stops = [
  scope.listen(root,'pointerdown',start,true), scope.listen(root,'keydown',start,true),
  scope.listen(root,'click',start,true), scope.listen(root,'click',finish),
  scope.listen(window,'pointerup',release,true), scope.listen(window,'pointercancel',release,true),
  scope.listen(window,'keyup',release,true), scope.listen(window,'blur',cancel), scope.own(cancel),
 ];
 return {whenReleased:() => activation, stop() { for (const stop of stops) stop(); }};
}

/** The old interval is readable before qualification; opening prose never sends a model request. */
export async function mountReturn(view,{root,api,principalId}){
 const scope=view.scope,panel=document.createElement('section');panel.className='pet-return';root.append(panel);scope.own(()=>panel.remove());
 let data=null,reviewOrigin='home',dismissed=false,busy=false,epoch=0;
 let canWelcome=view.route==='home';
 const buttons=principalId&&view.pet&&api.call ? watchRoomButtons(root,scope,()=>{canWelcome=false;}) : null;
 function render(){
  if(!scope.active)return;
  const host=root.querySelector('[data-return-slot]');if(host&&panel.parentElement!==host)host.append(panel);panel.hidden=!host;
  if(!data||!['home','return','return-review'].includes(view.route)){panel.innerHTML='';return;}
  const read='<button type="button" class="primary" data-return="read">看看这段时间</button>';
  if(view.route==='home'){panel.innerHTML='<button type="button" class="quiet return-review-link" data-return="read">看看这段时间</button>';return;}
  const expanded=view.route==='return-review';
  const intro=!dismissed&&(view.route==='return'||reviewOrigin==='return');
  const highlights=data.highlights?.length?'<article aria-label="这段时间的近况"><h3>这段时间的近况</h3><ul>'+data.highlights.map(f=>'<li data-source-event="'+escape(f.event_id)+'">'+escape(f.title)+(f.source==='rule_settlement'?' · 规则记录':'')+'</li>').join('')+'</ul></article>':'';
  const past=expanded?'<article aria-label="离开期间"><h3>离开期间</h3><p>'+escape(data.past_body)+'</p></article>':'';
  const current=expanded&&data.current_body?'<article aria-label="本次回来后的互动"><h3>本次回来后的互动</h3><p>'+escape(data.current_body)+'</p></article>':'';
  const control=expanded?'<button type="button" class="primary" data-return="close">收起回顾</button>':read;
  panel.innerHTML='<section class="room-sheet">'+(intro&&!expanded?'<h2>'+escape(data.welcome)+'</h2>':'')+highlights+past+current+control+(intro?'<button type="button" class="quiet" data-return="home">回到日常</button>':'')+'</section>';

 }
 async function refresh(){
  if(!data||busy||!scope.active)return;busy=true;const ticket=epoch;
  let result;
  try{result=await api.call('/returns/'+data.id);}catch{return;}finally{busy=false;}
  if(!result||!scope.active||ticket!==epoch)return;
  data={...data,...result,show_intro:data.show_intro};
  await buttons.whenReleased();
  if(scope.active&&ticket===epoch)render();
 }
 scope.listen(panel,'click',event=>{const action=event.target.closest('[data-return]')?.dataset.return;
  if(action==='read'){reviewOrigin=view.route;view.go('return-review');void refresh();}
  if(action==='close')view.go(reviewOrigin);
  if(action==='home'){dismissed=true;view.go('home');}
 });
 scope.listen(root,'pet:render',()=>{
  epoch++;
  if(view.route!=='home')canWelcome=false;
  render();
 });
 scope.listen(root,'pet:completed',()=>void refresh());scope.listen(root,'pet:active',()=>{if(!data?.confirmed)void refresh();});
 scope.interval(()=>{if(view.route==='return-review'&&data?.pending&&!document.hidden)void refresh();},2000);
 if(buttons){
  const stopWatchingTouch = scope.listen(root, 'pet:touch-start', () => { canWelcome = false; });
  try{
   const result=await api.call('/returns/entry','POST',{});
   if(result)await buttons.whenReleased();
   if(scope.active&&result?.id&&result?.absence_id&&result.coverage_end){
    data=result;
    if(canWelcome){
     if(result.pet&&result.pet.record_version>=view.pet.record_version)view.setPet(result.pet);
     if(result.show_intro){view.go('return');void view.scene.play('welcome');}
    }
   }
  }catch(_){}finally{
   stopWatchingTouch();
   if(!data)buttons.stop();
  }
 }
 render();return {refresh,inspect:()=>({data,expanded:view.route==='return-review',dismissed})};
}
