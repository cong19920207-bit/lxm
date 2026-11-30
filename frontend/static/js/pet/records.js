import {escape,icon,photoPrint,stages} from './views.js';
const stamp=value=>value?new Date(value).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'}):'无记录';
const source=f=>f.source==='rule_settlement'?'规则来源':f.source==='admin_correction'?'后台更正':(f.participants||[]).map(x=>({player:'你',xiaomeng:'小梦'}[x]||x)).join('和')||'系统';
export function mountRecords(view,{root,api}){
 const scope=view.scope,panel=document.createElement('section');panel.className='pet-records';root.append(panel);scope.own(()=>panel.remove());
 let selectedDate=null,data=null,event=null,error=null,loading=false,epoch=0,albumData=null,albumCursor=null,albumStack=[],recordVersion=view.pet?.record_version;
 const button=(text,action,attrs='')=>`<button type="button" class="text-button" data-record="${action}" ${attrs}>${text}</button>`;
 const tabs=()=>'<div class="tabs" role="tablist"><button role="tab" data-record="tab-daily" aria-selected="'+(view.route==='records')+'">每日记录</button><button role="tab" data-record="tab-album" aria-selected="'+(view.route==='album')+'">共同事件册</button></div>';
 const toolbar=()=>`<h2 class="title">${view.route==='album'?'共同事件册':'每日记录'}</h2>${tabs()}`;
 const homeRow=()=>`<button type="button" class="row-link" data-record="home"><span>回房间</span>${icon('right')}</button>`;
 const kindLabels={adopted:'领养',joint_ball:'共同陪玩',joint_photo:'共同留影',natural_growth:'自然成长',birthday:'生日纪念'};
 function render(){
  if(!scope.active)return;
  if(view.pet?.record_version!==recordVersion){recordVersion=view.pet?.record_version;epoch++;data=null;albumData=null;albumCursor=null;albumStack=[];loading=false;}
  const host=root.querySelector('[data-records-slot]');if(host&&panel.parentElement!==host)host.append(panel);panel.hidden=!host;
  if(view.route==='event'&&event){
   const h=event.historical,heading=h?.name?escape(h.name)+' · 当时的名字':'这条回忆';
   const details=`<section class="paper"><h3>${heading}</h3>${h?.stage?`<p>当时的阶段 · ${escape(stages[h.stage] || '阶段未记录')}</p>`:''}<p>参与者　${escape(source(event))}</p><p>业务日期　${escape(event.business_date)}</p></section>`;
   let photo='';
   if(h?.available && h.image_url)photo=h.kind==='photo'?photoPrint(h.image_url,{alt:'当时的外观',name:h.name,stage:h.stage,date:h.captured_at || event.business_date}):`<div class="pet-portrait"><img alt="当时的外观" src="${escape(h.image_url)}"></div>`;
   else if(h)photo='<p class="paper">当时的外观资源暂不可用。</p>';
   const times=`<section class="paper"><h3>事件时间</h3><p>发生　${escape(stamp(event.occurred_at))}</p><p>记录　${escape(stamp(event.recorded_at))}</p></section>`;
   panel.innerHTML=`<article class="record-event" data-source-event="${escape(event.event_id)}"><h2 class="title">${escape(event.title)}</h2>${event.result?.display_body?`<p>${escape(event.result.display_body)}</p>`:''}${details}${photo}${times}</article>`;
   const back=button(event.return_context.surface==='album'?'返回事件册':'返回当天记录','back');
   const footer=root.querySelector('[data-record-footer]');if(footer)footer.innerHTML=back;else panel.insertAdjacentHTML('beforeend',back);
   return;
  }
  if(view.route==='album'){
   panel.innerHTML=toolbar()+'<p class="subtle">按时间倒序，留下值得记住的日常。</p>';
   if(loading){panel.innerHTML+='<p role="status">正在读取…</p>';return;}
   if(error){panel.innerHTML+='<p role="alert">事件册暂时没能读取。</p>'+button('重新读取','album-retry')+homeRow();return;}
   if(!albumData){void loadAlbum();return;}
   const cards=albumData.items.map(f=>{
    const h=f.historical,label=kindLabels[f.type]||'共同经历';
    const photo=h?.available&&h.kind==='photo'&&h.image_url?photoPrint(h.image_url,{alt:'这一刻的留影',name:h.name,stage:h.stage,date:h.captured_at || f.business_date}):'';
    return `<article class="memory-card" data-source-event="${escape(f.event_id)}">${photo}<button type="button" class="record-detail" data-event="${escape(f.event_id)}" aria-label="${escape(f.title)}"><span>${escape(f.title)}</span><small>${escape(label)}</small>${icon('right')}</button><p class="small">${escape(f.business_date)} · ${escape(source(f))}${h?.name?' · '+escape(h.name)+'（当时的名字）':''}</p></article>`;
   }).join('');
   const pages=(albumStack.length?button('上一页','album-prev'):'')+(albumData.next_cursor?button('下一页','album-next'):'');
   panel.innerHTML+=(cards||'<p class="paper">还没有收录的经历。</p>')+(pages?'<div class="record-pagination">'+pages+'</div>':'')+homeRow();
   return;
  }
  if(view.route!=='records'){panel.innerHTML='';return;}
  const date=selectedDate||data?.date||'',dayLabel=date?new Date(date+'T12:00:00+08:00').toLocaleDateString('zh-CN',{year:'numeric',month:'long',day:'numeric',timeZone:'Asia/Shanghai'}):'记录日期';
  panel.innerHTML=toolbar()+'<div class="date-row">'+button(icon('back'),'previous-day','aria-label="上一日"')+'<label>'+icon('calendar')+'<span aria-hidden="true">'+escape(dayLabel)+'</span><input type="date" aria-label="记录日期" value="'+escape(date)+'" '+(data?'max="'+escape(data.today)+'"':'')+'></label>'+button(icon('right'),'next-day','aria-label="下一日" '+(selectedDate&&data?.today&&selectedDate>=data.today?'disabled':''))+'</div>';
  if(loading){panel.innerHTML+='<p>正在读取这一天的记录…</p>';return;}
  if(error){panel.innerHTML+='<p role="alert">这一天的记录暂时没能读取。</p>'+button('重新读取','retry');return;}
  if(!data){void load();return;}
  const labels={touch:'抚摸',feed:'进食',play:'陪玩',joint_ball:'共同玩球',joint_photo:'共同留影'};
  panel.innerHTML+='<section class="paper"><h2>这一天的事实</h2><p>'+escape(Object.entries(data.interaction_counts).map(([key,n])=>(labels[key]||key)+' '+n+' 次').join(' · ')||'没有已记录的互动')+'</p><p>'+escape(Object.entries(data.participants).map(([key,n])=>({player:'你',xiaomeng:'小梦',joint:'你和小梦'}[key]||key)+'参与 '+n+' 次').join(' · ')||'没有实际参与记录')+'</p></section>';
  let observation='<section class="paper"><h3>状态观察</h3><p>'+(data.mood_observation?'已有 '+data.snapshots.length+' 次状态记录；仅说明记录时的情况。':'当天没有状态快照，无法判断全日心情。')+'</p><p class="subtle">事实覆盖到：'+escape(stamp(data.coverage_until))+'</p>';
  const valueLabels={satiety:'饱腹',energy:'精力',mood:'心情'};
  for(const change of data.state_changes||[])observation+='<p>'+escape(Object.keys(valueLabels).filter(k=>change.before[k]!==change.after[k]).map(k=>valueLabels[k]+' '+Math.round(change.before[k])+' → '+Math.round(change.after[k])).join('，'))+'</p>';
  panel.innerHTML+=observation+'</section>';
  panel.innerHTML+='<section class="record-timeline"><h3 class="section-label">时间线</h3><ol class="timeline">'+data.timeline.map(f=>`<li class="timeline-item" data-source-event="${escape(f.event_id)}"><button type="button" class="record-detail" data-event="${escape(f.event_id)}" aria-label="${escape(f.title)}"><span>${escape(f.title)}</span><small>${escape(source(f))}</small>${icon('right')}</button><p class="small">${escape(stamp(f.occurred_at))}</p></li>`).join('')+'</ol></section>';
  panel.innerHTML+='<section class="paper daily-summary"><h3>已保存的总结</h3>'+(data.summaries.length?data.summaries.map(t=>'<details><summary>展开阅读</summary><p>'+escape(t.body)+'</p>'+(t.source_photo_cleared?'<p class="subtle">来源照片已清理，原文保留。</p>':'')+'</details>').join(''):'<p>这一天没有已保存的总结，已有事实仍可查看。</p>')+'</section>';
  panel.innerHTML+=homeRow();
 }
 async function load(){const ticket=++epoch;loading=true;error=null;render();try{const result=await api.call('/records'+(selectedDate?'?day='+encodeURIComponent(selectedDate):''));if(!scope.active||ticket!==epoch)return;data=result;selectedDate=result.date;}catch(e){if(ticket===epoch)error=e;}finally{if(scope.active&&ticket===epoch){loading=false;render();}}}
 async function loadAlbum(){const ticket=++epoch;loading=true;error=null;render();try{const result=await api.call('/album'+(albumCursor?'?cursor='+encodeURIComponent(albumCursor):''));if(!result||!Array.isArray(result.items))throw Error('album_unavailable');if(scope.active&&ticket===epoch)albumData=result;}catch(e){if(ticket===epoch)error=e;}finally{if(scope.active&&ticket===epoch){loading=false;render();}}}
 scope.listen(panel,'change',e=>{if(e.target.matches('input[type=date]')){selectedDate=e.target.value;data=null;void load();}});
 scope.listen(root,'click',async e=>{
  const id=e.target.closest('[data-event]')?.dataset.event;
  if(id){const originRoute=view.route,origin=originRoute==='album'?'album':'daily',originDate=origin==='album'?albumData.items.find(f=>f.event_id===id).business_date:selectedDate,ticket=++epoch;try{const result=await api.call('/events/'+encodeURIComponent(id)+'?origin='+origin+'&origin_date='+encodeURIComponent(originDate));if(scope.active&&ticket===epoch&&view.route===originRoute){event=result;view.go('event');}}catch(_){view.notify('暂时没能读取这条记录。');}return;}
  const action=e.target.closest('[data-record]')?.dataset.record;if(action==='tab-daily'||action==='tab-album'){const target=action==='tab-album'?'album':'records';if(view.route!==target){epoch++;loading=false;error=null;view.go(target);}return;}if(action==='previous-day'||action==='next-day'){const base=selectedDate||data?.date;if(base){const date=new Date(base+'T12:00:00+08:00');date.setUTCDate(date.getUTCDate()+(action==='previous-day'?-1:1));const next=date.toISOString().slice(0,10);if(next<=(data?.today||base)){selectedDate=next;data=null;void load();}}return;}if(action==='home')view.go('home');if(action==='retry')void load();
  if(action==='back'){if(event.return_context.surface==='album')view.go('album');else{selectedDate=event.return_context.date;view.go('records');}}
  if(action==='album-retry')void loadAlbum();
  if(action==='album-next'){albumStack.push(albumCursor);albumCursor=albumData.next_cursor;albumData=null;void loadAlbum();}
  if(action==='album-prev'){albumCursor=albumStack.pop()??null;albumData=null;void loadAlbum();}
 });
 scope.listen(root,'pet:completed',()=>{epoch++;data=null;albumData=null;albumCursor=null;albumStack=[];loading=false;render();});
 scope.listen(root,'pet:render',render);render();return {reload:load,inspect:()=>({selectedDate,event,data})};
}
