/* Approved presentation only. Business facts and completion stay in the controllers. */
export const escape=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
export const stages={puppy:'幼犬',growing:'成长期',adult:'成年'};
export const asset=stage=>'/static/pet-assets/v4/'+({growing:'juvenile'}[stage]||stage)+'.webp';
export const button=(text,action,style='primary',extra='')=>`<button type="button" class="${style}" data-action="${action}" ${extra}>${text}</button>`;
const icon=k=>'<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.5">'+({home:'<path d="m3 10 9-7 9 7v11h-7v-7h-4v7H3Z"/>',memory:'<rect x="4" y="3" width="17" height="18" rx="3"/><path d="M8 3v18M12 8h5M12 12h5"/>',profile:'<rect x="5" y="3" width="14" height="18" rx="3"/><circle cx="12" cy="9" r="2"/><path d="M8 17c0-5 8-5 8 0"/>'}[k]||'')+'</svg>';
const renderPortrait=(stage='puppy',klass='',uri=asset(stage))=>`<div class="pet-portrait ${klass}"><img src="${escape(uri)}" alt="同一只小狗的${stages[stage]||'幼犬'}形象"></div>`;
const header=(title,back='home')=>`<header class="page-header">${button('‹ 返回',back,'back','aria-label="返回"')}<h1>${title}</h1><span style="width:44px"></span></header>`;
const page=(title,content,footer='',back='home',klass='')=>`<section class="page ${klass}">${header(title,back)}<div class="page-content">${content}</div>${footer?`<footer class="page-footer">${footer}</footer>`:''}</section>`;
const actionIcons={
 touch:'<path d="M8 13V5.5a1.5 1.5 0 0 1 3 0V11"/><path d="M11 10.5V4a1.5 1.5 0 0 1 3 0v7"/><path d="M14 10.5V5.5a1.5 1.5 0 0 1 3 0V12"/><path d="M17 11a1.5 1.5 0 0 1 3 0v4a6 6 0 0 1-6 6h-1.5a6 6 0 0 1-4.8-2.4L4.5 14.6a1.5 1.5 0 0 1 2.3-1.9L8 14"/>',
 feed:'<path d="M3 12h18a9 7 0 0 1-18 0Z"/><path d="M8 8.5c0-1.4 1.2-1.8 1.2-3.2M12 8.5c0-1.4 1.2-1.8 1.2-3.2M16 8.5c0-1.4 1.2-1.8 1.2-3.2"/>',
 play:'<circle cx="12" cy="12" r="8.5"/><path d="M6 6c3.2 3.2 3.2 8.8 0 12M18 6c-3.2 3.2-3.2 8.8 0 12"/>',
 photo:'<path d="M4 8.5h3.2L9 6h6l1.8 2.5H20v10.5H4Z"/><circle cx="12" cy="13.5" r="3.2"/>'};
