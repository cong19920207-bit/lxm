function imagePublication(d) {
  const states = {public:'已公开', hidden:'已隐藏', scheduled:'待公开', processing:'生成中，未公开', unpublished:'未公开'};
  return states[d.publication_state] || (d.public ? '已公开' : '未公开');
}

const imageCreateState = {};
function resetImageForm(mode) {
  const previous=imageCreateState[mode];
  if(previous?.sending || previous?.unknown)return;
  imageCreateState[mode]={};
  imageById(mode+'-need-image').checked=false;
  imageById(mode+'-image-type').value='';imageById(mode+'-image-type').disabled=true;
  imageById(mode+'-feedback').textContent='';
  imageById(mode+'-modal-submit').disabled=false;
}
function submitFeedback(mode,text,action,label) {
  const el=imageById(mode+'-feedback');el.textContent=text;
  if(action){
    const btn=document.createElement('button');btn.className='btn btn-default';btn.textContent=label;
    btn.onclick=action;el.append(' ',btn);
  }
}
async function postProgress(mode,pid,bid) {
  const state=imageCreateState[mode];
  const ticket=state.progressTicket=(state.progressTicket || 0)+1;
  const res=await adminRequest('GET',imageTraceURL(pid,bid),null,false,imageOpts);
  if(imageCreateState[mode]!==state || state.progressTicket!==ticket)return;
  if(res?.code!==0){submitFeedback(mode,'帖子 #'+pid+' 已创建，进度读取失败。',()=>postProgress(mode,pid,bid),'只读回查');return;}
  const d=res.data,s=d.selected_summary;
  const stages = {route_failed:'分类路由', extract_failed:'画面提炼', images_failed:'生图'};
  let result = imageLabel(s.reason);
  if (s.batch_id) {
    if (stages[s.outcome]) result = '配图失败 · '+stages[s.outcome];
    else if (s.outcome) result = imageLabel(s.outcome);
    else result = '配图处理中 · '+imageLabel(s.current_stage || s.status);
  }
  const parts = ['帖子 #'+pid+' 已创建',result];
  if (s.batch_id) {
    parts.push('目标 '+s.target+'／成功 '+s.successful,imageLabel(s.selection));
    if (s.image_type) parts.push(imageLabel(s.image_type));
    if (s.branch) parts.push(imageLabel(s.branch));
  }
  parts.push(imagePublication(d),'计划 '+formatWallClock(d.scheduled_publish_time));
  submitFeedback(mode,parts.join(' · '),()=>postProgress(mode,pid,bid),'刷新进度');
}
async function submitImagePost(mode) {
  const state=imageCreateState[mode] || (imageCreateState[mode]={}), btn=imageById(mode+'-modal-submit');
  if(state.sending || state.unknown || state.id)return;
  const direct=mode==='upload', text=imageById(direct?'up-content':'ai-description').value;
  if(!text.trim()){submitFeedback(mode,direct?'请填写最终正文':'请填写创作描述');return;}
  const prefix=direct?'up':'ai', body=direct?{mode,content_text:text,hashtags:parseHashtags(imageById('up-hashtags').value)}:{mode:'ai_generate',description:text};
  const fields=direct?{emotion:'up-emotion'}:{city:'ai-city',venue_type:'ai-venue',category:'ai-category'};
  for(const [key,id] of Object.entries(fields))if(imageById(id).value.trim())body[key]=imageById(id).value.trim();
  const scheduled=fromDatetimeLocal(imageById(prefix+'-sched').value);if(scheduled)body.scheduled_publish_time=scheduled;
  if(imageById(mode+'-need-image').checked){
    body.image_enabled=true;
    const type=imageById(mode+'-image-type').value;body.selection=type?'manual':'auto';if(type)body.image_type=type;
  }
  body.request_id=crypto.randomUUID();
  sessionStorage.setItem(imageStorageKey(mode),JSON.stringify({unknown:true}));
  state.sending=true;btn.disabled=true;submitFeedback(mode,direct?'正在创建帖子…':'正在生成正文并创建帖子…');
  try{
    const res=await adminRequest('POST','/api/admin/feed/posts',body,false,{...imageOpts,timeoutMs:120000});
    if(!res || res.httpStatus>=500 || res.code===401 || (res.code===0 && !res.data?.id)){
      state.unknown=true;
      sessionStorage.setItem(imageStorageKey(mode),JSON.stringify({unknown:true}));
      restoreImageReceipt(mode);
      submitFeedback(mode,'结果待核实。请按正文及计划时间核对帖子列表。',()=>{closeModal(mode+'-modal');loadPosts();},'查看列表');
      return;
    }
    if(res.code!==0){sessionStorage.removeItem(imageStorageKey(mode));submitFeedback(mode,lfErrorText(res));return;}
    state.id=res.data.id;state.batch=res.data.batch_id;
    sessionStorage.setItem(imageStorageKey(mode),JSON.stringify({id:state.id,batch:state.batch}));
    restoreImageReceipt(mode);
    submitFeedback(mode,'帖子 #'+state.id+' 已创建 · '+(res.data.batch_id?'配图处理中 · '+imageLabel(res.data.current_stage):'已保存')+' · '+imagePublication(res.data));
    currentPage=1;loadPosts();await postProgress(mode,state.id,state.batch);
  } finally{state.sending=false;btn.disabled=!!(state.id||state.unknown);}
}
function imageStorageKey(mode){return 'feed-image-create/'+getAdminRole()+'/'+getAdminUsername()+'/'+mode;}
function restoreImageReceipt(mode) {
  let item;try{item=JSON.parse(sessionStorage.getItem(imageStorageKey(mode)));}catch{return;}
  if(!item)return;
  const note=imageById('image-receipt'), line=document.createElement('div');
  note.querySelector('[data-receipt='+mode+']')?.remove();line.dataset.receipt=mode;note.append(line);
  const btn=document.createElement('button');btn.className='btn btn-default';line.append(btn);
  if(item.id){
    btn.textContent='回查已创建帖子 #'+item.id;btn.onclick=()=>openImageRecord(item.id,item.batch);
  }else if(item.unknown){
    imageCreateState[mode]={unknown:true};
    btn.textContent='结果待核实 · 查看帖子列表';btn.onclick=()=>{currentPage=1;loadPosts();};
  }
  const clear=document.createElement('button');clear.className='btn btn-link';clear.textContent=item.unknown?'已核实，关闭提示':'关闭提示';
  clear.onclick=()=>{sessionStorage.removeItem(imageStorageKey(mode));imageCreateState[mode]={};line.remove();};line.append(clear);
}
