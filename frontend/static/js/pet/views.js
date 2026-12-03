/* Presentation for the pet H5. The controllers own navigation and business state. */
export const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
export const stages = {puppy:'幼犬', growing:'成长期', adult:'成年'};
export const stageDescription = {
  puppy:'软软的垂耳，圆圆的额头和短腿。现在的每一天，都在慢慢长大。',
  growing:'腿和身体慢慢拉长，耳朵开始立起来，胸颈的毛还没有完全丰满。',
  adult:'耳朵自然立起，体态更结实，胸颈的毛也变得丰厚。'
};
export const asset = stage => '/static/pet-assets/v4/' + (stage === 'growing' ? 'juvenile' : stage) + '.webp';
export const portraitURI = (pet, stage) => pet?.appearance?.resources?.[stage === 'growing' ? 'juvenile' : stage] || asset(stage);
export const icon = key => `<img class="pet-icon" src="/static/images/pet/icons/${key}.svg" alt="" aria-hidden="true">`;
export const button = (content, action, style='primary', extra='') => `<button type="button" class="${style}" data-action="${action}" ${extra}>${content}</button>`;
const title = html => `<h2 class="title">${html}</h2>`;
const paper = (heading, html) => `<section class="paper"><h3>${heading}</h3>${html}</section>`;
const portrait = (pet, stage, klass='') => `<div class="pet-portrait ${klass}"><img src="${escape(portraitURI(pet,stage))}" alt="${stages[stage] || '幼犬'}形象"></div>`;
const backButton = (action, label='返回') => button(icon('back'), action, 'back', `aria-label="${label}"`);
const header = (name, back) => `<header class="page-header">${backButton(back, back === 'exit' ? '返回 LXM 主页' : '返回')}<h1>${name}</h1></header>`;
const page = (name, content, footer='', back='home', klass='') => `<section class="page ${klass}">${header(name,back)}<div class="page-content">${content}</div>${footer ? `<footer class="page-footer">${footer}</footer>` : ''}</section>`;
const textRow = (label,value) => `<div class="data-row"><span>${label}</span><span>${value}</span></div>`;
const linkRow = (label,action,detail='') => button(`<span>${label}</span>${detail ? `<small>${detail}</small>` : ''}${icon('right')}`, action, 'row-link');

// A print always uses the URL supplied for this specific capture or historical event.
export function photoPrint(url, {alt, name, stage, date} = {}) {
  let stamp = '';
  if (date && !Number.isNaN(Date.parse(date))) stamp = new Intl.DateTimeFormat('zh-CN', {month:'long', day:'numeric', timeZone:'Asia/Shanghai'}).format(new Date(date));
  const caption = [name, stages[stage]].filter(Boolean).map(escape).join(' · ');
  return `<figure class="photo-print"><img src="${escape(url)}" alt="${escape(alt)}" referrerpolicy="no-referrer">${caption || stamp ? `<figcaption><span>${caption}</span><small>${escape(stamp)}</small></figcaption>` : ''}</figure>`;
}

export function dockAction({label, icon:key, attr, note='', main=false, reason=null}) {
  return `<button type="button" class="dock-action${main ? ' is-main' : ''}" ${attr}${reason ? ` aria-disabled="true" data-reason="${escape(reason)}"` : ''}><span class="dock-icon">${icon(key)}</span><span class="dock-label">${escape(label)}</span>${note ? `<span class="dock-note">${escape(note)}</span>` : ''}</button>`;
}
function roomHeader(pet) {
  const stage = pet?.stage || 'puppy', name = escape(pet?.name || '小狗');
  return `<header class="room-header"><div class="room-navbar">
    ${button(icon('back'),'exit','room-icon room-home-link','aria-label="返回 LXM 主页"')}
    <button type="button" class="room-identity" data-action="profile" aria-label="查看${name}的档案"><img class="room-avatar" src="${escape(portraitURI(pet,stage))}" alt=""><span class="room-pet-info"><strong class="room-pet-name">${name}</strong><small>${stages[stage]} · <span class="life-long">一起生活</span><span class="life-short">相伴</span> ${escape(pet?.life_days ?? 1)} 天</small></span>${icon('right')}</button>
    ${button(icon('memory'),'records','room-icon room-memory','aria-label="查看我们的回忆"')}
  </div></header>`;
}
const room = (pet,content,footer,klass='') => `<section class="page room-page ${klass}">${roomHeader(pet)}${content}<div class="room-bottom">${footer}</div></section>`;
function meters(p) {
  const values=p?.values || {}, labels=p?.state_labels || {};
  function meter(key, name, fallback) {
    const value=Math.max(0,Math.min(100,Math.round(Number(values[key]) || 0)));
    return `<div class="state-meter ${key}" role="meter" aria-label="${name}" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${value}" aria-valuetext="${value}，${escape(labels[key] || fallback)}"><div class="meter-heading" aria-hidden="true">${icon(key)}<span>${name}</span><strong>${value}</strong></div><i aria-hidden="true" style="--v:${value}%"></i></div>`;
  }
  return `<div class="state-meters">${meter('satiety','饱腹',values.satiety>=85?'吃饱了':'肚子舒服')}${meter('energy','精力',p?.tired?'有点困了':'精力充足')}${meter('mood','心情',values.mood>=60?'心情轻松':'平稳地待着')}</div>`;
}

