'use strict';
(() => {
  if (!checkAdminLogin()) return;
  document.getElementById('sidebar-mount').innerHTML = renderSidebar('chat-voice');
  document.getElementById('header-mount').innerHTML = renderHeader('聊天语音消息');
  const $ = id => document.getElementById(id);
  const esc = escapeAdminHtml;
  const terminals = ChatVoiceOps.terminals;
  const modes = {off:'关闭', accounts:'指定账号', all:'全部合格账号'};
  const styles = {gentle:'温柔',comforting:'安慰',happy:'开心',playful:'轻松',cute:'俏皮撒娇',shy:'害羞',sleepy:'睡前'};
  const sides = {recording:'用户发送语音', reply:'小梦语音回复'};
  const api = '/api/admin/chat-voice/';
  let data, active, dirty = false, busy = false;
  const service = voiceServicePanel($('service'), api, styles, message);
  function message(text, warn=false) {
    $('message').textContent = text;
    $('message').className = warn ? 'warn' : '';
  }
  const options = (obj, chosen) => Object.entries(obj).map(([key, name]) =>
    `<option value="${esc(key)}" ${chosen === key ? 'selected':''}>${esc(name)}</option>`).join('');
  const pretty = x => x && x.mode ? modes[x.mode]+(x.accounts?.length?' · '+x.accounts.join('、'):'')
    : Array.isArray(x) ? x.map(k=>styles[k]).join('、') || '无' : String(x);
  const path = name => name.split('.').filter(k=>k!=='terminals').map(k =>
    terminals[k] || sides[k] || styles[k] || ({asr_ref:'识别凭据',tts_ref:'合成凭据',enhancements:'增强风格'})[k] || k).join(' / ');
  function cell(t, side, c) {
    const id = t+'-'+side, value = c.terminals[t][side], active = data.current.terminals[t][side];
    const missing = data.readiness[t][side], label=terminals[t]+sides[side];
    const manual = data.manual_active?.includes(id);
    const status = `<div class="scope-status">
      <span class="${active.mode!=='off'&&!missing.length?'ok':''}">当前${active.mode==='off'?'已关闭':' '+esc(pretty(active))}</span>
      ${missing.length?`<details class="scope-check">
        <summary aria-label="${label}缺少 ${missing.length} 项，查看详情">${manual?'人工放行，':active.mode==='off'?'':'不可用，'}缺 ${missing.length} 项</summary>
        <div>${manual?'已放行，仍缺少':'不可用，缺少'}${esc(missing.join('、'))}。</div></details>`:''}
    </div>`;
    return `<td data-side="${sides[side]}">${data.writer?`
      <select id="${id}" aria-label="${label}" data-scope>${options(modes,value.mode)}</select>
      <input id="${id}-ids" aria-label="${label}账号" placeholder="账号 ID，逗号分隔" ${value.mode==='accounts'?'':'hidden'} value="${esc(value.accounts.join(','))}">`:''}
      ${status}</td>`;
  }
  function reference(k,c) {
    const key=k+'_ref', ready = b => b ? '已配置' : '未配置';
    const refs = Object.fromEntries(['chat_'+k,'doubao_s2s'].map(r=>[r,r+' · '+ready(data.credentials?.[r])]));
    return `<div><b>${k==='asr'?'流式识别 ASR 2.0':'独立复刻 TTS 2.0'}</b>
      <small>资源　${esc(c[k+'_resource'])}<br>生效凭据　${esc(data.current[key]||'')} ${ready(data.status[k])}</small>
      ${data.writer?`<label class="cv-field">草稿凭据 <select id="${key}">${options(refs,c[key])}</select></label>`:''}</div>`;
  }
  const manualCode = () => 'RELEASE V'+(data.version+1);
  function testState() {
    if (data.tested) return '本次草稿已通过测试，可以发布。';
    if (data.manual_available) return '分端验收未完成。请核对下方变更，确认后可人工放行。';
    if (data.manual_paths?.length) return '请选择「范围调整」并测试草稿，核对缺项后可人工放行。';
    if (data.restored_draft && data.missing.length) return '恢复历史配置不会恢复人工许可。如需重新放行，请另存草稿后测试。';
    return data.revision?'发布前需通过本次草稿测试。':'保存后可测试草稿，不影响生效版本。';
  }
  function actions() {
    const changes = Object.entries(data.diff).map(([k,[a,b]])=>
      `<li><b>${esc(path(k))}</b>${data.manual_paths?.includes(k)?' <span class="warn">待人工放行</span>':''}<div>${esc(pretty(a))} <span aria-label="改为">→</span> ${esc(pretty(b))}</div></li>`).join('');
    const missing = data.missing.map(x=>
      `<li class="warn"><b>${esc(path(x.split(' ')[0]))}</b><div>${esc(x.slice(x.indexOf(' ')))}</div></li>`).join('');
    const reasons = ['灰度验证','范围调整','紧急停用','切换资源','恢复历史配置'];
    const reason = data.current.environment==='production' ? '范围调整' : '灰度验证';
    return `<section class="cv-release" id="cv-release" data-write-action>
      <div class="cv-heading"><h2>草稿与发布</h2><span class="flag" id="revision">${data.revision?'草稿 R'+data.revision:'暂无草稿'}</span></div>
      <label class="cv-field">操作事由<select id="reason">${options(Object.fromEntries(reasons.map(v=>[v,v])),reason)}</select></label>
      <div class="cv-pair">
        <button class="btn ${data.revision?'btn-default':'btn-primary'}" id="save">保存草稿</button>
        <button class="btn ${data.revision&&!data.tested?'btn-primary':'btn-default'}" id="test" ${!data.revision?'disabled':''}>测试草稿</button>
      </div>
      <div id="test-state" class="${data.tested?'ok':'muted'}" role="status">${testState()}</div>
      ${changes||missing?`<div class="cv-review">
        <h3>发布前核对</h3>
        ${changes?`<small>生效版本 → 已保存草稿</small><ul>${changes}</ul>`:''}
        ${missing && data.manual_available?`<details class="scope-check"><summary>查看验收缺项</summary><ul>${missing}</ul></details>`:missing?`<ul>${missing}</ul>`:''}
      </div>`:''}
      ${data.manual_available?`<div class="cv-restore" id="manual-release">
        <h3>人工放行 · ${data.manual_paths.length} 项</h3>
        <p class="warn">仅对标注项放行，保留验收缺项和操作记录。发布会同时应用上方所有变更。</p>
        <label class="cv-field">请输入 ${manualCode()} 确认<input id="manual-confirm" placeholder="${manualCode()}" autocomplete="off"></label>
        <button class="btn btn-primary" id="manual-publish">人工放行并发布 V${data.version+1}</button>
      </div>`:''}
      <div class="cv-publish" ${data.manual_available?'hidden':''}>
        <label for="confirm">确认发布</label>
        <input id="confirm" placeholder="输入 CONFIRM" autocomplete="off" ${data.tested?'':'disabled'}>
        <button class="btn btn-primary" id="publish" ${data.tested?'':'disabled'}>发布新版本</button>
      </div>
      ${data.history.length?`<div class="cv-restore">
        <h3>单侧回滚</h3>
        <div class="cv-pair"><select id="direction" aria-label="回滚方向">${options(sides)}</select>
        <select id="target" aria-label="历史版本">${data.history.map(n=>`<option value="${n}">V${n} ${n?'':'初始关闭'}</option>`).join('')}</select></div>
        <small>替换当前草稿，另一侧沿用生效值。重新测试并发布后生效。</small>
        <button class="btn btn-default" id="rollback">恢复为草稿</button>
      </div>`:''}
    </section>`;
  }
  function device(t) {
    const icons = {
      iphone_safari:'M7 2h10q2 0 2 2v16q0 2-2 2H7q-2 0-2-2V4q0-2 2-2zM10 5h4m-3 14h2',
      ios_chrome:'M7 2h10q2 0 2 2v16q0 2-2 2H7q-2 0-2-2V4q0-2 2-2zM10 5h4m-3 14h2',
      android_chrome:'M6 3h12q1 0 1 1v16H5V4q0-1 1-1zM5 16h14m-7 2h.1',
      wechat:'M10 16H7l-3 2 1-4a6 6 0 1 1 11-6m-4 6a5 5 0 1 1 8 4l1 3-4-2a5 5 0 0 1-5-5zM8 8h.1m3 0h.1',
      desktop_chrome:'M3 4h18v13H3zM8 21h8m-4-4v4'
    };
    return `<svg viewBox="0 0 24 24" width="20" height="20" stroke="currentColor" stroke-width="1.65" fill="none" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true"><path d="${icons[t]}"/></svg>`;
  }
  function scope(c) {
    return `<section class="cv-scope">
      <div class="cv-heading"><h2>终端开放范围</h2>
        <details class="scope-help"><summary>关闭说明</summary>
          <p>关闭发送后，已开始的合规录音仍可完成。关闭回复后，系统会重新核验未提交的语音。历史消息保留。</p>
        </details>
      </div>
      <p>${data.writer?'发送和回复可分别设置。下拉框显示草稿，下方标明当前生效范围。':'发送和回复分别生效。展开缺项可查看原因。'}</p>
      <table class="scope-matrix">
        <thead><tr><th scope="col">终端</th><th scope="col">用户发送语音</th><th scope="col">小梦语音回复</th></tr></thead>
        <tbody>${Object.keys(terminals).map(t=>`<tr><th scope="row"><span>${device(t)}${terminals[t]}</span></th>${cell(t,'recording',c)}${cell(t,'reply',c)}</tr>`).join('')}</tbody>
      </table>
    </section>`;
  }
  function resources(c) {
    const v=data.voice;
    return `<details class="cv-fold" id="cv-resources">
      <summary>服务凭据与语气<span>${v?'通话音色 V'+v.version:'暂无通话音色'}　生效增强 ${data.current.enhancements.length} 种</span></summary>
      <div class="cv-fold-content">
        <div class="grid">${reference('asr',c)}${reference('tts',c)}</div>
        <p>${v?`通话生效 V${v.version}，音色版本 ${esc(v.voice_version)}，语速 ${v.speech_rate}，音量 ${v.loudness_rate}，表现力${v.expressive?'开启':'关闭'}。`:'暂无可信的已发布通话音色。'} <a href="voice-config.html">查看音色来源</a></p>
        <h3>增强语气</h3>
        <small>自然表达采用 Standard。${data.current.enhancements.length?'当前启用'+pretty(data.current.enhancements):'当前未启用增强语气'}。每种语气须单独验证。</small>
        <div class="style-list">${Object.entries(styles).map(([k,n])=>{
          const verified=(data.eligible_styles||data.status.styles).includes(k), checked=c.enhancements.includes(k);
          return `<label>${data.writer?`<input type="checkbox" name="style" value="${k}" ${checked?'checked':''} ${verified||checked?'':'disabled'}>`:''}${n}<span class="${verified?'ok':'muted'}">${verified?'通过':'未通过'}</span></label>`;
        }).join('')}</div>
      </div>
    </details>`;
  }
  const replyChecks = [
    {key:'fact_check',action:'fact-check',section:'cv-fact',label:'事实校验',title:'普通聊天事实校验',
      hint:'开启后，文字和语音回复会拦截缺乏依据的事实、虚假提醒和额外承诺。关闭后仍校验内容安全、收听权限和预约写入。'},
    {key:'voice_consistency',action:'voice-consistency',section:'cv-consistency',label:'语音加工一致性校验',
      hint:'开启后，Step5.5 语音加工稿与原稿不一致时回退到原稿。关闭后允许改写，措辞、数字或时间可能变化。仍检查内容安全和指定的逐字原文。'}
  ];
  function replyCheck({key,action,section,label,title,hint}) {
    if (!data[key]) return '';
    const enabled=data[key].enabled, state=enabled?'已开启':'已关闭';
    const note=key==='voice_consistency'
      ? '默认关闭。Step5.5 文字润色'+(data.polish?'已开启':'已关闭')+'，语音加工由 Step5 按轮选择。'
      : '默认关闭。两项校验均从下一轮聊天生效，无需发布语音草稿。';
    return `<section id="${section}">
      <div class="cv-heading"><h2>${title||label}</h2>
        ${data.writer?`<button type="button" class="cv-check-switch" id="${action}" role="switch" aria-label="${label}"
          aria-checked="${enabled}" aria-describedby="${action}-hint" data-write-action>${state}</button>`:`<span>${state}</span>`}
      </div>
      <p id="${action}-hint">${hint}</p>
      <small>${note}</small>
    </section>`;
  }
  async function toggleCheck({key,action,label}) {
    if (busy) return;
    const button=$(action), {version,enabled}=data[key];
    busy=true;
    button.disabled=true;
    try {
      const r=await adminRequest('POST',api+'config/'+action,{version,enabled:!enabled},false,{returnErrorResponse:true});
      // 单独更新开关，保留正在编辑的语音草稿。
      if (!r || r.code) {
        const latest=await adminRequest('GET',api+'config');
        if (!latest || latest.code || !latest.data[key]) {
          button.textContent='待核实';
          return message('未能核实'+label+'状态，请重新读取。',true);
        }
        data[key]=latest.data[key];
        message('已重新读取'+label+'状态。'+(r?.message||'请核对当前开关。'),true);
      } else {
        data[key]=r.data;
        message(label+'已'+(r.data.enabled?'开启':'关闭')+'，从下一轮聊天生效。');
      }
      button.setAttribute('aria-checked',String(data[key].enabled));
      button.textContent=data[key].enabled?'已开启':'已关闭';
      button.disabled=false;
    } finally { busy=false; }
  }
  function rules() {
    return `<details class="cv-fold" id="cv-rules">
      <summary>固定规则与来源<span>录音、回复、重试与保留</span></summary>
      <div class="cv-fold-content"><table><tbody>
       <tr><td>录音与识别 · 固定</td><td>1～60 秒，最后 10 秒倒计时。结束后最多等 10 秒，超时仅核实草稿。</td></tr>
       <tr><td>保留 · 固定</td><td>临时识别随取消或放弃清理。草稿停止活动 10 分钟失效。正式音频随原记录保留和撤权。</td></tr>
       <tr><td>回复 · 固定</td><td>每轮 1～5 个气泡，语音通常 3～15 秒，可更短。单条最多 30 秒，整轮最多 60 秒。</td></tr>
       <tr><td>回复处理时限</td><td>Step5 主模型最多 90 秒，加工最多 30 秒，合成与保存共用 12 秒，提交预留 5 秒。整轮最多 180 秒，各阶段受剩余时间限制。</td></tr>
       <tr><td>临时禁听与频率 · 服务端</td><td>用户指定时长或截止优先，默认 30 分钟。结合关系、距上次语音和最近 10 轮判断，无固定配额。逐轮核验意愿和时区。</td></tr>
       <tr><td>核实与放弃 · 聊天配置</td><td>首次核实 ${data.window} 秒，每个原始请求组每 60 秒最多受理 2 次回复重试。按原截止核实放弃资格，后台不能代办。</td></tr>
       <tr><td>文字润色 · 对话流 Prompt</td><td>step5_5_enabled　${data.polish?'开启':'关闭'}，仅影响普通聊天文字抽样。${['super_admin','ai_trainer','observer'].includes(getAdminRole())?'<a href="step5-5-switch.html">查看原开关</a>':''}</td></tr>
       <tr><td>权限与交付 · 固定</td><td>识别、交付、重试、统计和权限由服务端核验。配置回滚不会恢复已撤销权限。</td></tr>
      </tbody></table></div></details>`;
  }
  function render() {
    const c = data.draft || data.current;
    const expanded = Array.from($('config').querySelectorAll('.cv-fold[open]'), n=>n.id);
    $('summary').textContent = c.environment+' 环境　生效 V'+data.version+(data.writer?'':'　只读');
    let preview = '';
    if (data.local_preview) {
      const who = data.local_preview.all ? '全部合格账号' :
        (data.local_preview.account ? '账号 ID ' + data.local_preview.account : '指定测试账号');
      preview = `<p class="cv-preview"><b>本机试用</b>已向${esc(who)}开放，回复使用 Standard。下方显示正式开放范围。</p>`;
    }
    if (data.acceptance_window) {
      const win = data.acceptance_window;
      const who = win.account ? '账号 ID ' + win.account : '指定测试账号';
      const until = new Date(win.expires_at * 1000).toLocaleString('zh-CN', {timeZone:'Asia/Shanghai', hour12:false});
      const devices = win.terminals.map(t => terminals[t]).join('、');
      preview = `<p class="cv-preview"><b>生产限时验收</b>仅${esc(who)}可在${esc(devices)}测试录音和 Standard 回复，截止北京时间 ${esc(until)}。发布新版本会结束验收。下方显示正式开放范围。</p>`;
    }
    if (data.manual_active?.length) {
      preview = '<p class="cv-preview"><b>人工放行中</b>下表标注的方向尚未完成分端验收。关闭对应方向并发布即可撤回。重新开启时，超级管理员可测试草稿并再次放行。</p>';
    }
    $('config').innerHTML = `${preview}<div class="cv-layout">
      <div class="cv-settings">
        ${data.writer?'<button id="jump-release" aria-controls="cv-release">前往草稿与发布 ↓</button>':''}
        ${replyChecks.map(replyCheck).join('')}${scope(c)}${resources(c)}${rules()}
      </div>
      ${data.writer?actions():''}
    </div>`;
    expanded.forEach(id => $(id).open=true);
    dirty = false;
    if (isObserver()) applyObserverReadOnly($('config'));
    if (!data.writer) return;
    for (const check of replyChecks) {
      if ($(check.action)) $(check.action).onclick=()=>toggleCheck(check);
    }
    $('jump-release').onclick=()=>{
      $('cv-release').scrollIntoView({block:'start'});
      $('reason').focus({preventScroll:true});
    };
    $('save').onclick = () => mutate('draft', {config:form()});
    $('test').onclick = () => mutate('test');
    $('publish').onclick = () => mutate('publish',{confirm:$('confirm').value});
    if ($('manual-publish')) $('manual-publish').onclick = () => {
      if ($('reason').value !== '范围调整') return message('请选择操作事由「范围调整」。',true);
      if ($('manual-confirm').value !== manualCode()) return message('请输入 '+manualCode()+'。',true);
      const lines = Object.entries(data.diff).map(([k,[,target]])=>
        path(k)+' → '+pretty(target)+(data.manual_paths.includes(k)?'（人工放行）':''));
      if (confirm('确认发布 V'+(data.version+1)+'？分端验收缺项仍会保留。\n\n'+lines.join('\n'))) {
        mutate('manual-publish',{confirm:$('manual-confirm').value});
      }
    };
    if ($('rollback')) $('rollback').onclick = () => {
      if (confirm('用选定版本的单侧配置替换当前草稿？')) mutate('rollback',{direction:$('direction').value,target_version:Number($('target').value)});
    };
  }
  function form() {
    const c = structuredClone(data.draft);
    for (const t in terminals) for (const side in sides) {
      const id=t+'-'+side, mode=$(id).value, raw=$(id+'-ids').value.trim();
      c.terminals[t][side] = {mode, accounts:mode==='accounts' && raw ? raw.split(/[,，\s]+/).map(x=>/^\d+$/.test(x)?Number(x):0):[]};
    }
    c.asr_ref=$('asr_ref').value; c.tts_ref=$('tts_ref').value;
    c.enhancements=Array.from(document.querySelectorAll('input[name=style]:checked'), n=>n.value);
    return c;
  }
  $('config').oninput = e => {
    if (['reason','target','direction','confirm','manual-confirm'].includes(e.target.id)) return;
    if (e.target.hasAttribute('data-scope')) $(e.target.id+'-ids').hidden=e.target.value!=='accounts';
    if (dirty) return;
    dirty=true;
    $('revision').textContent='未保存';
    $('save').className='btn btn-primary';
    $('test').className='btn btn-default';
    $('test').disabled=$('confirm').disabled=$('publish').disabled=true;
    if ($('manual-release')) {
      $('manual-release').hidden=true;
      $('manual-publish').disabled=true;
      $('manual-confirm').value='';
    }
    $('confirm').value='';
    $('test-state').className='warn';
    $('test-state').textContent='有未保存修改，请先保存草稿。';
    message('');
  };
  async function reload(note='') {
    const r=await adminRequest('GET',api+'config');
    if (!r || r.code) return message(r?.message || '读取失败，请重新读取。',true);
    data=r.data;
    data.writer = data.writer && ['super_admin','tech_ops'].includes(getAdminRole());
    if (active==='service') {
      $('summary').textContent=data.current.environment+' 环境　'+(data.revision?'草稿 R'+data.revision:'生效 V'+data.version)+(data.writer?'':'　只读');
      await service.load(data);
    } else {
      if (!data.current.terminals.ios_chrome) return message('服务更新中，请稍后重新读取。',true);
      render();
      message(note);
    }
    return true;
  }
  async function mutate(action,extra={}) {
    if (busy || (dirty && ['publish','manual-publish','test'].includes(action))) return;
    busy=true;
    $('config').inert=true;
    try {
      const reason=action==='rollback'?'恢复历史配置':$('reason').value;
      const r=await adminRequest('POST',api+'config/'+action,{version:data.version,revision:data.revision,reason,...extra},false,{returnErrorResponse:true});
      if (!r || r.code) return message(r?.message || '未确认操作结果，请重新读取。',true);
      const next = data.version+1;
      const loaded = await reload(({draft:'草稿已保存，生效版未变。',rollback:'已恢复为草稿，请核对差异并测试。',
        publish:'新版本已发布。','manual-publish':'已人工放行并发布 V'+next+'，分端验收仍待完成。'})[action]);
      if (!loaded) return;
      if (action==='test' && $('test-state')) {
        message(r.data.passed?'该修订通过测试。':data.manual_paths?.length?testState():'验证未通过，详见发布前核对。', !r.data.passed);
      }
      if ($('reason')) $('reason').value=reason;
    } finally { busy=false; $('config').inert=false; }
  }
  // 侧栏保留真实链接。在页内切换时保留筛选条件，只有当前角色可见的入口才能打开。
  const links=Array.from(document.querySelectorAll('.chat-voice-menu [data-pane]'));
  const menu=$('sidebar-mount').querySelector('.sidebar');
  const narrow=matchMedia('(max-width: 860px)');
  const header=$('header-mount').querySelector('.admin-header');
  header.insertAdjacentHTML('afterbegin',`<button id="cv-menu" aria-label="打开侧栏" aria-controls="sidebar-mount" aria-expanded="false">
    <svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M3 5h18M3 12h18M3 19h18"/></svg></button>`);
  menu.insertAdjacentHTML('afterbegin','<button id="cv-close" aria-label="关闭侧栏">×</button>');
  function revealMenu(){
    const group=menu.querySelector('.chat-voice-menu');
    if (!group || !group.offsetHeight) return;
    const target=group.offsetHeight<=menu.clientHeight?group:group.querySelector('[aria-current]');
    if (target) target.scrollIntoView({block:'nearest'});
  }
  function drawer(open) {
    $('sidebar-mount').classList.toggle('is-open',open);
    $('nav-shade').hidden=!open;
    $('cv-menu').setAttribute('aria-expanded',String(open));
    document.querySelector('.admin-content').inert=open;
    if (open) {
      $('cv-close').focus({preventScroll:true});
      revealMenu();
    } else if (narrow.matches) $('cv-menu').focus({preventScroll:true});
  }
  $('cv-menu').onclick=()=>drawer(true);
  $('nav-shade').onclick=$('cv-close').onclick=()=>drawer(false);
  narrow.addEventListener('change',()=>{ if (!$('nav-shade').hidden) drawer(false); });
  document.addEventListener('keydown',e=>{
    if (e.key==='Escape' && !$('nav-shade').hidden) drawer(false);
  });
  function currentLink(){
    const section=new URL(location.href).searchParams.get('section');
    const link=links.find(a=>a.dataset.pane===section);
    if (section && !link) history.replaceState(null,'',links[0].href);
    return link||links[0];
  }
  async function readPane(){
    if (active!=='config' && active!=='service') return ChatVoiceOps.open(active);
    busy=true;
    $(active).inert=true;
    message('正在读取配置…');
    try { await reload(); }
    finally { busy=false; $(active).inert=false; }
  }
  function navigate(link,fromHistory=false) {
    const key=link.dataset.pane;
    if (!$('nav-shade').hidden) drawer(false);
    if (active===key) return;
    if (busy || service.busy() || dirty) {
      if (fromHistory) history.pushState(null,'',links.find(a=>a.dataset.pane===active).href);
      message(dirty?'还有未保存的修改。请保存草稿，或点击「重新读取」放弃修改。':'正在处理，请稍后再切换。',true);
      $('message').scrollIntoView({block:'nearest'});
      return;
    }
    if (!fromHistory) history.pushState(null,'',link.href);
    if ($('ops-detail').open) $('ops-detail').close();
    service.stop();
    active=key;
    links.forEach(a=>{
      a.classList.toggle('active',a===link);
      if (a===link) a.setAttribute('aria-current','page');
      else a.removeAttribute('aria-current');
      $(a.dataset.pane).hidden=a!==link;
    });
    if (!link.closest('.chat-voice-menu').classList.contains('expanded')) {
      toggleVoiceCallMenu(menu.querySelector('.chat-voice-menu .menu-group-title'));
    }
    $('pane-title').textContent=link.textContent;
    document.title=link.textContent+' · 聊天语音消息 · 林小梦管理后台';
    $('summary').textContent='';
    message('');
    window.scrollTo(0,0);
    if (!fromHistory) $('pane-title').focus({preventScroll:true});
    readPane();
  }
  links.forEach(link=>link.onclick=e=>{
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button!==0) return;
    e.preventDefault();
    navigate(link);
  });
  window.addEventListener('popstate',()=>navigate(currentLink(),true));
  window.addEventListener('beforeunload',e=>{
    if (dirty || service.busy()) { e.preventDefault(); e.returnValue=true; }
  });
  $('refresh').onclick=()=>{
    if (!busy && !service.busy() && (!dirty || confirm('放弃未保存的修改并重新读取？'))) readPane();
  };
  if (links.length) {
    navigate(currentLink(),true);
    setTimeout(revealMenu,0);
  } else message('当前账号没有聊天语音访问权限。',true);
})();
