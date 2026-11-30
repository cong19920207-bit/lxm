(() => {
  const S=StarAdmin,{e,btn}=S;
  S.signs=Object.fromEntries('aries taurus gemini cancer leo virgo libra scorpio sagittarius capricorn aquarius pisces'.split(' ')
    .map((k,i)=>[k,['白羊','金牛','双子','巨蟹','狮子','处女','天秤','天蝎','射手','摩羯','水瓶','双鱼'][i]+'座']));
  const names={empty:'暂无内容',future:'未生效',formal:'正式',fallback:'备用',withdrawn:'已下架',draft:'待校验',invalid:'校验失败',
    validated:'可发布草稿',published:'已发布',superseded:'历史版本',scheduled:'待零点生效',pending:'等待执行',running:'运行中',failed:'失败',
    approved:'已审核',active:'生效中',retired:'历史版本',success:'成功',skipped:'跳过',restricted:'已拦截或下架',not_failed:'不符合失败重试资格',
    changed:'版本已变化',expired:'已过期',closed:'玩法已停用',candidate:'候选已生成',reviewed:'已审核',unavailable:'不可用'};
  S.label=v=>names[v] || v || '—';
  const beijingClock=new Intl.DateTimeFormat('zh-CN',{
    timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'
  });
  S.time=value=>{
    if(!value)return '—';
    const iso=String(value);
    if(!/^\d{4}-\d{2}-\d{2}T/.test(iso))return iso;
    // 后台存储的无偏移时间为 UTC，统计/调度接口另带时区偏移。
    const date=new Date(/(?:Z|[+-]\d{2}:\d{2})$/i.test(iso)?iso:iso+'Z');
    return Number.isNaN(date.getTime())?iso:beijingClock.format(date);
  };
  S.badge=(state,label=S.label(state))=>'<span class="star-status" data-state="'+e(state)+'">'+e(label)+'</span>';
  const glyphs=['♈','♉','♊','♋','♌','♍','♎','♏','♐','♑','♒','♓'];
  const signGlyph=Object.fromEntries(Object.keys(S.signs).map((key,index)=>[key,glyphs[index]]));
  S.signName=key=>'<span class="star-sign"><span class="star-glyph" aria-hidden="true">'+
    e(signGlyph[key]||'')+'︎</span>'+e(S.signs[key]||key)+'</span>';
  S.card=(title,body,tools='')=>'<section class="star-card"><div class="star-card-head"><h2>'+e(title)+
    '</h2>'+tools+'</div>'+body+'</section>';
  S.nav=(label,entries,current,href,icons={})=>'<nav class="star-tools star-subnav" aria-label="'+e(label)+'">'+
    Object.entries(entries).map(([key,name])=>'<a href="'+e(href(key))+'"'+(key===current?' aria-current="page"':'')+'>'+
      (icons[key]?dailyStarIcon(icons[key]):'')+e(name)+'</a>').join('')+'</nav>';
  S.options=(entries,current)=>Object.entries(entries).map(([key,value])=>'<option value="'+e(key)+'"'+(String(current)===key?' selected':'')+'>'+e(value)+'</option>').join('');
  S.field=(key,label,val='',type='text',opts=null)=>'<label class="star-field">'+e(label)+(opts?'<select data-field="'+e(key)+'">'+S.options(opts,val)+'</select>':
    type==='textarea'?'<textarea data-field="'+e(key)+'">'+e(val)+'</textarea>':'<input type="'+e(type)+'" data-field="'+e(key)+'" value="'+e(val)+'">')+'</label>';
  S.values=(root=S.panel)=>Object.fromEntries(Array.from(root.querySelectorAll('[data-field]'),node=>[node.dataset.field,node.value]));
  S.dialog=(title,html,collect,accept='确认提交')=>new Promise(resolve=>{
    const d=document.createElement('dialog');d.className='star-dialog';
    d.setAttribute('aria-label',title);
    d.innerHTML='<h2>'+e(title)+'</h2>'+html+'<p class="star-error" role="alert"></p><div class="star-actions"><button class="btn btn-default" data-cancel>取消</button>'+
      '<button class="btn btn-primary" data-accept>'+e(accept)+'</button></div>';
    document.body.appendChild(d);d.showModal();let result=null;
    d.addEventListener('close',()=>{d.remove();resolve(result);},{once:true});
    d.querySelector('[data-cancel]').onclick=()=>d.close();
    d.querySelector('[data-accept]').onclick=()=>{
      try{result=collect(d);d.close();}catch(error){d.querySelector('[role=alert]').textContent=error.message;}
    };
  });
  S.confirm=(title,impact,{model=false}={})=>S.dialog(title,'<p>'+e(impact)+'</p><div class="star-fields">'+S.field('reason','操作原因','',null,
    {'':'请选择',content_review:'内容复核',correction:'纠正',quality:'质量调整',routine:'常规维护',safety:'内容安全',incident:'故障处置',restore:'复核恢复',support:'授权排错'})+
    (model?S.field('confirmation','输入 CONFIRM'):'')+'</div>',d=>{
      const v=S.values(d);if(!v.reason)throw new Error('请选择操作原因');if(model&&v.confirmation!=='CONFIRM')throw new Error('请输入完整的 CONFIRM');return v;
    });
  S.write=async(path,expected,target,value,confirmation={reason:'routine'})=>{
    const oid=crypto.randomUUID();
    try{return await S.request(path,'POST',{operation_id:oid,expected,target,value,confirmed:true,...confirmation});}
    catch(error){error.message+='（操作号 '+oid+'）';throw error;}
  };
  S.receipt=r=>{S.note('操作已记录 '+r.operation_id+(r.state?' · '+S.label(r.state):''));};
  S.batchPreview=async(day,mode,sign='')=>{
    const query='?mode='+mode+(sign?'&sign='+encodeURIComponent(sign):'');
    const base='/content/'+day+'/batch';
    const rows=await S.request(base+'/preview'+query);
    const summary=S.table(['星座','范围','原任务'],rows.map(r=>[e(S.signs[r.sign]),e(r.eligible?'可执行':S.label(r.reason)),e(r.task_id||'—')]));
    const yes=await S.dialog(mode==='retry'?'确认重试范围':'确认生成范围',summary+S.field('reason','操作原因','',null,{'':'请选择',quality:'质量调整',incident:'故障处置'}),d=>{
      const v=S.values(d);if(!v.reason)throw new Error('请选择操作原因');return v;
    });
    if(!yes)return;
    const result=await S.write(base+'/run'+query,null,null,{references:Object.fromEntries(rows.map(r=>[r.sign,r.reference]))},yes);
    await S.showBatch(result.operation_id);
  };
  S.showBatch=async oid=>{
    const r=await S.request('/operations/'+encodeURIComponent(oid));S.receipt(r);
    let box=document.getElementById('star-batch-result');
    if(!box){box=document.createElement('section');box.id='star-batch-result';box.className='star-card';S.panel.prepend(box);}
    box.innerHTML='<h3>逐项回执</h3><p>'+e(oid)+'</p>'+S.table(['星座','执行结果','原因','原任务 / 执行任务'],
      (r.items||[]).map(v=>[e(S.signs[v.sign]),e(S.label(v.state)),e(S.label(v.reason||v.result?.state)),e((v.target_task_id||'—')+' / '+(v.job_id||'—'))]))+
      btn(null,'刷新回执','receipt:'+oid);
  };
})();
