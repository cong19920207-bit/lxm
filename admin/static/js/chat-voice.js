'use strict';
(() => {
  if (!checkAdminLogin()) return;
  document.getElementById('sidebar-mount').innerHTML = renderSidebar('chat-voice');
  document.getElementById('header-mount').innerHTML = renderHeader('聊天语音消息');
  const $ = id => document.getElementById(id);
  const esc = escapeAdminHtml;
  const terminals = {iphone_safari:'iPhone Safari', android_chrome:'安卓 Chrome', wechat:'微信内置浏览器', desktop_chrome:'桌面 Chrome'};
  const modes = {off:'关闭', accounts:'指定账号', all:'全部合格账号'};
  const styles = {gentle:'温柔',comforting:'安慰',happy:'开心',playful:'轻松',cute:'俏皮撒娇',shy:'害羞',sleepy:'睡前'};
  const sides = {recording:'用户发送语音', reply:'小梦语音回复'};
  const api = '/api/admin/chat-voice/';
  let data, dirty = false, busy = false;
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
    const id = t+'-'+side, value = c.terminals[t][side];
    const missing = data.readiness[t][side], active = data.current.terminals[t][side];
    const label = missing.length ? '不可用，缺少'+missing.join('、') : active.mode==='off'?'已关闭':'限合格账号';
    const status = `<small>生效　${esc(pretty(active))} · <span class="${missing.length?'warn':'muted'}">${esc(label)}</span></small>`;
    if (!data.writer) return status;
    return `${status}
      <select id="${id}" aria-label="${terminals[t]+sides[side]}" data-scope>${options(modes,value.mode)}</select>
      <input id="${id}-ids" aria-label="${terminals[t]+sides[side]}账号" size="16" placeholder="账号 ID，逗号分隔" ${value.mode==='accounts'?'':'hidden'} value="${esc(value.accounts.join(','))}">`;
  }
  function reference(k,c) {
    const current = data.current, key = k+'_ref';
    const ready = b => b ? '已配置' : '未配置';
    const refs = Object.fromEntries(['chat_'+k,'doubao_s2s'].map(r=>[r,r+' · '+ready(data.credentials?.[r])]));
    return `<div><b>${k==='asr'?'流式识别 ASR 2.0':'独立复刻 TTS 2.0'}</b>
      <small>资源　${esc(c[k+'_resource'])}　生效凭据　${esc(current[key]||'')} ${ready(data.status[k])}</small>
      ${data.writer?`<label>草稿凭据 <select id="${key}">${options(refs,c[key])}</select></label>`:''}</div>`;
  }
  function actions() {
    const changes = Object.entries(data.diff).map(([k,[a,b]])=>
      `<tr><td>${esc(path(k))}</td><td>${esc(pretty(a))}</td><td>${esc(pretty(b))}</td></tr>`).join('');
    return `<section data-write-action><h2>发布前核对　<span class="flag">${data.revision?'草稿 R'+data.revision:'暂无草稿'}</span></h2>
      ${changes?`<div class="scroll"><table><thead><tr><th>影响范围</th><th>生效</th><th>已保存草稿</th></tr></thead><tbody>${changes}</tbody></table></div>`:'<p>目前没有已保存的差异。</p>'}
      ${data.missing.map(x=>`<div class="warn">${esc(path(x.split(' ')[0]))} ${esc(x.slice(x.indexOf(' ')))}</div>`).join('')}
      <div id="test-state" class="${data.tested?'ok':'muted'}">${data.tested?'该修订已通过测试':'保存修改后，请重新测试同一修订。'}</div>
      <div class="cv-actions"><label>事由 <select id="reason">${['灰度验证','范围调整','紧急停用','切换资源','恢复历史配置'].map(v=>`<option>${v}</option>`).join('')}</select></label>
       <button class="btn btn-default" id="save">保存草稿</button>
       <button class="btn btn-default" id="test" ${!data.revision?'disabled':''}>测试草稿</button>
       <input id="confirm" aria-label="确认发布" placeholder="输入 CONFIRM" size="14" autocomplete="off">
       <button class="btn btn-primary" id="publish" ${!data.tested?'disabled':''}>发布新版本</button></div>
      ${data.history.length?`<div class="cv-actions"><label>单侧回滚 <select id="direction">${options(sides)}</select></label>
        <select id="target" aria-label="历史版本">${data.history.map(n=>`<option value="${n}">V${n} ${n?'':'初始关闭'}</option>`).join('')}</select>
        <button class="btn btn-default" id="rollback">恢复为草稿</button><span class="muted">替换当前草稿，另一侧沿用生效值。重新测试、发布后生效。</span></div>`:''}</section>`;
  }
  function render() {
    const c = data.draft || data.current, v = data.voice;
    $('summary').textContent = c.environment+' · 生效 V'+data.version+(data.writer?'':' · 只读');
    $('config').innerHTML = `<section><h2>分端开放范围</h2>
      <p>两侧独立生效。关闭输入后，已合法开始的录音仍可完成。关闭输出后，未提交的语音会重新核验。历史消息保留。</p>
      <div class="scroll"><table><thead><tr><th>终端</th><th>用户发送语音</th><th>小梦语音回复</th></tr></thead>
      <tbody>${Object.keys(terminals).map(t=>`<tr><td>${terminals[t]}</td><td>${cell(t,'recording',c)}</td><td>${cell(t,'reply',c)}</td></tr>`).join('')}</tbody></table></div></section>
      <section><h2>服务与音色基线</h2><div class="grid">${reference('asr',c)}${reference('tts',c)}</div>
      <p style="margin-top:14px">${v?`通话生效 V${v.version} · 音色版本 ${esc(v.voice_version)} · 语速 ${v.speech_rate} · 音量 ${v.loudness_rate} · 表现力${v.expressive?'开启':'关闭'}`:'暂无可信的已发布通话音色'}　<a href="voice-config.html">查看音色来源</a></p>
      <small>自然表达采用 Standard。生效增强　${pretty(data.current.enhancements)}。每种增强须单独验证。</small>
      <div class="cv-flex">${Object.entries(styles).map(([k,n])=>{
        const verified=(data.eligible_styles||data.status.styles).includes(k), checked=c.enhancements.includes(k);
        return `<label>${data.writer?`<input type="checkbox" name="style" value="${k}" ${checked?'checked':''} ${verified||checked?'':'disabled'}>`:''}${n} <span class="muted">${verified?'通过':'未通过'}</span></label>`;
      }).join('')}</div></section>
      ${data.writer?actions():''}
      <section><h2>固定规则与只读来源</h2><div class="scroll"><table><tbody>
       <tr><td>录音与识别 · 固定</td><td>1～60 秒，最后 10 秒倒计时。结束后最多等 10 秒，超时仅核实草稿。</td></tr>
       <tr><td>保留 · 固定</td><td>临时识别随取消或放弃清理。草稿停止活动 10 分钟失效。正式音频随原记录保留和撤权。</td></tr>
       <tr><td>回复 · 固定</td><td>每轮 1～5 个气泡，语音通常 3～15 秒，可更短。单条最多 30 秒，整轮最多 60 秒。</td></tr>
       <tr><td>预算 · 原聊天截止</td><td>加工最多 30 秒，合成与保存共用 12 秒，提交预留 5 秒，整轮 180 秒。</td></tr>
       <tr><td>临时禁听与频率 · 服务端</td><td>用户指定时长或截止优先，默认 30 分钟。结合关系、距上次语音和最近 10 轮判断，无固定配额。逐轮核验意愿和时区。</td></tr>
       <tr><td>核实与放弃 · 聊天配置</td><td>首次核实 ${data.window} 秒，每个原始请求组每 60 秒最多受理 2 次回复重试。按原截止核实放弃资格，后台不能代办。</td></tr>
       <tr><td>文字润色 · 对话流 Prompt</td><td>step5_5_enabled　${data.polish?'开启':'关闭'}，仅影响普通聊天文字抽样。${['super_admin','ai_trainer','observer'].includes(getAdminRole())?'<a href="step5-5-switch.html">查看原开关</a>':''}</td></tr>
       <tr><td>权限与交付 · 固定</td><td>识别、交付、重试、统计和权限由服务端核验。配置回滚不会恢复已撤销权限。</td></tr>
      </tbody></table></div></section>`;
    dirty = false;
    if (isObserver()) applyObserverReadOnly($('config'));
    if (!data.writer) return;
    $('save').onclick = () => mutate('draft', {config:form()});
    $('test').onclick = () => mutate('test');
    $('publish').onclick = () => mutate('publish',{confirm:$('confirm').value});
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
    if (['reason','target','direction','confirm'].includes(e.target.id)) return;
    if (e.target.hasAttribute('data-scope')) $(e.target.id+'-ids').hidden=e.target.value!=='accounts';
    dirty=true;
    $('test').disabled=$('publish').disabled=true;
    $('test-state').textContent='有未保存修改，请先保存草稿。';
  };
  async function reload(note='') {
    const r=await adminRequest('GET',api+'config');
    if (!r || r.code) return message(r?.message || '读取失败，请重试',true);
    data=r.data;
    data.writer = data.writer && ['super_admin','tech_ops'].includes(getAdminRole());
    render();
    if (!$('service').hidden) await service.load(data);
    message(note);
  }
  async function mutate(action,extra={}) {
    if (busy || (dirty && ['publish','test'].includes(action))) return;
    busy=true;
    try {
      const reason=action==='rollback'?'恢复历史配置':$('reason').value;
      const r=await adminRequest('POST',api+'config/'+action,{version:data.version,revision:data.revision,reason,...extra},false,{returnErrorResponse:true});
      if (!r || r.code) return message(r?.message || '未确认操作结果，请重新读取。',true);
      await reload(({draft:'草稿已保存，生效版未变。',rollback:'已恢复为草稿，请核对差异并测试。',test:r.data.passed?'该修订通过测试。':'验证未通过，详见发布前核对。',publish:'新版本已发布。'})[action]);
      if ($('reason')) $('reason').value=reason;
    } finally { busy=false; }
  }
  document.querySelectorAll('[data-pane]').forEach(tab=>tab.onclick=async()=>{
    if (busy || service.busy() || (!data && tab.dataset.pane==='service')) return;
    if (dirty && tab.dataset.pane!=='config') return message('请先保存修改或重新读取，试听只使用已保存的配置。',true);
    document.querySelectorAll('[data-pane]').forEach(t=>{
      const selected=t===tab;
      t.setAttribute('aria-pressed',String(selected));
      $(t.dataset.pane).hidden=!selected;
    });
    service.stop();
    if (tab.dataset.pane==='service') { message(''); await service.load(data); }
    else if (tab.dataset.pane==='config') {if (!dirty) await reload();}
    else {message('');await ChatVoiceOps.open(tab.dataset.pane);}
  });
  $('refresh').onclick=()=>{
    const key=document.querySelector('[data-pane][aria-pressed=true]').dataset.pane;
    if (!['config','service'].includes(key)) return ChatVoiceOps.open(key);
    if (!busy && !service.busy() && (!dirty || confirm('放弃未保存的修改并重新读取？'))) reload();
  };
  reload();
})();
