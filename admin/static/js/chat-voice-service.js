'use strict';
function voiceServicePanel(root, api, styles, message) {
  const esc=escapeAdminHtml, $=id=>document.getElementById(id);
  const names={call:'通话',natural:'自然',...styles};
  const yes=b=>b?'已配置':'未配置';
  const passed=(ok,at)=>`<span class="${ok?'ok':at?'warn':'muted'}">${ok?'已通过':at?'未通过':'待验证'}</span>${at?' · '+esc(new Date(at).toLocaleString()):''}`;
  const cache='chat-voice-last-'+getAdminUsername();
  let pending=false, dispose=null, data;
  const stop=()=>{ if(dispose) dispose(); dispose=null; };
  function summary(s) {
    return `<section>
      <div class="cv-heading"><h2>服务验证</h2><a href="voice-config.html">查看音色来源</a></div>
      <div class="grid service-checks">
        <div><b>流式识别 ASR 2.0</b><small>${esc(s.asr_resource)}　凭据${yes(s.asr_configured)}</small>
          专用样音识别　${passed(s.recognition,s.recognized_at)}</div>
        <div><b>独立复刻 TTS 2.0</b><small>${esc(s.tts_resource)}　凭据${yes(s.tts_configured)}</small>
          通话与 Standard 同音色　${passed(s.baseline,s.compared_at)}</div>
      </div>
      <p>${s.voice_label?`${esc(s.voice_label)} V${s.voice_config}　音色版本 ${esc(s.voice_version)}　语速 ${s.speech_rate}　音量 ${s.loudness_rate}　表现力${s.expressive?'开启':'关闭'}　通话凭据${yes(s.call_configured)}`:'通话音色未就绪'}</p>
      <div class="style-list">${Object.entries(s.styles).map(([k,v])=>`<div>${names[k]} ${passed(v.passed,v.at)}</div>`).join('')}</div>
      <small>模型 ${esc(s.models.join(' / '))}　固定指令 ${esc(s.mapping)}。凭据配置后仍须通过授权实测，开放范围另需分端验收。</small>
    </section>`;
  }
  function controls(s) {
    const ready=s.environment!=='unconfigured';
    return `<section data-write-action class="cv-samples">
      <div class="cv-heading"><h2>专用样本测试</h2><button id="recover" class="btn btn-default">恢复最近一次测试</button></div>
      <p>使用${s.revision?'已保存的草稿':'生效版'}，只测试内置样本，不读取对话或用户录音。音频保留 30 分钟，仅本人可恢复。</p>
      <div class="sample-tools">
        <div><h3>语音识别</h3><p>使用固定录音，核对转写和语气。</p>
          <button id="recognize" class="btn btn-default" ${ready&&s.asr_configured?'':'disabled'}>测试识别</button>
        </div>
        <div><h3>音色对比</h3>
          <div class="cv-actions">
            <label class="cv-field">测试短句<select id="phrase">${Object.entries(s.texts).map(([k,v])=>`<option value="${k}">${esc(v)}</option>`).join('')}</select></label>
            <label class="cv-field">语气<select id="tone">${Object.entries(styles).map(([k,v])=>`<option value="${k}">${v}</option>`).join('')}<option value="all">七种增强</option></select></label>
            <button id="compare" class="btn btn-primary" ${ready&&s.tts_configured&&s.call_configured?'':'disabled'}>对比试听</button>
          </div>
        </div>
      </div>
      <p id="cost" class="warn"></p>
      <div role="status" id="trial-result"></div></section>
      <div id="listening"></div>`;
  }
  async function request(method,path,body) {
    const r=await adminRequest(method,api+'service'+path,body,false,{returnErrorResponse:true});
    if(!r || r.code) throw Error(r?.message || '未确认返回结果，请先恢复最近一次测试。');
    return r.data;
  }
  async function updateStatus() {
    const s=await request('GET','');
    $('service-status').innerHTML=summary(s);
    return s;
  }
  async function run(fn) {
    if(pending) return;
    pending=true;
    const controls=root.querySelectorAll('button:not(:disabled),select:not(:disabled)');
    controls.forEach(n=>n.disabled=true);
    message('正在处理，请勿重复提交。');
    try { await fn(); message(''); }
    catch(e) {message(e.message,true);}
    finally {pending=false;controls.forEach(n=>n.disabled=false);}
  }
  function showReview(result) {
    const {keys,decision,stats}=result;
    const rows=Object.entries(keys).map(([letter,name])=>{
      const m=stats.find(x=>x.target===name), item=decision.results[name];
      const label=item?`音色${item.same?'相似':'未确认'} · 语气${item.effective?'有效':'未确认'} · ${item.passed?'通过':'不启用'}`:'基线对照';
      return `<tr><td>${letter} · ${esc(names[name])}</td><td>${esc(m.model)}<small>${esc(m.control)}</small></td>
        <td>${m.duration_ms} ms / ${m.elapsed_ms} ms</td><td>${label}</td></tr>`;
    }).join('');
    $('trial-result').innerHTML=`<h2>试听结论　${passed(decision.standard,result.at)}</h2>
      <div class="scroll"><table><thead><tr><th>样音</th><th>实际模型与控制</th><th>时长 / 耗时</th><th>判断</th></tr></thead><tbody>${rows}</tbody></table></div>`;
  }
  function display(packet) {
    stop();
    const mount=$('listening');
    mount.replaceChildren();
    $('trial-result').replaceChildren();
    if(packet.kind==='recognize') {
      const r=packet.result;
      $('trial-result').innerHTML=`<b>${r.passed?'识别通过':'识别未通过'}</b>　${esc(r.text||'无最终转写')}
       <p>${esc(r.model)} · 耗时 ${r.elapsed_ms??'未知'} ms · 服务时长 ${r.duration_ms??'未知'} ms</p>
       ${r.cues.map(c=>`<div>${c.start_ms}～${c.end_ms} ms　情绪 ${esc(c.emotion??'未知')}　语速 ${esc(c.speech_rate??'未知')}　音量 ${esc(c.volume??'未知')}</div>`).join('')}`;
      return;
    }
    if(packet.review) {
      showReview(packet.review);
      for(const [letter,clip] of Object.entries(packet.clips)) {
        const label=document.createElement('label'), player=document.createElement('audio');
        label.textContent=letter+' · '+names[packet.review.keys[letter]];
        player.controls=true;
        player.src='data:audio/wav;base64,'+clip;
        label.append(player); mount.append(label);
      }
      dispose=()=>mount.querySelectorAll('audio').forEach(el=>el.pause());
    } else {
      dispose=mountVoiceListening(mount,packet,votes=>run(async()=>{
        const review=await request('POST','/review',{id:packet.id,votes});
        display({...packet,review});
        await updateStatus();
      }));
    }
  }
  function launch(kind) {
    const count=kind==='recognize'?1:$('tone').value==='all'?9:3;
    if(!confirm(`将使用专用样本发起 ${count} 次真实请求，可能产生费用。确认继续？`)) return;
    run(async()=>{
      const id=Array.from(crypto.getRandomValues(new Uint8Array(16)),v=>v.toString(16).padStart(2,'0')).join('');
      const body={id,confirm_cost:true,version:data.version,revision:data.revision};
      if(kind==='compare') Object.assign(body,{sample:$('phrase').value,style:$('tone').value});
      sessionStorage.setItem(cache,id);
      display(await request('POST','/'+kind,body));
      await updateStatus();
    });
  }
  async function load(config) {
    data=config;
    stop();
    root.innerHTML='<div id="service-status"></div>';
    await run(async()=>{
      const s=await updateStatus();
      if (!data.writer) { if(isObserver()) applyObserverReadOnly(root); return; }
      if (data.version!==s.version || data.revision!==s.revision) throw Error('配置已变化，请重新读取。');
      root.insertAdjacentHTML('afterbegin',controls(s));
      $('tone').onchange=()=>{$('cost').textContent='真实请求可能计费。测试识别 1 次，对比试听含通话、Standard 和增强，共 '+($('tone').value==='all'?9:3)+' 次。重播不会重新合成。';};
      $('tone').onchange();
      $('recognize').onclick=()=>launch('recognize');
      $('compare').onclick=()=>launch('compare');
      $('recover').onclick=()=>run(async()=>{
        const id=sessionStorage.getItem(cache);
        if(!id) throw Error('当前会话暂无测试。');
        display(await request('GET','/trials/'+id));
      });
    });
  }
  return {load,stop,busy:()=>pending};
}