export function renderPetView({route,pet:p,draft,principalId,preferenceDetail,intro,renameDraft,renamePending}) {
  const name=escape(p?.name || '小狗'), stage=p?.stage || 'puppy';
  switch (route) {
    case 'loading':
      return page('一起养宠', `<div class="pet-portrait loading-portrait"><img src="${asset('blink')}" alt=""></div><p class="section-label" role="status">正在打开它的房间…</p>`, '', 'exit');
    case 'intro': {
      const enabled=intro?.adoption_enabled;
      let footer;
      if(enabled===true) footer=button(principalId?'认识它，准备接回家':'登录后，接它回家','begin');
      else if(enabled===false) footer=button('领养暂未开放','begin','primary','disabled');
      else footer='<p class="subtle" role="status">暂时没能读取领养状态。</p>'+button('重新读取领养状态','read-intro');
      return `<section class="page intro-page"><header class="intro-header">${backButton('exit','返回 LXM 主页')}</header><div class="page-content"><h1 class="title">给它一个名字，<br>也给生活添一点牵挂。</h1><p class="body-copy">这是一只还很小的狗。<br>以后，你和小梦一起陪它慢慢长大。</p><button type="button" class="intro-dog" data-action="intro-touch" aria-label="和小狗打个招呼"><span class="intro-pose"><img class="intro-open" src="${asset('puppy')}" alt="同一只幼犬"><img class="intro-blink" src="${asset('blink')}" alt=""></span><span class="intro-hint">轻轻点它一下，打个招呼。</span></button></div><footer class="page-footer">${footer}</footer></section>`;
    }
    case 'form':
      return page('接它回家', title('以后，就这样叫它。')+'<p class="body-copy">给它起个名字，一起接它回家吧。</p>'+portrait(null,'puppy')+paper('约 30 天 · 幼犬','<p>我们会从领养这天记下它的大致年龄，陪它自然长大。</p>')+`<label class="form-field"><span>它的名字</span><input name="pet-name" aria-label="它的名字" maxlength="12" placeholder="比如，糯米" value="${escape(draft)}" autocomplete="off"></label><p class="subtle">名字以后也可以再改。</p>`,button('下一步，核对信息','review'),'intro');
    case 'review':
      return page('确认领养', title(escape(draft)+'，我们回家吧。')+portrait(null,'puppy')+textRow('名字',escape(draft))+textRow('大致年龄','约 30 天 · 幼犬')+paper('你不在的时候，小梦也会照顾它','<p>领养后，小梦会按规则进行有限的基础照顾。关闭页面、退出登录，也不会单独暂停这项照顾。自然成长会继续，没有实际发生的照顾不会写进回忆。</p>')+'<label class="check-row"><input type="checkbox" name="acknowledged"><span>我已了解领养后默认启用的有限共同照顾安排。</span></label>',button('确认领养，接它回家','confirm'),'form');
    case 'unknown':
      return page('正在确认它是否到家', title('正在确认它是否到家')+paper('领养结果待确认','<p>请先查询领养结果，不会重复领养。</p>'),button('查询领养结果','recover'),'exit');
    case 'success':
      return room(p,meters(p),`<section class="room-sheet arrival-sheet"><h2>${name}，到家啦。</h2><p>小梦已经给它留好了位置。先让它熟悉一下你的手吧。</p>${button('轻轻摸摸它','first-touch')}${button('先看看它的房间','skip','quiet')}</section><div data-interaction-slot></div>`);
    case 'home': {
      const status = p?.interactions_enabled === false ? '房间正在维护，暂时不能互动。' : p?.availability?.touch?.reason === 'pet_busy' ? '它正在另一端互动，请稍后再来。' : '';
      const content = meters(p)+`<div class="scene-retry" data-scene-retry hidden>${button('重新加载画面','reload-assets','secondary')}</div>`;
      const dock = `<section class="interaction-hub pet-dock" aria-label="陪它做点什么"><div class="dock-grid"><div data-interaction-slot></div><div data-photo-controls-slot></div></div><p class="companion-status" role="status">${status}</p></section>`;
      return room(p,content,'<div data-return-slot></div>'+dock,'home-room');
    }
    case 'profile': {
      const t=p?.appearance?.template || {}, known=p?.preferences || {};
      const facts=[['初见时的年龄','约 30 天'],['领养日期',p?.adoption_date],['现在的阶段',stages[stage]],['和你的亲近',p?.relationship],['毛色',t.coat || '奶油色'],['品种与性别',[t.breed,t.sex].filter(Boolean).join(' · ') || '尚未确认']];
      const stats=`<div class="split-values"><div><strong>约 ${escape(p?.age_days ?? 30)} 天</strong><span>出生后的天数</span></div><div><strong>${escape(p?.life_days ?? 1)} 天</strong><span>一起生活的天数</span></div></div>`;
      return page('它的小档案',title(name)+portrait(p,stage)+stats+paper('档案','<dl class="detail-list">'+facts.map(([label,value])=>`<dt>${label}</dt><dd>${escape(value)}</dd>`).join('')+'</dl>')+'<p class="subtle">年龄是领养时的估算，之后随日子自然增长。</p><h3 class="section-label">我们正在慢慢了解它</h3>'+['touch','play'].map(key=>linkRow(key==='touch'?'轻抚':'小球','preference:'+key,known[key]?'已了解':'了解中')).join('')+linkRow('它的成长','growth')+linkRow('换一个名字','rename-form'),button('回房间','home','quiet'));
    }
    case 'rename':
      return page('给它换个名字',title('新的名字，<br>也会慢慢叫习惯。')+portrait(p,stage)+`<label class="form-field"><span>现在叫 ${name}</span><input name="rename" aria-label="新的名字" maxlength="12" value="${escape(renameDraft ?? p?.name)}"></label><p>过去的回忆保留当时的名字，之后的日子使用新名字。</p>`,button('保存名字','rename'),'profile');
    case 'rename-unknown':
      return page('正在确认名字',title('正在确认这次改名')+paper('准备改为「'+escape(renamePending?.name)+'」','<p>请查询原结果，不会重复创建改名记录。</p>'),button('查询改名结果','recover-rename')+button('重试这次改名','retry-rename','secondary'),'profile');
    case 'growth':
      return page('慢慢长大的它',title('长大一点，<br>还是熟悉的它。')+portrait(p,stage,'pet-growth-portrait')+`<nav class="stage-grid" data-stage-preview aria-label="预览成长阶段"></nav><p data-stage-description>${stageDescription[stage]}</p>`+paper('成长跟着日子走','<p>按估算的出生日期自然成长，喂食和陪伴不会让它突然跳过一个阶段。你不在时，它也会继续长大。</p>')+paper('从接回家的那天开始',`<p>${escape(p?.adoption_date)} · 留住最初的模样，也留住当时的名字。</p><p>现在 · ${stages[stage]}　成长节点可以一起留影，单纯长大不会增加亲近。</p>`),'<div data-photo-controls-slot></div>'+button('回房间','home','quiet'),'profile');
    case 'preference': {
      const pref=preferenceDetail || {}, known=pref.status === 'confirmed';
      const evidence=(pref.evidence || []).map(f=>`<li><time>${escape(f.occurred_at)}</time> · ${f.reaction?.type === 'lean_towards_hand'?'轻抚后靠向你的手':'追着小球回应'}</li>`).join('');
      return page('慢慢了解它',title(known?(pref.value==='gentle'?'它喜欢轻柔的抚摸。':'它喜欢追小球。'):'偏好，还在了解中')+paper(pref.key==='play'?'小球':'轻抚',`<p>${escape(pref.explanation || '这些发现来自实际互动中的反应。')}</p>`)+(evidence?paper('互动记录',`<ol>${evidence}</ol>`):''),'','profile');
    }
    case 'photo':
      return room(p,`<div class="photo-corners" aria-hidden="true"><span></span><span></span><span></span><span></span></div><div class="photo-stamp">${name} · ${stages[stage]}</div>`,'<section class="room-sheet"><h2>一起留下这一刻</h2><div data-photo-controls-slot></div></section>');
    case 'photo-review':
      return page('这一刻，留下来了','<div data-photo-preview></div>','<div data-photo-controls-slot></div>','home','photo-review-page');
    case 'records': case 'album': case 'event':
      return page(route==='event'?'回忆的一页':'我们的回忆','<div data-records-slot></div>',route==='event'?'<div data-record-footer></div>':'');
    case 'birthday':
      return page('一个小小的纪念','<h2 class="title" data-birthday-title></h2>'+portrait(p,stage)+'<div data-birthday-slot></div>',button('回去陪陪它','home'));
    case 'return': case 'return-review':
      return room(p,'','<div data-return-slot></div>');
    case 'error':
      return page('暂时没能打开',title('回家的路，<br>稍微等一等。')+paper('暂时没能读取它的近况','<p>重新试一次，不会重复领养或新增互动。</p>'),button('重新读取','read'),'exit');
  }
  return '';
}
