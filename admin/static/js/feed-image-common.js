/* 朋友圈后台配置、配图记录与试跑共用显示。 */
const imageTitles = {
  request:'生图请求 Prompt', image_debug:'独立生图调试', image_retry:'仅重试生图', source_changed:'原帖已变更，重试结果保存在本批次',
  route:'配图分类路由', person_single:'人物单张提炼', person_group:'人物组图提炼',
  env_single:'环境单张提炼', env_group:'环境组图提炼', scheduled:'自动任务', admin_text:'后台文字发帖',
  admin_ai:'后台 AI 生成', direct:'直接正文', generated:'生成正文', automatic:'自动选型', manual:'人工指定',
  provided:'已提供原描述', not_applicable:'描述不适用', not_recorded:'未记录', person:'人物', environment:'环境',
  selfie:'人物自拍', daily:'日常物件', scenery:'地点风景', emotion:'环境情绪', extract:'画面提炼', image:'生图',
  auto_zero:'自动任务抽到零张', manual_unchecked:'手动未勾选', uploaded_media:'上传已有媒体，本专项不适用',
  video:'视频帖，本专项不适用', unknown:'无历史记录／原因未知', route_failed:'路由失败', extract_failed:'提炼失败',
  images_failed:'图片全部失败', provider_unconfirmed:'供应商结果未确认，批次已收尾', partial:'部分成功',
  complete:'全部成功', success:'成功', exhausted:'重试耗尽', closed:'已收尾', formal:'正式批次', trial:'文本试跑',
  pending:'待执行', running:'处理中', skipped:'无需执行', awaiting_provider:'等待供应商接入', config_missing:'缺少生效配置', invalid_plan:'取景字段中文校验失败',
  upstream_route_failed:'未执行，上游路由失败', upstream_extract_failed:'未执行，上游提炼失败', save_failed:'结果保存失败',
  stored:'已转存', download_failed:'下载失败', compress_failed:'压缩失败', upload_failed:'上传失败',
  provider_failed:'供应商失败', formal_snapshot:'正式输入快照', current_text:'当前正文试跑／无原正式输入与结果',
  ready:'就绪', generating:'生成中', failed:'失败', origin_only:'仅有建帖来源记录', no_history:'无历史记录',
  explicit:'显式张数', zero_weights:'有图张数权重全零', manual_weights:'后台有图权重', scheduled_weights:'自动任务权重',
  formal_route:'正式路由', trial_selected:'试跑指定', legacy_type:'既有类型'
};
const imageOpts = {silentErrorToast:true,returnErrorResponse:true,returnAuthError:true,returnHttpStatus:true};
const imageLabel = k => k == null ? '未记录' : (imageTitles[k] || k);
const imageById = id => document.getElementById(id);
function imageEscape(value) {
  return String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
function imageJson(value) { return value == null ? '未记录' : typeof value === 'string' ? value : JSON.stringify(value,null,2); }
function imagePre(value) { return '<pre>'+imageEscape(imageJson(value))+'</pre>'; }
function imageURL(file, params) {
  const url = new URL(file,location.href);
  for (const [key,value] of Object.entries(params)) if (value != null && value !== '') url.searchParams.set(key,value);
  return url.pathname+url.search;
}
function imageOptions(items, selected) {
  return items.map(([value,label]) => '<option value="'+imageEscape(value)+'" '+(value === selected ? 'selected':'')+'>'+imageEscape(label)+'</option>').join('');
}
function imageSummary(s) {
  if (!s) return '未记录';
  const source = [s.entry,s.body_source,s.description_state].filter(Boolean).map(imageLabel).join(' · ');
  if (!s.batch_id) return [source,imageLabel(s.reason)].filter(Boolean).join('\n');
  return [source, [s.selection,s.subject,s.image_type].filter(Boolean).map(imageLabel).join(' · '),
    ['route','extract','image'].map((k,i)=>['路由','提炼','生图'][i]+' '+imageLabel(s.stages?.[k])).join(' · ')].filter(Boolean).join('\n');
}
function imageLink(purpose, pid, batch) {
  return imageURL('feed-image-'+purpose.replace(/_/g,'-')+'.html',{post:pid,batch:batch,from:'record'});
}
function imageTraceURL(pid,batch) {
  return '/api/admin/feed/posts/'+encodeURIComponent(pid)+'/image-trace'+(batch?'?batch_id='+encodeURIComponent(batch):'');
}

// 同一页签丢失受理回执或刷新后，沿用原请求号、参数核实，避免重复计费。
function imageActionKey(action, pid, batch) {
  return JSON.stringify(['feed-image-action', getAdminUsername(), action, String(pid), batch]);
}

async function submitSavedImageAction(key, url, data) {
  const saved = sessionStorage.getItem(key);
  const body = saved ? JSON.parse(saved) : {...data, request_id: crypto.randomUUID()};
  sessionStorage.setItem(key, JSON.stringify(body));
  const result = await adminRequest('POST', url, body, false, imageOpts);
  const http = result?.httpStatus || result?.code;
  if ((result?.code === 0 && result.data?.id) || (http >= 400 && http < 500 && http !== 408 && http !== 429)) {
    sessionStorage.removeItem(key);
  }
  return result;
}
function imageComparison(doc, renderResult = imagePre) {
  const rec = doc.record, name = rec.inputs.purpose === 'route' ? 'route' : 'extract';
  const original = rec.inputs.comparison, actual = rec.stages[name];
  const labels={text:'正文',scene:'场景',target:'目标张数',image_type:'图片类型',prompt:'Prompt',model:'模型',
    subjects:'主体候选',environment:'环境候选',ties:'同分取舍',subject:'最终主体',branch:'分支',summary_zh:'画面要点',shared:'共同约束',plans:'逐图计划'};
  const inputFields=['text','scene','target','image_type','prompt','model'];
  const resultFields=name==='route'?['subjects','environment','ties','subject','image_type']:['branch','summary_zh','shared','plans'];
  function comparisonValues(stage, fallback) {
    return {...fallback,...stage?.snapshot?.inputs,prompt:stage?.snapshot?.prompt,model:stage?.snapshot?.model};
  }
  const oldInput=comparisonValues(original,rec.inputs.original_input);
  const newInput=comparisonValues(actual,rec.inputs);
  const changes=(keys,left,right)=>keys.filter(k=>JSON.stringify(left?.[k])!==JSON.stringify(right?.[k])).map(k=>labels[k]);
  function details(stage,values,source){
    const s=stage?.snapshot;
    return '<p>'+imageEscape(source)+' · '+imageEscape(imageLabel(stage?.status))+'</p>'+
      '<p>目标 '+imageEscape(values.target??'未记录')+' · 类型 '+imageEscape(imageLabel(values.image_type))+'</p>'+
      imagePre(values.text)+'<details><summary>场景及模板</summary>'+imagePre(values.scene)+imagePre(s?.prompt)+'</details>'+
      '<p>模型 '+imageEscape(s?.model??'未记录')+' · 模型版本 '+imageEscape(s?.model_version??'未记录')+
      ' · Prompt 版本 '+imageEscape(s?.prompt_version??'未记录')+'</p>';
  }
  const old=rec.inputs.input_source==='current_text'?'无原正式输入与结果':details(original,oldInput,'正式输入快照')+
    (rec.inputs.original_manual_route?'人工指定，原正式任务未执行自动路由':original?.result?renderResult(original.result):'无原结果');
  const status=actual?.status==='exhausted'?'试跑失败':actual?.ended_at?'试跑成功':'试跑中';
  const attempts=actual?.attempts??0;
  const errors={timeout:'请求超时',empty:'模型返回为空',invalid:'模型返回结构无效',request_failed:'模型请求失败',unconfirmed:'请求结果未确认'};
  const error=actual?.result?.last_error;
  return '<p>'+imageEscape(status)+' · '+imageEscape(imageLabel(rec.inputs.purpose))+' · 已发起 '+attempts+
    ' 次文本请求 · 操作人 '+imageEscape(rec.actor)+' · '+imageEscape(rec.created_at)+' UTC</p>'+
    (error?'<p>失败原因 · '+imageEscape(actual.result.validation_error??errors[error]??error)+'</p>':'')+
    '<div class="comparison"><section><h3>原正式结果</h3>'+old+'</section><section><h3>草稿试跑结果</h3>'+
    details(actual,newInput,imageLabel(rec.inputs.input_source))+(actual?.result?renderResult(actual.result):imagePre(status))+'</section></div>'+
    (rec.inputs.original_input?'<p>输入变化 · '+imageEscape(changes(inputFields,oldInput,newInput).join('、')||'无')+'</p>':'')+
    (original?.result && actual?.ended_at?'<p>结果变化 · '+imageEscape(changes(resultFields,original.result,actual.result).join('、')||'无')+'</p>':'')+
    '<details><summary>当时输入、草稿与实际调用</summary>'+imagePre({inputs:rec.inputs,snapshot:actual?.snapshot,attempts:rec.attempts})+'</details>';
}
