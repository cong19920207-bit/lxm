'use strict';
function mountVoiceListening(root, packet, submit) {
  const questions = [
    ['same','像平常的小梦吗',{yes:'像',no:'不像',unsure:'不确定'}],
    ['tone','听出了哪种语气',{natural:'自然',gentle:'温柔',comforting:'安慰',happy:'开心',playful:'轻松',cute:'俏皮撒娇',shy:'害羞',sleepy:'睡前',unsure:'听不出'}],
    ['quality','字句和语气',{good:'清晰、合适',mismatch:'语气不合适',unclear:'听不清或错读',instruction:'念出了指令'}],
    ['preference','你更愿意听吗',{like:'喜欢',neutral:'一般',dislike:'不喜欢'}]
  ];
  const letters=Object.keys(packet.clips), first=letters[0];
  const key='lxm-blind-'+packet.id;
  let saved={}, local=!submit;
  if(local) {
    try { saved=JSON.parse(localStorage.getItem(key)||'{}') || {}; } catch {local=false;}
  }
  let selected=first, peaks=[], rate=[], heard=new Set(letters.filter(l=>saved[l]?.heard));
  const votes=Object.fromEntries(letters.map(l=>[l,{}]));
  for(const l of letters) for(const [k,,opt] of questions) {
    if(Object.hasOwn(opt,saved[l]?.[k])) votes[l][k]=saved[l][k];
  }
  const ready = l => heard.has(l) && questions.every(([k])=>votes[l][k]);
  const audio = new Audio();
  root.classList.add('lxm-listen');
  root.innerHTML=`<div class="listen-header"><div><strong>哪一段最像林小梦？</strong>
    <div class="listen-help">先听完整段，再按第一印象选。语气可以重复，听不出也可以直接选。</div></div>
    <span class="badge" data-progress></span></div>
    <div class="listen-grid"><div class="take-list" aria-label="样音列表">${letters.map(l=>`<button data-letter="${l}"><b>${l}</b><span></span><i></i></button>`).join('')}</div>
    <div class="review"><div class="player"><em></em><div class="text"></div><div class="transport">
    <button class="play" aria-label="播放"></button><canvas width="900" height="82" title="点击调整进度"></canvas><output></output>
    </div></div>
    ${questions.map(([k,label,opt])=>`<div class="question"><span>${label}</span><div role="group" aria-label="${label}" class="choices">
      ${Object.entries(opt).map(([v,name])=>`<button data-field="${k}" data-value="${v}">${name}</button>`).join('')}</div></div>`).join('')}
    <div class="listen-foot"><button data-prev>上一段</button><button data-next>下一段</button><span class="grow"></span>
    ${!submit?'<button data-download>下载评分</button>':''}<button class="primary" data-send>${submit?'提交评分并查看对照':'复制完整评分'}</button></div>
    <div role="status" class="listen-result"></div><textarea aria-label="评分内容" hidden readonly></textarea></div></div>
    <div class="listen-save"></div>`;
  const find=s=>root.querySelector(s), all=s=>root.querySelectorAll(s);
  find('.text').textContent=packet.text;
  const canvas=find('canvas'), ctx=canvas.getContext('2d');
  const play=find('.play'), send=find('[data-send]'), notice=find('.listen-result');
  function waveform() {
    const duration=audio.duration||rate[0]||0;
    find('output').textContent=audio.currentTime.toFixed(1)+' / '+duration.toFixed(1)+' s';
    ctx.clearRect(0,0,900,82);
    peaks.forEach((a,i)=>{
      ctx.fillStyle=(i/peaks.length)<audio.currentTime/duration?'#f6e2a7':'#b4a0e9';
      ctx.fillRect(i*10,41-a/2,6,a);
    });
  }
  function button() {
    play.setAttribute('aria-label',audio.paused?'播放':'暂停');
    play.innerHTML='<svg width="23" height="23" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="'+
      (audio.paused?'M6 3L21 12 6 21Z':'M5 4H10V20H5ZM14 4H19V20H14Z')+'"/></svg>';
  }
  function refresh() {
    const count=letters.filter(ready).length;
    find('[data-progress]').textContent='已完成 '+count+' / '+letters.length;
    all('[data-letter]').forEach(b=>{
      const l=b.dataset.letter;
      b.setAttribute('aria-pressed',String(l===selected));
      b.querySelector('span').textContent=ready(l)?'已评分':heard.has(l)?'待评分':'待试听';
      b.querySelector('i').textContent=ready(l)?'✓':'';
    });
    all('[data-field]').forEach(b=>b.setAttribute('aria-pressed',String(votes[selected][b.dataset.field]===b.dataset.value)));
    find('[data-prev]').disabled=selected===first;
    find('[data-next]').textContent=selected===letters.at(-1)?'回到开头':'下一段';
    send.disabled=count!==letters.length;
    if(local) {
      try { localStorage.setItem(key,JSON.stringify(Object.fromEntries(letters.map(l=>[l,{...votes[l],heard:heard.has(l)}])))); }
      catch {local=false;}
    }
    find('.listen-save').textContent=submit?'提交前隐藏模型和风格。重播不产生新请求。':
      (local?'评分保存在当前浏览器。':'浏览器未开放本地存储，可下载评分。')+'全程离线，听完后请把评分复制回对话。';
  }
  function select(l) {
    audio.pause();
    selected=l;
    find('.player em').textContent='样音  '+l;
    const raw=packet.clips[l], bin=atob(raw), bytes=Uint8Array.from(bin,c=>c.charCodeAt(0));
    const samples=new Int16Array(bytes.buffer,44);
    rate=[samples.length/24000];
    const step=Math.ceil(samples.length/90);
    peaks=Array.from({length:90},(_,i)=>{
      let val=0;
      for(let j=i*step;j<Math.min((i+1)*step,samples.length);j++) val=Math.max(val,Math.abs(samples[j]));
      return Math.max(4,Math.round(76*val/32768));
    });
    audio.src='data:audio/wav;base64,'+raw;
    audio.load();
    notice.textContent='';
    find('textarea').hidden=true;
    waveform(); button(); refresh();
  }
  const toggle=()=>{if(audio.paused) audio.play().catch(()=>notice.textContent='无法播放，请使用 Chrome 或 Safari 打开。'); else audio.pause();};
  audio.onplay=audio.onpause=button;
  audio.ontimeupdate=audio.onloadedmetadata=waveform;
  audio.onended=()=>{ heard.add(selected); refresh(); };
  play.onclick=toggle;
  canvas.onclick=e=>{ if(audio.duration) audio.currentTime=audio.duration*e.offsetX/canvas.clientWidth; };
  all('[data-letter]').forEach(b=>b.onclick=()=>select(b.dataset.letter));
  all('[data-field]').forEach(b=>b.onclick=()=>{
    votes[selected][b.dataset.field]=b.dataset.value;
    find('textarea').hidden=true;
    notice.textContent='';
    refresh();
  });
  find('[data-prev]').onclick=()=>select(letters[letters.indexOf(selected)-1]);
  find('[data-next]').onclick=()=>select(letters[(letters.indexOf(selected)+1)%letters.length]);
  if(!submit) find('[data-download]').onclick=()=>{
    const a=document.createElement('a');
    a.href=URL.createObjectURL(new Blob([JSON.stringify({id:packet.id,votes,heard:[...heard]},null,2)],{type:'application/json'}));
    a.download='林小梦-盲听评分-'+packet.id+'.json'; a.click(); setTimeout(()=>URL.revokeObjectURL(a.href),2000);
  };
  send.onclick=async()=>{
    if(!letters.every(ready)) return;
    if(submit) {
      send.disabled=true;
      try {await submit(votes);} finally {if(root.contains(send)) send.disabled=false;}
      return;
    }
    const result=`林小梦盲听 ${packet.id}\n音色 / 语气 / 字句与表达 / 偏好\n`+letters.map(l=>
      l+'　'+questions.map(([k,,opt])=>opt[votes[l][k]]).join(' / ')).join('\n');
    const area=find('textarea');
    area.value=result; area.hidden=false; area.select();
    try {await navigator.clipboard.writeText(result); notice.textContent='评分已复制，请粘贴回对话。';}
    catch {notice.textContent='请复制下方评分，或下载评分文件发回对话。';}
  };
  select(letters.find(l=>!ready(l))||first);
  return ()=>{
    audio.onplay=audio.onpause=audio.ontimeupdate=audio.onloadedmetadata=audio.onended=null;
    audio.pause();
    audio.removeAttribute('src');
    audio.load();
  };
}
