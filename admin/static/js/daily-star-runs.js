(() => {
  const S=StarAdmin,{e,btn,params}=S;
  const views={summary:'业务统计',tasks:'公共任务与生成观察',audit:'星语审计',debug:'私人元数据排错'};
  const navIcons={summary:'📶',tasks:'🛰️',audit:'🧾',debug:'🩺'};
  const groupNames={public:'公共生成',personal:'个人生成',trial:'显式试跑'};
  const current=Object.hasOwn(views,params.get('view'))?params.get('view'):params.has('prompt_version')?'tasks':'summary';
  let day;
  const val=x=>x==null?'—':String(x);
  function rate(r){return r?.rate==null?'—':r.numerator+' / '+r.denominator+'（'+(100*r.rate).toFixed(1)+'%）';}
  const query=(keys,obj=params)=>{
    const q=new URLSearchParams();for(const k of keys)if(obj.get(k))q.set(k,obj.get(k));return q;
  };
  function observed(data){
    if(data.period)return StarUsage.render(data);
    const participation=[['登录模块访问占比',data.visit],['游客设备访问占比',data.guests],['抽牌参与率',data.participation],['个人生成成功率',data.personal.success_rate]];
    const returns=[['登录用户次日回访率',data.return_d1],['登录用户第 7 日回访率',data.return_d7],['游客次日回访',data.guest_return_d1],['游客第 7 日回访',data.guest_return_d7]];
    const rateTable=metrics=>S.table(['指标','分子 / 分母（占比）'],metrics.map(([label,value])=>[e(label),e(rate(value))]));
    const coverage=S.table(['前台状态','星座数','星座'],Object.entries(data.coverage).map(([k,signs])=>[
      S.badge(k,k==='fallback'?'可用备用':S.label(k)),e(signs.length),e(signs.map(s=>S.signs[s]).join('、')||'—')]));
    const usage=S.table(['用途','请求数','输入 Token','输出 Token','缺用量次数','估算金额'],Object.entries(data.usage).map(([k,v])=>[
      e(groupNames[k]),e(v.requests),e(v.input_tokens??'缺失'),e(v.output_tokens??'缺失'),e(v.missing_usage),v.cost?e(v.cost.currency+' '+v.cost.amount+' · '+v.cost.basis):'—']));
    const personal=S.table(['触发账号日','成功','失败','降级'],[[e(data.personal.triggered),e(data.personal.success),e(data.personal.failed),e(data.personal.fallback)]]);
    const events=S.table(['事件','成功次数','去重人数'],Object.entries(data.wishes.events).map(([k,v])=>[e(({create:'创建',realize:'实现',archive:'归档'})[k]||k),e(v.events),e(v.members)]));
    const wishes=S.table(['期待中','已实现','归档','合计'],[['pending','realized','archived','total'].map(k=>e(data.wishes.current[k]))]);
    const activity=S.table(['业务或页面动作','次数','人数或设备数'],[
        ...['select','draw'].map(k=>[k==='select'?'登录选座':'抽牌成功',e(data.activity[k]?.events??0),e(data.activity[k]?.members??0)]),
        ...Object.entries(data.page_events).map(([k,v])=>[e(({star_history:'查看历史',star_detail:'查看详情',star_guest_pick:'游客选座'})[k]),e(v.events),e(v.devices)])]);
    return '<p class="star-meta"><span>目标业务日 '+e(data.day)+'</span><span>统计截至（北京时间） '+e(S.time(data.as_of))+'</span></p><div class="star-report-grid">'+
      S.card('访问与参与',rateTable(participation))+S.card('回访率',rateTable(returns))+
      '<div class="star-report-wide">'+S.card('12 星座公共内容覆盖',coverage)+'</div><div class="star-report-wide">'+S.card('模型实际调用',usage)+'</div>'+
      S.card('个人寄语',personal)+S.card('当前心愿留存',wishes)+S.card('心愿历史事件',events)+S.card('星语行为',activity)+'</div>';
  }
  function backFromRuns(r){
    const q=new URLSearchParams({section:'content',day:r.date,item:r.sign,from:'runs',back:location.search});
    if(r.version)q.set('version',r.version);return '/admin/pages/daily-star.html?'+q;
  }
  function tasks(rows){
    const actions='<div class="star-actions">'+btn('task.retry','预览整日重试','retry')+btn('task.retry','预览所选星座重试','retry-sign',params.get('sign')?'':'先选择星座筛选')+'</div>';
    const table=rows.length?S.table(['用途','星座','状态','模型 / Prompt','任务或账号日数','目标版本'],rows.map(r=>[
      e(groupNames[r.path]||r.path),e(S.signs[r.sign]||'—'),S.badge(r.status),e((r.model||'—')+' / '+(r.prompt_version||'—')),
      e(r.id||r.accounts),r.sign?'<a href="'+e(backFromRuns(r))+'">查看对应内容'+(r.version?' v'+e(r.version):'')+'</a>':'—'])):'<p class="star-empty">没有符合条件的任务</p>';
    return S.card('生成任务','<p class="star-muted">个人生产任务按版本和状态汇总，试跑单列。</p>'+table,actions);
  }
  function audits(data){return S.card('审计记录',(data.items.length?S.table(['时间（北京时间）','来源 / 角色','操作人','动作','目标 / 业务日','前版 → 后版','原因 / 结果','操作号'],data.items.map(a=>[
    e(S.time(a.recorded_at)),e(a.actor_kind+' / '+a.actor_role),e(a.actor_id??'—'),e(a.action),e((a.target_id||a.target_type)+' / '+(a.business_date||'—')),
    e(val(a.source_version)+' → '+val(a.target_version)),e(a.reason+' / '+a.outcome),e(a.operation_id)])):'<p class="star-empty">没有符合条件的审计记录</p>')+
    '<div class="star-tools">'+(data.page>1?btn(null,'上一页','prev'):'')+(data.more?btn(null,'下一页','next'):'')+'</div>');}
  function debug(){return S.card(views.debug,'<p class="star-muted">按追踪号核对处理状态。每次查阅会记录操作者和原因。</p><div class="star-fields">'+
    S.field('kind','对象','personal',null,{personal:'个人寄语',tarot_request:'塔罗请求',cleanup:'专项清理'})+S.field('trace','追踪号')+'</div>'+
    '<div class="star-actions star-block-end">'+btn('private.inspect','核对处理状态','inspect','','primary')+'</div><div id="star-trace-result"></div>');}
  async function load(){
    const v=current==='debug'&&!S.has('private.inspect')?'summary':current;
    const allowedViews=Object.fromEntries(Object.entries(views).filter(([k])=>k!=='debug'||S.has('private.inspect')));
    const tabs=S.nav('运行与记录分类',allowedViews,v,k=>S.url({view:k,page:null,operation_id:null}),navIcons);
    const filters=S.field('day',v==='audit'?'实际处理日期（北京时间）':'目标业务日',params.get('day')||'','date')+
      (v==='summary'?S.field('days','行为统计周期',params.get('days')||'7',null,{1:'当天',7:'近 7 天',30:'近 30 天'}):'')+
      (v==='tasks'?S.field('sign','星座',params.get('sign'),null,{'':'全部',...S.signs})+S.field('path','生成路径',params.get('path'),null,{'':'全部',...groupNames})+
        S.field('prompt_version','Prompt 版本',params.get('prompt_version'))+S.field('state','任务状态',params.get('state'),null,{'':'全部',failed:'失败',success:'成功',pending:'待处理',running:'运行中'}):'')+
      (v==='audit'?S.field('action','动作',params.get('action'))+S.field('operation_id','操作号',params.get('operation_id'))+S.field('operator','操作人 ID',params.get('operator')):'');
    const filterPanel=v==='debug'?'':S.card(views[v],'<div class="star-filters star-run-filters">'+filters+btn(null,'筛选','filter','','primary')+'</div>'+
      (v==='tasks'?'<div class="star-receipt-search star-block-end">'+S.field('receipt','批次操作号',params.get('receipt'))+btn(null,'查询逐项回执','receipt-lookup')+'</div>':''));
    S.set(tabs+filterPanel+'<div id="star-run-results">加载中…</div>');
    const area=document.getElementById('star-run-results');
    try{
      day=params.get('day');
      if(v==='debug'){area.innerHTML=debug();return;}
      const q=query(v==='summary'?['day']:v==='tasks'?['day','path','sign','state','prompt_version']:['day','action','operation_id','operator','page']);
      if(v==='summary')q.set('days',params.get('days')||'7');
      const data=await S.request('/runs/'+v+'?'+q);
      area.innerHTML=v==='summary'?observed(data):v==='tasks'?tasks(data):audits(data);
      if(v==='summary'){day=data.day;if(!params.get('day'))S.panel.querySelector('[data-field="day"]').value=day;}
      if(v==='tasks'&&!day){const meta=await S.request('/content');day=meta.today;}
      if(v==='tasks'&&params.get('receipt'))await S.showBatch(params.get('receipt'));
      applyObserverReadOnly(area);
    }catch(error){area.innerHTML='<p class="star-error">加载失败，'+e(error.message)+'</p>'+btn(null,'重试','reload');}
  }
  async function action(key){
    if(key==='filter')return S.filters({...S.values(document.querySelector('.star-filters')),page:null});
    if(key==='next'||key==='prev')return S.filters({page:Number(params.get('page')||1)+(key==='next'?1:-1)});
    if(key==='retry'||key==='retry-sign')return S.batchPreview(day,'retry',key==='retry-sign'?params.get('sign'):'');
    if(key.startsWith('receipt:'))return S.showBatch(key.slice(8));
    if(key==='receipt-lookup'){const id=S.values().receipt;if(!id)throw Error('请填写批次操作号');return S.filters({receipt:id});}
    if(key==='inspect'){
      const {kind,trace}=S.values();if(!/^[0-9a-f-]{36}$/i.test(trace))throw Error('请填写有效追踪号');
      const c=await S.confirm('确认查阅受控元数据',trace);if(!c)return;
      const data=await S.request('/runs/inspect/'+kind+'/'+encodeURIComponent(trace),'POST',{reason:c.reason});
      document.getElementById('star-trace-result').innerHTML=S.table(['字段','核对结果'],Object.entries(data).map(([k,v])=>[e(k),e(val(v))]));
    }
  }
  S.pages.runs={load,action};
})();
