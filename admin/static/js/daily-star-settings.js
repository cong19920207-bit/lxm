(() => {
  const S=StarAdmin,{e,btn,params}=S;
  const {label,configs}=DAILY_STAR_SECTIONS[S.section];
  if(!configs)return;
  const navIcons={switches:'🎛️',schedule:'🕰️',fixed:'📐','model-public':'☀️','model-personal':'💌',
    'template-fallback':'💡','template-blessing':'🕯️'};
  const names={enabled:'总开关',zodiac:'星座',tarot:'塔罗',wish:'心愿',pregenerate_at:'北京时间预生成时刻',timeout_seconds:'超时秒数',extra_retries:'额外重试次数',
    model:'模型',prompt:'提示词',max_tokens:'输出 Token 上限',thinking:'思考模式',text:'固定文案'};
  const path=Object.hasOwn(configs,params.get('config'))?params.get('config'):Object.keys(configs)[0];
  const title=S.section==='prompts'?configs[path]+'提示词':configs[path];
  let state,dirty=false,usingSuggestion=false;
  const type=()=>path.split('-')[0], api=()=>'/config/'+path;
  function switchAction(k,old,value){
    if(k!=='enabled')return 'switch.sub';
    return value!==old?(value?'switch.open':'switch.close'):(S.has('switch.open')?'switch.open':'switch.close');
  }
  function editAction(k){
    if(type()==='switches')return k==='enabled'?switchAction(k,state.current.enabled,state.current.enabled):'switch.sub';
    return type()==='schedule'?'schedule.edit':type()==='model'?'model.edit':'template.edit';
  }
  function canEdit(k){return !(type()==='switches'&&k==='enabled'&&!state.current.enabled&&!S.has('switch.open'))&&S.has(editAction(k));}
  function renderField(k,value){
    if(!canEdit(k)){
      const style=k==='prompt'||k==='text'?'star-value star-config-copy':'star-value';
      return '<div class="'+style+'"><strong>'+e(names[k])+'</strong><span>'+e(display(value))+'</span></div>';
    }
    if(type()==='switches')return S.field(k,names[k],value,null,{true:'开',false:'关'});
    if(k==='model')return S.field(k,names[k],value,null,Object.fromEntries(state.capability.models.map(x=>[x,x])));
    if(k==='thinking')return S.field(k,names[k],value,null,{default:'跟随模型',on:'开启',off:'关闭'});
    return S.field(k,names[k],value,k==='pregenerate_at'?'time':k==='text'||k==='prompt'?'textarea':'number');
  }
  function form(){
    const entries=S.values(document.getElementById('star-config-fields'));
    const value={...(usingSuggestion?state.suggested:state.draft||state.current)};
    for(const [k,v] of Object.entries(entries))value[k]=type()==='switches'?v==='true':
      ['max_tokens','timeout_seconds','extra_retries'].includes(k)?(v===''?null:Number(v)):v;
    if(type()==='switches')for(const k of Object.keys(state.current))if(!canEdit(k))value[k]=state.current[k];
    return value;
  }
  function impact(data){
    if(data.next_run)return '下次执行（北京时间） '+S.time(data.next_run)+'，目标业务日 '+data.target_day;
    if(data.retained)return '开放 '+(Object.keys(data.open).filter(k=>data.open[k]).map(k=>names[k]).join('、')||'无')+'。保留 '+data.retained.join('、');
    if(data.purpose)return data.purpose+' · '+(data.preview.text||data.preview.theme||'待填写');
    return '';
  }
  function display(value){
    if(typeof value==='boolean')return value?'开':'关';
    return value??'—';
  }
  async function load(){
    dirty=false;usingSuggestion=false;state=await S.request('/config/'+(path==='fixed'?'switches':path));
    const model=type()==='model',template=type()==='template';
    const head=S.nav(label,configs,path,k=>S.url({config:k}),navIcons);
    if(path==='fixed'){S.set(head+S.card(title,S.table(['项目','固定值'],Object.entries(state.fixed).map(([k,v])=>[e(k),e(v)]))));return;}
    const fields=type()==='switches'?['enabled','zodiac','tarot','wish']:type()==='schedule'?['pregenerate_at','timeout_seconds','extra_retries']:
      model?['prompt','model','thinking','max_tokens','extra_retries']:['text'];
    const val={...(model?{model:'deepseek-v4-pro',thinking:'default',max_tokens:512,extra_retries:1}:{}),...state.current,...state.draft};
    const writable=fields.find(canEdit), edit=writable?editAction(writable):null;
    const pending=state.draft_version!=null;
    let publish=type()==='switches'?edit:type()==='schedule'?'schedule.publish':model?'model.publish':'template.publish';
    if(type()==='switches'&&pending){const changes=Object.keys(state.changed);const unavailable=changes.some(k=>!S.has(switchAction(k,state.current[k],val[k])));
      if(unavailable)publish=null;else if(changes.includes('enabled'))publish=switchAction('enabled',state.current.enabled,val.enabled);}
    const trial=state.trials?.some(t=>t.passed),blocked=!pending?'请先保存草稿':model&&!state.capability.available?'模型连接暂不可用':model&&!trial?'当前草稿需先试跑通过':
      template&&state.draft_state!=='reviewed'?'请先审核当前模板':'';
    const versions='<div class="star-tools">'+S.badge('active','当前生效 v'+state.active_version)+
      (pending?S.badge('draft','草稿 v'+state.draft_version):S.badge('empty','暂无草稿'))+'</div>';
    const impactText=impact(state.impact);
    const actions=(edit?btn(edit,'保存草稿','save','','primary'):'')+(template?btn('template.edit','载入项目原创候选文案','suggested'):'')+
      (model?btn('model.run','试跑当前草稿','trial',!pending?'请先保存草稿':!state.capability.available?'模型连接暂不可用':''):'')+
      (template?btn('template.edit','审核模板','review',!pending?'请先保存草稿':''):'')+
      (publish?btn(publish,'发布配置','publish',blocked):'');
    const formBody='<div class="star-meta"><span>最近生效（北京时间） '+e(S.time(state.effective_at))+'</span><span>操作人 '+e(state.updated_by??'—')+'</span></div>'+
      '<div id="star-config-fields" class="star-fields star-block-end">'+fields.map(k=>renderField(k,val[k])).join('')+'</div>'+
      (model?'<p class="star-callout"><strong>可用变量</strong>'+e(state.variables.join('、'))+'。样例 '+(path==='model-personal'?'虚构话题「练习画画」':'公开天象与白羊座')+'</p>':'')+
      (impactText?'<p id="star-impact" class="star-callout"><strong>生效影响</strong>'+e(impactText)+'</p>':'')+
      (actions?'<div class="star-actions star-block-end">'+actions+'</div>':'');
    S.set(head+S.card(title,formBody,versions)+
      (state.trials?.length?S.card('试跑记录',S.table(['试跑结果','样本','耗时','输入 / 输出 Token'],state.trials.map(t=>[S.badge(t.passed?'success':'failed',t.passed?'通过':'失败'),e(t.sample_type),e(t.elapsed_ms)+' ms',e(t.input_tokens??'缺失')+' / '+e(t.output_tokens??'缺失')]))):'')+
      '<details><summary>当前生效值与已存草稿差异</summary>'+S.table(['配置','生效','草稿'],fields.map(k=>[e(names[k]),e(display(state.current[k])),e(display(state.draft?.[k]))]))+'</details>'+
      '<details><summary>配置历史与恢复</summary>'+S.table(['版本','状态','生效时间（北京时间）','操作'],state.history.map(v=>[e(v.version),S.badge(v.state),e(S.time(v.effective_at)),
        edit?btn(edit,'恢复为新草稿','restore:'+v.version):'—']))+'</details><div id="star-config-feedback"></div>');
    document.getElementById('star-config-fields').addEventListener('input',()=>{dirty=true;});
  }
  async function action(key){
    if(key==='suggested'&&state.suggested){
      document.querySelector('[data-field=text]').value=state.suggested.text;
      usingSuggestion=true;
      dirty=true;
      S.note('原创候选已载入，保存草稿后可送审');
      return;
    }
    if(key==='compare'){const latest=await S.request(api());document.getElementById('star-config-feedback').innerHTML='<h3>服务器最新修订 '+e(latest.revision)+'</h3>'+
      S.table(['字段','服务器草稿'],Object.entries(latest.draft||latest.current).map(([k,v])=>[e(names[k]||k),e(v)]));return;}
    let value={},target=state.draft_version,verb=key,confirmation={reason:'routine'};
    if(key==='save'){value=form();target=state.revision+1;}
    else if(key.startsWith('restore:')){verb='restore';value={source:Number(key.slice(8))};target=state.revision+1;}
    else if(dirty)throw Error('请先保存当前输入，再操作指定草稿');
    if(key==='publish'||key==='review'){confirmation=await S.confirm(key==='publish'?'发布配置':'审核模板',title+' · v'+state.active_version+' → v'+target+'。'+impact(state.impact),{model:key==='publish'&&type()==='model'});if(!confirmation)return;}
    try{const r=await S.write(api()+'/'+verb,state.revision,target,value,confirmation);S.receipt(r);await load();
      if(r.trial)S.note('试跑'+(r.trial.passed?'通过':'失败')+' · '+r.trial.elapsed_ms+' ms');
      if(r.observation)document.getElementById('star-config-feedback').innerHTML='<a href="'+e(r.observation.url)+'">前往运行与记录，观察下一次实际生成</a>';}
    catch(error){document.getElementById('star-config-feedback').innerHTML=btn(null,'载入最新配置比较','compare');throw error;}
  }
  S.pages[S.section]={load,action};
})();
