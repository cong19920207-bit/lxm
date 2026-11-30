(() => {
  const S=StarAdmin,{e,btn,params}=S;
  const fields={keyword:'关键词',theme:'今日主题',overview:'综合建议',career:'事业',wealth:'财富',relationship:'人际',life:'生活',
    color_name:'幸运色',color_hex:'颜色 HEX',number:'幸运数字',item:'幸运物',do:'宜',avoid:'忌',greeting:'小梦公共寄语',text:'正文'};
  const groups=[
    {title:'主题与寄语',keys:['theme','keyword','overview','greeting']},
    {title:'分项建议',keys:['career','wealth','relationship','life']},
    {title:'幸运提示',keys:['color_name','color_hex','number','item','do','avoid']}
  ];
  const states={empty:'暂无内容',formal:'正式',fallback:'备用',future:'未生效',withdrawn:'已下架'};
  const processes={empty:'未生成',running:'运行中',failed:'生成失败',invalid:'校验失败',draft:'待校验',validated:'可发布草稿',published:'已发布'};
  let detail,day,dirty=false;
  const endpoint=()=>'/content/'+day+'/'+detail.sign;
  const selectedVersion=d=>d.versions.find(v=>v.version===Number(params.get('version'))) || d.versions[0];
  function fieldText(copy,key){
    const value=copy?.[key];
    return Array.isArray(value)?value.join('、'):String(value??'');
  }
  function contentTable(name,columns){
    const comparing=columns.length===2;
    const readingGroups=[...groups,{title:'正文',keys:['text']}];
    const bodies=readingGroups.map(({title,keys})=>{
      const rows=keys.map(key=>{
        const values=columns.map(column=>fieldText(column.copy,key));
        if(values.every(value=>value===''))return '';
        const changed=comparing && columns.every(column=>column.copy!=null) && values[0]!==values[1];
        const cells=values.map((value,i)=>{
          const swatch=key==='color_hex'&&/^#[0-9a-f]{6}$/i.test(value)?'<span class="star-copy-swatch" aria-hidden="true" style="background-color:'+value+'"></span>':'';
          const mobileLabel=comparing?'<span class="star-mobile-column" aria-hidden="true">'+e(columns[i].label)+'</span>':'';
          return '<td>'+mobileLabel+'<span class="star-copy-value">'+swatch+e(value||'—')+'</span></td>';
        }).join('');
        return '<tr'+(changed?' class="star-copy-changed"':'')+'><th scope="row">'+e(fields[key])+
          (changed?'<small class="star-diff-note">有差异</small>':'')+'</th>'+cells+'</tr>';
      }).join('');
      if(!rows)return '';
      const groupHead=title==='正文'?'':'<tr class="star-copy-section"><th scope="rowgroup" colspan="'+(columns.length+1)+'">'+e(title)+'</th></tr>';
      return '<tbody>'+groupHead+rows+'</tbody>';
    }).join('');
    if(!bodies)return '<p class="star-muted">'+(comparing?'暂无可对比的内容':'暂无可预览的内容')+'</p>';
    return '<div class="star-admin-wrap"><table aria-label="'+e(name)+'" class="star-table star-copy-table'+(comparing?' star-copy-compare':'')+'">'+
      '<colgroup><col class="star-field-column">'+columns.map(()=>'<col>').join('')+'</colgroup>'+
      '<thead><tr><th scope="col">字段</th>'+columns.map(c=>'<th scope="col">'+e(c.label)+'</th>').join('')+'</tr></thead>'+bodies+'</table></div>';
  }
  function renderPreview(copy){
    return contentTable('星语内容预览',[{label:'内容',copy}]);
  }
  function versionColumn(label,version){
    return {label:version?label+' v'+version.version:label+'（暂无）',copy:version?.content};
  }
  function showPreview(title,html){
    const heading=document.getElementById('star-preview-title');
    heading.textContent=title;
    document.getElementById('star-preview').innerHTML=html;
    heading.focus({preventScroll:true});
    heading.scrollIntoView({block:'start'});
  }
  function copyGroup(title,keys,value){
    return '<fieldset class="star-copy-group"><legend>'+e(title)+'</legend><div class="star-fields">'+keys.map(key=>{
      const input=Array.isArray(value[key])?value[key].join('、'):value[key]??'';
      const type=key==='number'?'number':['overview','career','wealth','relationship','life','greeting'].includes(key)?'textarea':'text';
      return S.field(key,fields[key],input,type);
    }).join('')+'</div></fieldset>';
  }
  const formValue=()=>{const v=S.values(document.getElementById('star-copy'));
    for(const k of ['do','avoid'])v[k]=v[k].split(/[、，\n]/).map(x=>x.trim()).filter(Boolean);return v;};
  function skyTables(sky){
    if(!sky)return '<p class="star-muted">暂无天象快照</p>';
    const bodies={Sun:'太阳',Moon:'月亮',Mercury:'水星',Venus:'金星',Mars:'火星',Jupiter:'木星',Saturn:'土星'};
    const directions={direct:'顺行',retrograde:'逆行',uncertain:'方向未定'};
    const degree=value=>Number.isFinite(value)?value.toFixed(2)+'°':'—';
    const signs=Object.values(S.signs);
    const positions=Object.entries(sky.positions||{}).map(([body,p])=>[
      e(bodies[body]||body),e(signs[p.sign_index]||'—'),e(degree(p.longitude)),e(sky.match?.houses?.[body]??'—'),e(directions[p.direction]||p.direction||'—')
    ]);
    const aspects=(sky.aspects||[]).map(a=>[e(bodies[a.left]||a.left)+' / '+e(bodies[a.right]||a.right),e(degree(a.angle)),e(degree(a.distance)),e(degree(a.deviation))]);
    const match=sky.match||{};
    const sources=[['月相',sky.phase],['快照匹配规则',match.version],['快照编号',match.snapshot_id],['主要主题',match.primary?.theme],
      ['辅助主题',match.auxiliary?.map(a=>a.theme).filter(Boolean).join('、')]].filter(([,v])=>v!=null&&v!=='');
    return '<div class="star-sky-tables">'+
      (sources.length?S.table(['快照与匹配规则','取值'],sources.map(([label,value])=>[e(label),e(value)])):'')+
      (positions.length?'<section><h3>天体位置</h3>'+S.table(['天体','所在星座','黄经','宫位','运行方向'],positions)+'</section>':'')+
      '<section><h3>天体相位</h3>'+(aspects.length?S.table(['天体组合','相位角','实际夹角','偏差'],aspects):'<p class="star-muted">没有匹配的相位</p>')+'</section>'+
      '<details><summary>查看原始快照</summary><pre>'+e(JSON.stringify(sky,null,2))+'</pre></details></div>';
  }
  function showDetail(d){
    const selected=selectedVersion(d);
    const v=selected?.content||{}, latest=d.versions[0];
    const hasContent=Object.keys(fields).some(key=>fieldText(v,key)!=='');
    const reason=latest?.state==='validated'?'':'请先校验最新草稿';
    const active=d.versions.find(v=>v.version===d.active_version);
    const back=new URLSearchParams(params.get('back')||'');
    const fromRuns=params.get('from')==='runs'&&back.get('section')==='runs';
    const versions=d.versions.map(x=>'<a href="'+e(S.url({version:x.version}))+'"'+(x===selected?' aria-current="page"':'')+
      '>v'+e(x.version)+' '+e(S.label(x.state))+'</a>').join('');
    const summary='<div class="star-meta"><span>草稿修订 '+e(d.revision)+'</span><span>北京时间 12:00 天象</span></div>'+
      (versions?'<nav class="star-subnav star-block-end" aria-label="内容版本">'+versions+'</nav>':'')+
      (selected?'<p class="star-meta"><span>模型 '+e(selected.model_version||'人工')+'</span><span>Prompt '+e(selected.prompt_version||'—')+
        '</span><span>处理时间（北京时间） '+e(S.time(selected.processed_at))+'</span></p>':'');
    const editor=S.has('content.edit')?'<div id="star-copy" tabindex="-1">'+groups.map(g=>copyGroup(g.title,g.keys,v)).join('')+'</div>':'';
    const editing=btn('content.edit','保存新草稿','save','','primary')+btn('content.validate','校验','validate',!latest||!['invalid','draft','validated'].includes(latest.state)?'请选择待校验草稿':'')+
      btn(null,'预览','preview')+btn('content.publish',active?'纠正发布':'发布','publish',reason);
    const management=btn('content.generate','生成此星座草稿','generate')+btn('task.retry','重试此星座','retry')+
      btn('content.repair','历史修复','repair',day>=d.today?'仅适用于历史日期':reason)+btn('content.restore','复核恢复并发布','restore',!d.withdrawn?'当前未下架':reason)+
      btn('content.block',d.blocked?'解除拦截':'人工拦截',d.blocked?'unblock':'block','','caution')+btn('content.withdraw','下架','withdraw',d.withdrawn?'当前已下架':'','caution');
    const editCard=editor?S.card('编辑星语',editor+'<div class="star-actions star-block-end">'+editing+'</div><div id="star-save-feedback"></div>'):'';
    const previewTools=editor?(hasContent?'<a class="star-edit-link" href="#star-copy">编辑星语</a>':''):editing;
    const previewCard='<section class="star-card"><div class="star-card-head"><h2 id="star-preview-title" tabindex="-1">内容预览</h2>'+
      previewTools+'</div><div id="star-preview">'+renderPreview(v)+'</div></section>';
    const compareName='生效版与所选版本对比';
    const comparison='<details><summary>'+compareName+'</summary>'+
      contentTable(compareName,[versionColumn('生效版',active),versionColumn('所选版本',selected)])+'</details>';
    S.set('<a class="star-back" href="'+e(fromRuns?'/admin/pages/daily-star.html?'+back:S.url({item:null,version:null}))+'">'+(fromRuns?'返回运行筛选':'返回每日内容列表')+'</a>'+
      S.card(S.signs[d.sign]+' · '+day,summary,'<div class="star-tools">'+S.badge(d.front,'前台 · '+S.label(d.front))+(d.blocked?S.badge('restricted','已人工拦截'):'')+'</div>')+
      (hasContent?previewCard+comparison+editCard:editCard+previewCard+comparison)+
      (management?S.card('生成与内容管理','<div class="star-actions">'+management+'</div>'):'')+
      '<details><summary>天象、规则和版本来源</summary>'+skyTables(d.sky)+'</details>'+
      '<details><summary>操作记录</summary>'+(d.audit.length?S.table(['操作','原因','时间（北京时间）','操作号'],d.audit.map(a=>[e(a.action),e(a.reason),e(S.time(a.recorded_at)),e(a.operation_id)])):'<p class="star-muted">暂无操作记录</p>')+'</details>');
    document.getElementById('star-copy')?.addEventListener('input',()=>dirty=true);
  }
  async function load(){
    const args=new URLSearchParams();for(const key of ['day','sign','front','state'])if(params.get(key))args.set(key,params.get(key));
    const data=await S.request('/content?'+args);day=data.day;const sign=params.get('item');
    if(sign){detail=await S.request('/content/'+day+'/'+encodeURIComponent(sign));detail.today=data.today;dirty=false;showDetail(detail);return;}
    detail=null;
    const filters='<div class="star-filters star-filters-content">'+S.field('day','目标业务日',day,'date')+S.field('sign','星座',params.get('sign'),null,{'':'全部',...S.signs})+
      S.field('front','前台状态',params.get('front'),null,{'':'全部',...states})+S.field('state','生成结果',params.get('state'),null,{'':'全部',...processes})+
      '<div class="star-actions">'+btn(null,'筛选','filter','','primary')+btn(null,'今天','today')+btn(null,'明天','tomorrow')+'</div></div>';
    const rows=data.rows.map(r=>[
      S.signName(r.sign),S.badge(r.front)+(r.blocked?' '+S.badge('restricted','人工拦截'):''),
      S.badge(r.state,processes[r.state]||S.label(r.state)),e(r.active_version?'v'+r.active_version:'—'),e(r.latest_version?'v'+r.latest_version:'—'),
      '<a href="'+e(S.url({day,item:r.sign}))+'" aria-label="'+e(S.signs[r.sign])+'详情">详情</a>']);
    const results=rows.length?S.table(['星座','前台状态','处理状态','生效版本','最新版本','操作'],rows,true):'<p class="star-empty">没有符合条件的记录</p>';
    const actions='<div class="star-actions">'+btn('task.retry','预览整日重试','retry')+btn('content.generate','生成整日草稿','generate')+'</div>';
    S.set(S.card('筛选条件',filters)+S.card('星座内容',results,'<div class="star-tools"><span class="star-muted">共 '+rows.length+' 个星座</span>'+actions+'</div>'));
    S.panel.dataset.today=data.today;
  }
  async function action(key){
    if(key.startsWith('receipt:'))return S.showBatch(key.slice(8));
    if(key==='filter')return S.filters(S.values());
    if(['today','tomorrow'].includes(key)){const d=new Date(S.panel.dataset.today+'T12:00:00Z');if(key==='tomorrow')d.setUTCDate(d.getUTCDate()+1);return S.filters({day:d.toISOString().slice(0,10)});}
    if(['retry','generate'].includes(key))return S.batchPreview(day,key,detail?.sign);
    if(key==='compare'){
      const server=await S.request(endpoint()),name='当前输入与服务器版本对比';
      showPreview(name,contentTable(name,[{label:'当前输入',copy:formValue()},versionColumn('服务器最新版本',server.versions[0])]));
      return;
    }
    if(key==='preview'){
      showPreview(dirty?'当前输入预览':'内容预览',renderPreview(dirty?formValue():selectedVersion(detail)?.content));
      return;
    }
    let target=detail.latest_version, verb=key, value={}, confirm={reason:'content_review'};
    if(key==='save'){value=formValue();value.number=Number(value.number);target++;}
    else if(key==='validate'){if(dirty)throw new Error('请先保存当前输入');}
    else{
      if(dirty)throw new Error('请先保存草稿，再操作指定版本');
      if(['block','unblock','withdraw'].includes(key))target=detail.active_version||0;
      if(key==='publish'&&detail.active_version)verb='correct';
      confirm=await S.confirm('确认'+({publish:'发布',block:'拦截',unblock:'解除拦截',withdraw:'下架',restore:'复核恢复并发布',repair:'历史修复'}[key]||'操作'),
        S.signs[detail.sign]+' · '+day+' · 目标 v'+target+' · '+(day>detail.today?'目标日北京时间零点起生效':'确认后立即处理'));
      if(!confirm)return;
    }
    try{const r=await S.write(endpoint()+'/'+verb,detail.revision,target,value,confirm);S.receipt(r);await load();
      if(r.fields?.length)S.note('校验未通过，请核对 '+r.fields.join('、'));}
    catch(error){if(key==='save'){document.getElementById('star-save-feedback').innerHTML=btn(null,'载入服务器版本比较','compare');}throw error;}
  }
  S.pages.content={load,action};
})();
