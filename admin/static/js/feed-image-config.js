async function mountImageConfig(purpose) {
  const mount = imageById('image-config'), write = ['super_admin','ai_trainer'].includes(getAdminRole());
  const route = purpose === 'route', group = purpose.endsWith('group'), person = purpose.startsWith('person');
  const request = purpose === 'request';
  const keys = ['prompt_feed_image_'+purpose];
  if (!request) keys.push('deepseek_model_feed_image_'+purpose);
  const params = new URLSearchParams(location.search), dirty = new Set();
  const initialPost = params.get('post'), initialBatch = params.get('batch');
  const originPost = params.get('return_post') || initialPost, originBatch = params.get('return_batch') || initialBatch;
  let pendingTrial = false, progressTimer;
  let configs = {}, lastTrial = params.get('trial'), trialBusy = false, selectedDoc, selectionToken = 0;
  const editor = k => imageById('edit-'+k);
  const guide = request ? document.getElementById('request-template-guide').innerHTML :
    '<section class="page-card"><h2>'+imageTitles[purpose]+'</h2><p>'+
    (route?'有图且自动选型时执行。按原始分数比较人物与环境，最高分完全相同时按权重选择，并列权重全零时等概率。':
       (person?'人物自拍 selfie':'无人环境 daily、scenery 或 emotion')+'，目标 '+(group?'2～4 张，按目标输出有差异的逐图计划。':'1 张。'))+
    '</p><p>模型输入使用 JSON 对象。text 为冻结的最终正文，target 为目标张数，scene 为当时相容的场景。'+
    (route?'':'image_type 为已确定的图片类型。')+'</p><p>输出 · '+
    (route?'subjects、environment 两层候选，各含 type、score 和 reason。':'逐图的角度（angle）、景别（shot）、构图（composition）必须全部用中文。英文章景描述单独存入 description_en。'+(group?'shared 用中文描述全组共同约束。':''))+
    '　单次上限 90 秒，最多 '+(route?'2':'4')+' 次。</p></section>';
  mount.innerHTML = guide + '<section class="page-card"><h2>'+(request?'生图请求模板':'Prompt 与文本模型')+'</h2><p id="config-state" role="status">读取中…</p><div id="config-fields"></div>'+
    (write?'<div class="image-actions" data-write-action><button class="btn btn-default" id="cfg-save">保存草稿</button><button class="btn btn-primary" id="cfg-publish">发布本项</button><button class="btn btn-default" id="cfg-discard">丢弃草稿</button></div>':'')+
    '<pre id="config-feedback" role="status"></pre></section>'+
    (request ? document.getElementById('request-debug-form').innerHTML : write ? '<section class="page-card image-record"><h2>草稿文本试跑</h2><p>仅调用所选文本阶段，结果保存为独立记录。生图、配置发布及帖子公开分别由正式流程处理。</p><label>目标帖子 ID<input id="trial-post" class="form-control" inputmode="numeric" list="trial-candidates"><datalist id="trial-candidates"></datalist></label>'+
     '<label>来源正式批次<select class="form-control" id="trial-source"></select></label>'+
     '<p id="trial-context"></p><div id="trial-parameters"></div><div class="image-actions" data-write-action>'+
     '<button id="trial-preview" class="btn btn-default">核对输入和草稿</button><button id="trial-run" class="btn btn-primary">运行文本试跑</button></div>'+
     '<p id="trial-status" role="status"></p><div id="trial-input"></div><label>试跑历史<select class="form-control" id="trial-history"></select></label>'+
     '<div id="trial-result"></div><button id="trial-refresh" class="btn btn-default">刷新记录</button></section>' : '')+
    (originPost && params.get('from')==='record'?'<a class="btn btn-default" href="'+imageEscape(imageURL('feed-posts.html',{post:originPost,batch:originBatch}))+'">返回原帖配图记录</a>':'');
  const fields = imageById('config-fields');
  fields.innerHTML=keys.map((k,i)=>'<div class="form-item"><strong>'+(i?'文本模型':'Prompt')+'</strong> <span id="version-'+k+'"></span>'+
    '<details><summary>当前生效内容</summary><pre id="active-'+k+'"></pre></details><label>草稿或当前值'+
    (i?'<input class="form-control"':'<textarea rows="7" class="form-control"')+' id="edit-'+k+'" '+(write?'data-write-action':'readonly')+'>'+
    (i?'':'</textarea>')+'</label></div>').join('');
  async function loadConfig(preserve = new Set()) {
    const res=await adminRequest('GET','/api/admin/life-config?keys='+keys.join(','),null,false,imageOpts);
    if (res?.code!==0) {imageById('config-state').textContent=lfErrorText(res);return;}
    configs=res.data;
    keys.forEach(k=>{
      const row=configs[k];
      imageById('active-'+k).textContent=row.active??'未配置';
      imageById('version-'+k).textContent='生效版本 '+(row.active_version??'未配置')+'　'+(row.has_draft?'已保存草稿 '+row.draft_version:'无已保存草稿');
      if (!preserve.has(k)) editor(k).value=row.has_draft?row.draft:row.active??'';
    });
    imageById('config-state').textContent=write?(dirty.size?'有未保存修改':''):'只读';
    if (request) fields.dispatchEvent(new Event('config-loaded'));
  }
  if (request) {
    editor(keys[0]).readOnly = true;
    mountImageRequestDebug({write, dirty, config: () => configs[keys[0]]});
  }
  await loadConfig();
  if (request && write) editor(keys[0]).readOnly = false;
  if (!write) return;
  keys.forEach(k=>editor(k).addEventListener('input',()=>{dirty.add(k);imageById('config-state').textContent='有未保存修改';}));
  window.addEventListener('beforeunload',e=>{if(dirty.size){e.preventDefault();e.returnValue='';}});
  let saving=false;
  async function change(action) {
    if(saving) return;
    const values = Object.fromEntries(keys.map(k=>[k,editor(k).value]));
    for (const k of keys) {
      if (action==='discard') break;
      const v=values[k];
      if (!v.trim() || (k===keys[1] && !/^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$/.test(v)) ||
          (!request && k===keys[0] && /\{\{\s*[\w.]+\s*\}\}/.test(v))) {
        imageById('config-feedback').textContent=request?'生图请求模板不能为空':k===keys[0]?'Prompt 不能为空，变量通过用户消息 JSON 提供。':'模型标识格式无效';
        editor(k).focus();return;
      }
    }
    saving=true;
    if (request) {
      editor(keys[0]).readOnly=true;
      fields.dispatchEvent(new Event('config-changing'));
    }
    try {
      const succeeded=new Set();
      await lfWriteItems(keys,k=>values[k],action,imageById('config-feedback'),k=>{succeeded.add(k);dirty.delete(k);});
      await loadConfig(new Set(keys.filter(k=>!succeeded.has(k))));
      return succeeded.size===keys.length;
    } finally {saving=false;if(request)editor(keys[0]).readOnly=false;}
  }
  const leave=document.createElement('dialog');
  leave.innerHTML='<h3>有未保存的修改</h3><p>离开前可保存此用途的草稿。</p><div class="image-actions"><button class="btn btn-primary" id="leave-save">保存后离开</button><button class="btn btn-default" id="leave-discard">放弃修改并离开</button><button class="btn btn-default" id="leave-stay">继续编辑</button></div>';
  mount.append(leave);
  let destination=null;
  const go=()=>{dirty.clear();leave.close();location.assign(destination);};
  imageById('leave-stay').onclick=()=>leave.close();
  imageById('leave-discard').onclick=go;
  imageById('leave-save').onclick=async()=>{if(await change('save'))go();else leave.close();};
  document.addEventListener('click',e=>{
    if(!dirty.size)return;
    const link=e.target.closest('a[href],.menu-item[onclick]');
    if(!link)return;
    const menu=link.getAttribute('onclick')?.match(/navigateAdminPage\('([^']+)'\)/);
    const href=menu?'/admin/pages/'+menu[1]:link.getAttribute('href');
    if(!href)return;
    e.preventDefault();e.stopImmediatePropagation();destination=href;leave.showModal();
  },true);
  imageById('cfg-save').onclick=()=>change('save');
  imageById('cfg-publish').onclick=()=>showConfirmInput('发布'+imageTitles[purpose],
    (request?'本次发布的模板将用于后续正式生图。':'文本模型 · '+imageEscape(editor(keys[1]).value))+'<details><summary>查看本次 Prompt</summary>'+
    imagePre(editor(keys[0]).value)+'</details>','确认发布',()=>change('publish'));
  imageById('cfg-discard').onclick=()=>showConfirm(request?'丢弃已保存的生图请求模板草稿？':'丢弃此用途已保存的 Prompt 和模型草稿？',()=>change('discard'));
  if (request) return;
  const pid=imageById('trial-post'), source=imageById('trial-source'), list=imageById('trial-history'), status=imageById('trial-status');
  pid.value=initialPost||'';
  const candidates=await adminRequest('GET','/api/admin/feed/posts?size=100',null,false,imageOpts);
  if(candidates?.code===0) {
    for(const post of candidates.data.list) {
      const option=document.createElement('option');option.value=String(post.id);
      option.label=String(post.content_text).slice(0,45);imageById('trial-candidates').append(option);
    }
  }
  function rememberTrial(id, batch = source.value) {
    lastTrial=id;
    const u=new URL(location.href);
    if(params.get('from')==='record') {
      u.searchParams.set('return_post',originPost);if(originBatch)u.searchParams.set('return_batch',originBatch);
    }
    if(pid.value)u.searchParams.set('post',pid.value);
    if(batch)u.searchParams.set('batch',batch);else u.searchParams.delete('batch');
    if(id) u.searchParams.set('trial',id);
    else u.searchParams.delete('trial');
    history.replaceState(null,'',u);
  }
  async function result(id) {
    clearTimeout(progressTimer);
    imageById('trial-result').replaceChildren();
    if(!id) return;
    const token=selectionToken, res=await adminRequest('GET',imageTraceURL(pid.value,id),null,false,imageOpts);
    if(token!==selectionToken || lastTrial!==id)return;
    if(res?.code===0 && res.data.record?.kind==='trial') {
      pendingTrial=!res.data.record.closed_at;
      imageById('trial-run').disabled=pendingTrial;
      if(pendingTrial) progressTimer=setTimeout(()=>{if(token===selectionToken && lastTrial===id)result(id);},1000);
    }
    imageById('trial-result').innerHTML=res?.code===0 && res.data.record?.kind==='trial'?imageComparison(res.data):imageEscape(lfErrorText(res));
  }
  async function context(bid) {
    const token=++selectionToken;
    clearTimeout(progressTimer);selectedDoc=null;pendingTrial=false;
    imageById('trial-input').replaceChildren();imageById('trial-parameters').replaceChildren();
    imageById('trial-context').textContent='';source.replaceChildren();list.replaceChildren();imageById('trial-result').replaceChildren();
    imageById('trial-run').disabled=true;
    if(!pid.value){status.textContent='请输入目标帖子 ID';return;}
    const res=await adminRequest('GET',imageTraceURL(pid.value,bid),null,false,imageOpts);
    if(token!==selectionToken)return;
    if(res?.code!==0){status.textContent=lfErrorText(res);return;}
    selectedDoc=res.data;
    const d=res.data, b=d.record, s=d.selected_summary, current=s.legacy_source==='legacy_ai';
    status.textContent='';
    const inputType=s.image_type || s.legacy_trial_type;
    const allowed=!!b || (d.origin && !['uploaded_media','video'].includes(s.reason)) || current;
    source.innerHTML=imageOptions(d.formal.length?d.formal.map(id=>[id,id]):[['',current?'当前正文':'无正式批次']],b?.id);
    imageById('trial-context').textContent=current?'当前正文试跑／无原正式输入与结果'+(inputType?' · '+imageLabel(inputType):''):!allowed?imageLabel(s.reason):'正式输入快照 · 目标 '+s.target+' · '+(s.image_type?imageLabel(s.image_type):'类型待确定');
    const facts=b?.inputs || d.origin?.facts;
    imageById('trial-input').innerHTML=imagePre(facts?{text:facts.text,target:facts.target,scene:facts.scene}:d.current_text);
    imageById('trial-parameters').innerHTML=(current?'<label>本次试跑张数<input type="number" class="form-control" id="trial-n" min="0" max="4"></label>':'')+
      (!route && allowed && !inputType?'<label>本次提炼类型<select class="form-control" id="trial-type">'+imageOptions([['','请选择'],...['selfie','daily','scenery','emotion'].map(k=>[k,imageLabel(k)])])+'</select></label>':'');
    imageById('trial-run').disabled=!allowed;
    imageById('trial-preview').disabled=!allowed;
    list.innerHTML=imageOptions([['','选择已保存的试跑'],...d.trials.map(id=>[id,id])],lastTrial);
    if(lastTrial && d.trials.includes(lastTrial)) await result(lastTrial);
  }
  pid.onchange=()=>{rememberTrial(null,'');context();};
  source.onchange=()=>{const id=source.value;rememberTrial(null);context(id);};
  list.onchange=()=>{rememberTrial(list.value);result(list.value);};
  imageById('trial-refresh').onclick=()=>context(source.value);
  async function run(preview) {
    if(trialBusy || (!preview && pendingTrial))return;
    if(dirty.size){status.textContent='有未保存的修改，请先保存草稿';return;}
    if(!selectedDoc || String(selectedDoc.post_id)!==pid.value){await context();if(!selectedDoc)return;}
    const body={purpose}, selected=source.value, n=imageById('trial-n'), type=imageById('trial-type');
    if(selected)body.source_batch_id=selected;
    if(n?.value)body.target=Number(n.value);
    if(type?.value)body.image_type=type.value;
    trialBusy=true;imageById('trial-run').disabled=true;
    const target=pid.value, token=selectionToken;
    try {
      const res=await adminRequest('POST','/api/admin/feed/posts/'+target+'/image-trials'+(preview?'/preview':''),body,false,imageOpts);
      if(token!==selectionToken)return;
      if(res?.code!==0){status.textContent=lfErrorText(res);return;}
      if(preview){imageById('trial-input').innerHTML=imagePre(res.data.snapshot);status.textContent='已读取已保存草稿与本次输入';return;}
      rememberTrial(res.data.id);status.textContent='已受理文本试跑 '+lastTrial;await context(selected);
      status.textContent='已受理文本试跑 '+lastTrial+'，可刷新记录查看进度';
    } finally {trialBusy=false;if(selectedDoc)imageById('trial-run').disabled=pendingTrial;}
  }
  imageById('trial-preview').onclick=()=>run(true);imageById('trial-run').onclick=()=>run(false);
  await context(initialBatch);
}