/* 房间底部动作按钮：不可用时用 aria-disabled 保留点击，由控制器提示原因，避免手机上灰掉无解释 */
export function dockAction({label,icon:key,attr,note='',main=false,reason=null}){
 return `<button type="button" class="dock-action${main?' is-main':''}" ${attr}${reason?` aria-disabled="true" data-reason="${escape(reason)}"`:''}><span class="dock-icon"><svg viewBox="0 0 24 24" aria-hidden="true">${actionIcons[key]||''}</svg></span><span class="dock-label">${escape(label)}</span>${note?`<span class="dock-note">${escape(note)}</span>`:''}</button>`;
}
function roomHeader(p){
 const stage=p?.stage||'puppy',avatar=p?.appearance?.resources?.[stage==='growing'?'juvenile':stage]||asset(stage),name=escape(p?.name||'小狗');
 return `<header class="page-header room-header"><div class="room-navbar">${button(icon('home'),'exit','room-icon room-home-link','aria-label="返回 LXM 主页"')}<button type="button" class="room-identity" data-action="profile" aria-label="查看${name}的档案"><img src="${escape(avatar)}" alt=""><span class="room-pet-info"><span class="room-pet-name">${name}</span><small>${stages[stage]||'幼犬'} · 一起生活 ${p?.life_days||1} 天 ›</small></span></button>${button(icon('memory'),'records','room-icon room-memory','aria-label="查看我们的回忆"')}</div></header>`;
}
function room(p,content='',footer='',klass=''){return `<section class="page room-page ${klass}">${roomHeader(p)}${content}<div class="room-bottom">${footer}</div></section>`;}
const meterValue=value=>Math.max(0,Math.min(100,Math.round(Number(value)||0)));
export function renderPetView({route,pet:p,draft,principalId,preferenceDetail,intro,renameDraft,renamePending}){
 const n=escape(p?.name||'小狗'),stage=p?.stage||'puppy',portrait=(s,klass='')=>renderPortrait(s,klass,p?.appearance?.resources?.[s==='growing'?'juvenile':s]||asset(s));
 if(route==='loading')return page('一起养宠',`
  <div class="empty-state" role="status">
   <span class="lxm-loading-character" aria-hidden="true"></span>
   <span class="lxm-loading-caption">正在打开它的房间<span class="lxm-loading-dots" aria-hidden="true">...</span></span>
  </div>`,'','exit');
 if(route==='intro')return `<section class="page intro-page"><div class="page-content"><p class="eyebrow">A LITTLE LIFE, TOGETHER</p><h1 class="title serif">给它一个名字，<br>也给生活添一点牵挂。</h1><button type="button" class="pet-portrait intro-portrait intro-dog" data-action="intro-touch" aria-label="和小狗打个招呼"><span class="intro-pose"><img class="intro-open" src="${asset('puppy')}" alt="同一只幼犬"><img class="intro-blink" src="${asset('blink')}" alt=""></span></button><p class="intro-hint">轻轻点它一下，打个招呼。</p><p class="body-copy">这是一只还很小的狗。<br>以后，你和小梦一起陪它慢慢长大。</p></div><footer class="page-footer">${button(intro?.adoption_enabled===false?'领养暂未开放':principalId?'认识它，准备接回家':'登录后，接它回家','begin','primary',intro?.adoption_enabled===false?'disabled':'')}<p class="subtle">一只小狗，一段慢慢变熟悉的日常。</p>${button('LXM 主页','exit','text-button')}</footer></section>`;
 if(route==='form')return page('接它回家','<p class="eyebrow">先从一个名字开始</p><h2 class="title serif">以后，就这样叫它。</h2><p class="body-copy">它大约出生 30 天，还是一只小小的幼犬。<br>给它起个名字，一起接它回家吧。</p><div class="paper adoption-age"><span>约 30 天</span><h2>刚刚开始认识这个世界</h2><p>我们会从领养这天记下它的大致年龄，陪它自然长大。</p></div><label class="form-field"><span>它的名字</span><input name="pet-name" aria-label="它的名字" maxlength="12" placeholder="比如，糯米" value="'+escape(draft)+'" autocomplete="off"></label><p class="subtle">名字以后也可以再改。</p>',button('下一步，核对信息','review'),'intro');
 if(route==='review')return page('确认领养',portrait('puppy')+'<h2 class="title serif" style="text-align:center">'+escape(draft)+'，我们回家吧。</h2><div class="paper"><dl class="detail-list"><dt>名字</dt><dd>'+escape(draft)+'</dd><dt>大致年龄</dt><dd>约 30 天 · 幼犬</dd></dl></div><div class="paper"><h2>你不在的时候，小梦也会照顾它</h2><p>领养后，小梦会按规则进行有限的基础照顾。关闭页面、退出登录，也不会单独暂停这项照顾。</p><p class="small">自然成长会继续；没有实际发生的照顾不会写进回忆。</p></div><label class="check-row"><input type="checkbox" name="acknowledged"><span>我已了解领养后默认启用的有限共同照顾安排。</span></label>',button('确认领养，接它回家','confirm'),'form');
 if(route==='unknown')return page('正在确认它是否到家','<div class="empty-state"><h2>正在确认它是否到家</h2><p>请先查询领养结果，不会重复领养。</p></div>',button('查询领养结果','recover'),'review');
 if(route==='success')return room(p,'','<div class="return-note"><p class="eyebrow">从今天起，一起生活</p><h2 class="serif">'+n+'，到家啦。</h2><p>小梦已经给它留好了位置。先让它熟悉一下你的手吧。</p></div>'+button('轻轻摸摸它','first-touch')+button('先看看它的房间','skip','text-button')+'<div data-interaction-slot></div>');
 if(route==='home'){
  const v=p?.values||{},labels=p?.state_labels||{};
  const meter=(key,name,fallback)=>`<span class="state-meter" role="img" aria-label="${name}：${escape(labels[key]||fallback)}"><span aria-hidden="true">${name}</span><i aria-hidden="true" style="--v:${meterValue(v[key])}%"></i></span>`;
  const meters=`<div class="state-meters">${meter('satiety','饱腹',v.satiety>=85?'吃饱了':'肚子舒服')}${meter('energy','精力',p?.tired?'有点困了':'精力充足')}${meter('mood','心情',v.mood>=60?'心情轻松':'平稳地待着')}</div><div class="scene-retry" data-scene-retry hidden>${button('重新加载画面','reload-assets','secondary')}</div>`;
  const status=p?.interactions_enabled===false?'房间正在维护，暂时不能互动。':p?.availability?.touch?.reason==='pet_busy'?'它正在另一端互动，请稍后再来。':'';
  const hub=`<section class="interaction-hub pet-dock" aria-label="陪它做点什么"><div class="dock-grid"><div data-interaction-slot></div><div data-photo-controls-slot></div></div><p class="companion-status" role="status">${escape(status)}</p></section>`;
  return room(p,meters,'<div data-return-slot></div>'+hub,'home-room');
 }
 if(route==='profile'){
  const t=p?.appearance?.template||{},known=p?.preferences||{};
  return page('它的小档案',portrait(stage)+`<h2 class="title serif" style="text-align:center">${n}</h2><div class="paper split-values"><div><strong>约 ${p?.age_days||30}</strong><span>出生后的天数</span></div><div><strong>${p?.life_days||1}</strong><span>一起生活的天数</span></div></div><div class="paper"><dl class="detail-list"><dt>初见时的年龄</dt><dd>约 30 天</dd><dt>领养日期</dt><dd>${escape(p?.adoption_date)}</dd><dt>现在的阶段</dt><dd>${stages[stage]}</dd><dt>和你的亲近</dt><dd>${escape(p?.relationship)}</dd><dt>毛色</dt><dd>${escape(t.coat||'奶油色')}</dd><dt>品种与性别</dt><dd>${escape([t.breed,t.sex].filter(Boolean).join(' · ')||'尚未确认')}</dd></dl><p class="small">年龄是领养时的估算，之后随日子自然增长。</p></div><p class="section-label">我们正在慢慢了解它</p><div class="paper"><h2>偏好，还在慢慢了解</h2><p>从它实际的反应里，一点一点发现。</p>${['touch','play'].map(k=>button((k==='touch'?'轻抚':'小球')+' · '+(known[k]?'已了解':'了解中'),'preference:'+k,'row-link')).join('')}</div><div class="paper">${button('它的成长','growth','row-link')}${button('换一个名字','rename-form','row-link')}</div>`,button('回房间','home','text-button'));
 }
 if(route==='rename-unknown')return page('正在确认名字','<div class="empty-state"><h2>正在确认这次改名</h2><p>准备改为：'+escape(renamePending?.name)+'</p><p>请查询原结果，不会重复创建改名记录。</p></div>',button('查询改名结果','recover-rename')+button('重试这次改名','retry-rename','secondary'),'profile');
 if(route==='rename')return page('给它换个名字',portrait(stage)+`<h2 class="title serif">新的名字，<br>也会慢慢叫习惯。</h2><label class="form-field"><span>现在叫 ${n}</span><input name="rename" aria-label="新的名字" maxlength="12" value="${escape(renameDraft??p?.name)}"></label><p class="body-copy">过去的回忆保留当时的名字，之后的日子使用新名字。</p>`,button('保存名字','rename'),'profile');
 if(route==='growth')return page('慢慢长大的它','<p class="eyebrow">SAME LITTLE FRIEND</p><h2 class="title serif">长大一点，<br>还是熟悉的它。</h2>'+portrait(stage,'pet-growth-portrait')+'<nav class="stage-grid" data-stage-preview></nav><p class="stage-note" data-stage-description>成长的每一天，都在慢慢变熟悉。</p><div class="paper"><h2>成长跟着日子走</h2><p>按估算的出生日期自然成长，喂食和陪伴不会让它突然跳过一个阶段。你不在时，它也会继续长大。</p></div><div class="timeline"><div class="timeline-item"><time>'+escape(p?.adoption_date)+'</time><h3>从接回家的那天开始</h3><p>留住最初的模样，也留住当时的名字。</p></div><div class="timeline-item"><time>现在 · '+stages[stage]+'</time><h3>一点一点，和你变熟悉</h3><p>成长节点可以一起留影，单纯长大不会增加亲近。</p></div></div>','<div data-photo-controls-slot></div>'+button('回房间','home','text-button'),'profile');
 if(route==='preference')return page('慢慢了解它','<div class="paper"><h2>'+escape(preferenceDetail?.status==='confirmed'?(preferenceDetail.value==='gentle'?'它喜欢轻柔的抚摸。':'它喜欢追小球。'):'偏好，还在了解中')+'</h2><p>'+escape(preferenceDetail?.explanation||'这些发现来自实际互动中的反应。')+'</p><ol>'+(preferenceDetail?.evidence||[]).map(x=>'<li>'+escape(x.occurred_at)+' · '+escape(x.reaction?.type==='lean_towards_hand'?'轻抚后靠向你的手':'追着小球回应')+'</li>').join('')+'</ol></div>','','profile');
 if(route==='photo')return room(p,'<div class="photo-corners" aria-hidden="true"></div><div class="photo-stamp">'+n+' · '+stages[stage]+'</div>','<h2 class="room-caption">一起留下这一刻</h2><div data-photo-controls-slot></div>');
 if(route==='photo-review')return page('这一刻，留下来了','<div data-photo-controls-slot></div>','','home','photo-review-page');
 if(['records','album','event'].includes(route))return page(route==='event'?'回忆的一页':'我们的回忆','<div data-records-slot></div>');
 if(route==='birthday')return page('一个小小的纪念',portrait(stage)+'<div data-birthday-slot></div>');
 if(route==='return'||route==='return-review')return room(p,'','<div data-return-slot></div>');
 if(route==='error')return page('暂时没能打开','<div class="empty-state"><div class="mark">· · ·</div><h2 class="serif">回家的路，稍微等一等。</h2><p>暂时没能读取它的近况。重新试一次，不会重复领养或新增互动。</p></div>',button('重新读取','read'),'intro');
 return '';
}
