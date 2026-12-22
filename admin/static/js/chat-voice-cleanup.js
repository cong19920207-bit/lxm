'use strict';
((ops)=>{
  const {role,register,request,table,btn,esc,word,tag,stamp,modal,filters,bindFilters}=ops;
  if(!['super_admin','tech_ops'].includes(role))return;
  const names={alerts:'规则异常',jobs:'音频清理',abandon:'放弃申请'};
  const fields={
    alerts:['start','end','stage','resolution','code','reference','minimum','environment'],
    jobs:['status','trigger','job'],
    abandon:['reference']
  };
  const filtersByView={alerts:new URLSearchParams(),jobs:new URLSearchParams(),abandon:new URLSearchParams()};
  let view='alerts',notice='';
  const dialog=document.getElementById('ops-detail');
  Object.assign(ops.names,{pending:'待处理',handled:'已处理',verified:'已复核',deleted:'已删除',paused:'暂停删除',
    reference_unknown:'引用未核实',reference_active:'仍有引用',authorization_invalid:'原授权失效',scope_changed:'范围变化',
    delete_unconfirmed:'删除未确认',commit_unknown:'提交待核实',unreferenced:'无引用对象',conversation:'正式记录撤权',
    reset:'维护重置',abandoned:'确认放弃',accepted:'已受理',draft:'草稿',orphan:'临时合成',message:'正式音频',
    delivery:'交付',commit:'提交',admission:'受理',memory:'记忆',access:'访问',rerecord:'需重录',cancelled:'取消'});
  Object.assign(ops.labels,{stage:'阶段',code:'异常原因',reference:'追踪引用',resolution:'处理状态',minimum:'最少次数',
    status:'清理状态',trigger:'清理原因',job:'清理编号'});
  Object.assign(ops.options,{stage:['admission','delivery','commit','memory','access'],resolution:['pending','handled','verified'],
    status:['pending','paused','failed','deleted'],trigger:['expired','cancelled','rerecord','abandoned','unreferenced','conversation','reset']});
  function confirmAction(title,details,path,body){
    modal(title,'<section><p>本次只处理引用 '+esc(body.id||body.reference)+'</p><form id="cleanup-action">'+details+
      '<p role="alert"></p><button class="btn btn-primary">确认操作</button></form></section>');
    const form=dialog.querySelector('form');
    form.onsubmit=async event=>{
      event.preventDefault();
      const submit=form.querySelector('button');
      submit.disabled=true;
      try{
        const result=await request(path,{...body,...Object.fromEntries(new FormData(form))});
        notice=result.result==='failed'?'存储仍未确认删除，访问保持撤销。':'本次处理结果为 '+word(result.result)+'。';
        dialog.close();
        await ops.open('cleanup');
      }catch(e){
        form.querySelector('[role=alert]').textContent=e.message;
        submit.disabled=false;
      }
    };
  }
  function alerts(d){
    ops.options.code=Object.keys(d.rules);
    Object.assign(ops.names,d.rules);
    const sums=Object.values(d.summary).map(x=>[esc(x.label),x.count,stamp(x.first),stamp(x.latest)]);
    const events=d.events.map((x,i)=>[stamp(x.at),word(x.stage),esc(x.label),
      ['commit','delivery','admission','memory'].includes(x.stage)&&!x.reference.startsWith('ref-')?
      btn(x.reference,'data-trace="'+esc(x.reference)+'"'):esc(x.reference),
      word(x.resolution)+(x.actor?'<small>管理员 '+esc(x.actor)+' · '+stamp(x.reviewed_at)+'</small>':''),
      x.resolution==='verified'?'—':btn(x.resolution==='handled'?'记录复核':'标记处理','data-review="'+i+'"')]);
    return '<h2>异常汇总</h2><p>同一异常引用只计一次。日期按异常发生时间筛选。</p>'+
      (events.length?table(['异常原因','次数','首次发生','最近发生'],sums)+
        '<h3>处理明细</h3>'+table(['时间','阶段','原因','引用','状态','操作'],events):'<p>当前条件下没有异常。</p>');
  }
  function cleanup(j){
    const jobs=j.items.map((x,i)=>[stamp(x.at)+'<small>'+esc(x.id)+'</small>',word(x.trigger)+'<small>'+word(x.kind)+'</small>',
      '已撤销',x.checked?'已核实':'待核实',tag(x.status,x.status==='failed'||x.status==='paused')+
      (x.failure?'<small>'+word(x.failure)+'</small>':''),x.retries,
      x.retry?btn('重试清理','data-clean="'+i+'"'):x.maintenance?'原维护流程处理':'—']);
    return '<h2>清理任务</h2><p>最近 200 项。仅可重试已授权且删除失败的对象。引用未核实时暂停删除，访问保持撤销。</p>'+
      (jobs.length?table(['更新时间 / 编号','原因','访问','引用','物理清理','重试次数','操作'],jobs):'<p>当前条件下没有清理记录。</p>');
  }
  function abandon(d){
    return '<h2>申请记录</h2><p>最近 100 条申请。受理结果未核实时不代为放弃或重新发送。</p>'+
      (d.abandon.length?table(['申请时间','原请求引用','结果'],d.abandon.map(x=>[stamp(x.at),esc(x.reference),word(x.result)])):'<p>没有放弃申请。</p>');
  }
  register('cleanup',async(root,active)=>{
    const params=filtersByView[view];
    const data=await request((view==='jobs'?'cleanup?':'alerts?')+params);
    if(!active())return;
    const result={alerts,jobs:cleanup,abandon}[view](data);
    root.innerHTML='<section>'+filters(fields[view],params)+'<p>'+esc(data.environment)+' 环境　北京时间</p></section>'+
      '<section>'+(notice?'<p role="status">'+notice+'</p>':'')+result+'</section>';
    notice='';
    ops.views(root,names,view,key=>{view=key;ops.open('cleanup');});
    bindFilters(root,p=>{filtersByView[view]=p;ops.open('cleanup');});
    root.querySelectorAll('[data-trace]').forEach(b=>b.onclick=()=>ops.drill({generation:b.dataset.trace,environment:data.environment},'cleanup'));
    root.querySelectorAll('[data-review]').forEach(b=>b.onclick=()=>{
      const x=data.events[b.dataset.review],resolution=x.resolution==='pending'?'handled':'verified';
      confirmAction(b.textContent,'<p>'+esc(x.label)+' · '+word(resolution)+'</p>','alerts',
        {environment:data.environment,reference:x.reference,code:x.code,resolution});
    });
    root.querySelectorAll('[data-clean]').forEach(b=>b.onclick=()=>{
      const x=data.items[b.dataset.clean];
      confirmAction('重试清理','<label>重试事由 <select required name="reason"><option value="">请选择</option>'+
        data.reasons.map(v=>'<option>'+esc(v)+'</option>').join('')+'</select></label><p>服务器将重新核对原授权和引用。删除后无法恢复。</p>',
        'cleanup/retry',{environment:data.environment,id:x.id});
    });
  });
})(window.ChatVoiceOps);
