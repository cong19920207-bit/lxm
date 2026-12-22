'use strict';
(()=>{
  const ops=window.ChatVoiceOps;
  const {role,register,request,esc,word,btn,table,stamp,filters,bindFilters,open}=ops;
  const units={ms:'毫秒',char:'字',byte:'字节',request:'次'};
  const types={asr:'识别',tts:'合成',call:'通话对照',request:'存储请求',playback:'回放流量'};
  const quantity=x=>x.quantity==null?'未知':esc(x.quantity)+' '+esc(units[x.unit]);
  const amount=x=>x.amount==null?'未知':esc(x.amount)+' '+esc(x.currency);
  let params=new URLSearchParams(), costs=new URLSearchParams(), view='rates', costView='summary';
  const dimensions=['start','end','terminal','form','request','choice','page_state','input','voice_count','text_count',
    'count','first_type','path','fallback','model','version','prompt','voice_version','reason'];
  Object.assign(ops.options,{page_state:['foreground','background','restored','offline','clock_error','unknown']});
  Object.assign(ops.names,{foreground:'前台',background:'后台',restored:'恢复',offline:'断网',clock_error:'时钟异常',
    cross_device:'跨端',abandon_pending:'放弃待核实',abandoned:'已放弃',unverified:'未核实',release:'松手',limit:'达到上限',
    retry_send:'重试发送',retry_reply:'重试回复',receiving:'录音中',recognizing:'识别中',ready:'就绪',cancelled:'取消',
    rerecord:'需重录',bound:'已绑定',expired:'已过期',retryable:'可重传',done:'完成',unconfirmed:'未确认'});
  const labels={chat:'聊天最终成功',final:'语音最终满足',first:'语音首次满足',attempt:'按尝试满足',
    eligible:'具备语音条件',selected:'符合条件且选择语音',selected_auto:'自主选择语音',selected_explicit:'明确要求后选择语音',
    targets:'指定目标完成',delivered:'计划语音轮交付',bubbles:'计划语音气泡交付',downgrade:'技术降级尝试',
    converted:'计划内改发文字',recognition:'最终识别成功',play:'实际播放',view:'主动查看文字',tts:'正式合成成功',
    pending:'未结算组',retrying:'重试中',changes:'改为只收文字',superseded:'作废尝试',unknown:'意愿未知',
    partial_degrade:'部分回退',full_degrade:'全部回退',no_plan:'无逐条语音计划',unavailable:'调用前不可用',
    round_total:'成功轮',delivered_voice:'语音气泡',converted_total:'原位回退',senders:'语音用户',accepted:'受理录音',
    input_ms:'录音总毫秒',empty:'空录音',interrupted:'识别中断',retry_upload:'重传录音',retry_send:'重试发送',
    abandon_pending:'放弃待核实',abandoned:'已放弃',tts_unknown:'合成结果未知',tts_calls:'正式合成调用',testing:'测试调用',
    standard_retry:'增强转基础',forms:'交付形式',actual:'按尝试匹配',first_match:'首次匹配',final_match:'最终匹配',
    choices:'可选时模型选择',drafts:'录音状态',tts_results:'合成结果',models:'合成模型',step6:'Step6 派发',
    reasons:'失败与回退',routes:'许可判定',styles:'目标语气',control:'实际控制模型',processing:'加工结果',
    listening:'收听要求',timing_source:'发送时间来源',ready_ms:'首次可用',received_ms:'首条到达',complete_ms:'全部显示',
    render_ms:'首条渲染',remaining_ms:'其余气泡',first_voice_ms:'首条语音',play_ms:'点击到播放',failure_ms:'失败提示',
    original_ready_ms:'原始总等待',first_to_accepted_ms:'原始发送至受理',to_accepted_ms:'有效发送至受理',
    retry_send_accepted_ms:'重试发送至受理',retry_received_ms:'重试回复至收到',retry_ready_ms:'重试回复至可用',
    resume_received_ms:'继续至收到',resume_ready_ms:'继续至可用',paused_ms:'暂停',uncertainty_ms:'校时误差',
    pack_ms:'封包',context_ms:'上下文',prompt_ms:'提示词',main_ms:'主模型',processing_ms:'加工',synthesis_span_ms:'合成与保存跨度'};
  function label(k){
    const split=k.match(/^(first|final|attempt)_(prefer_voice|voice_only)$/);
    return split?labels[split[1]]+' · '+word(split[2]):esc(labels[k]||k);
  }
  const link=(value,p)=>btn(value,'data-drill="'+esc(new URLSearchParams(p))+'"');
  function results(s){
    const rates=Object.entries(s.rates).map(([k,x])=>{
      const scope=k.split('_')[0],voice=['final','first','attempt'].includes(scope);
      const p={cohort:voice?scope:k==='chat'?'final':'attempt'};
      if(voice){
        p.explicit='yes';
        if(k.includes('_'))p.request=k.slice(k.indexOf('_')+1);
      }
      const count=x.n+' / '+x.d;
      return [label(k),s.can_drill&&x.d&&(voice||k==='chat')?link(count,p):count,
        x.d?'<meter min="0" max="'+x.d+'" value="'+x.n+'"></meter> '+(100*x.n/x.d).toFixed(1)+'%':'—',
        s.can_drill&&voice&&x.d>x.n?link('查看未满足 '+(x.d-x.n),{...p,unsatisfied:'yes'}):''];
    });
    const details=Object.entries(s.parts).map(([k,values])=>{
      const field={forms:'form',actual:'match',first_match:'match',final_match:'match',reasons:'reason',choices:'choice',listening:'listening'}[k];
      const parts=Object.entries(values).map(([v,n])=>{
        const p={cohort:k==='first_match'?'first':k==='final_match'?'final':'attempt',[field]:v};
        const number=(s.can_drill&&field||s.technical&&field==='reason')?link(n,p):n;
        return word(v)+' '+number;
      }).join('　');
      return [label(k),parts||'—'];
    });
    const test=role==='ai_trainer'?'<a href="/admin/pages/prompt.html#voice-step5">用专用样例核对 Step5 版本</a>':'';
    return '<section data-result="rates"><div class="ops-head"><h2>请求与交付</h2>'+test+'</div><p>原请求按首次受理日归组，尝试按各自受理日。回退仍可能是成功回复，改口不改写首试。播放与展开按同批小梦语音发送日统计。</p>'+
      table(['指标','分子 / 分母','占比','核对'],rates)+'<p>录音状态按草稿创建日和终端统计。供应商用量及放弃申请按日期统计。缺计量、未结算与意愿未知单列。</p></section>'+
      '<section data-result="parts"><h2>数量与原因</h2><div class="ops-counts">'+Object.entries(s.counts).map(([k,n])=>'<span>'+label(k)+' <b>'+esc(n)+'</b></span>').join('')+
      '</div>'+table(['分组','数量'],details)+'<p>目标语气与实际模型分列。人工听感以「服务与试听」中的评审为准。</p></section>'+
      '<section data-result="times"><h2>分阶段等待时间（毫秒）</h2><p>分终端、页面状态与结果，缺测不补零。并行合成按起止跨度统计。</p>'+
      (s.times.length?table(['终端','页面','结果','阶段','有效','缺测','均值','P50','P95'],s.times.map(r=>[word(r.terminal),word(r.page),
        word(r.state),label(r.metric),r.samples,r.missing,r.mean??'—',r.p50??'—',r.p95??'—'])):'<p>当前条件下没有结算样本。</p>')+'</section>';
  }
  function usage(d){
    return '<section data-result="summary"><h2>调用汇总</h2><p>按实际调用日计量。已知用量与缺计量次数分列，金额按匹配的合同或账单计算。</p>'+
      [false,true].map(test=>{
        const rows=d.groups.filter(x=>x.testing===test).map(x=>[esc(types[x.kind]),word(x.model),
          word(x.region)+' / '+word(x.tier),x.count,quantity(x),x.unknown,amount(x),esc(x.basis.join('、')||'—')]);
        return '<h3>'+(test?'后台测试':'正式业务')+'</h3>'+(rows.length?
          table(['资源','模型或操作','地域 / 等级','次数','已知用量','缺计量','金额','依据'],rows):'<p>本期没有调用记录。</p>');
      }).join('')+'<h3>当前私有存量</h3><p>不受日期筛选影响。含历史保留文件，共 '+d.stock.objects+' 个，'+d.stock.quantity+
      ' 字节。另有 '+d.stock.pending+' 个临时对象待确认。'+word(d.stock.region)+' / '+word(d.stock.tier)+
      ' · 当前存量估价 '+amount(d.stock)+' '+esc(d.stock.basis||'')+'，月度实付以账单为准。</p></section>'+
      (d.items?'<section data-result="calls"><h2>逐次核对（'+d.total+' 笔）</h2>'+(d.items.length?table(['时间 / 编号','归属','资源','结果','用量','金额 / 依据','原请求或草稿'],
      d.items.map(i=>[stamp(i.at)+'<small>'+esc(i.call_id)+'</small>',i.testing?'测试':'正式',esc(types[i.kind])+
        '<small>'+word(i.model)+'</small>',word(i.outcome)+'<small>'+(i.elapsed_ms==null?'':esc(i.elapsed_ms)+' ms')+'</small>',
        quantity(i),amount(i)+'<small>'+esc(i.basis||'')+'</small>',(i.state?word(i.state)+(i.fallback?' · 技术回退':'')+'<br>':'')+(i.generation?
          btn('查看尝试','data-use="'+esc(i.generation)+'"')+'<small>'+esc(i.group)+'</small>':
          esc(i.subject))+(i.draft_state?'<small>'+word(i.draft_state)+'</small>':'')])):'<p>本期没有调用记录。</p>')+
        '<div class="cv-actions">'+btn('上一页','data-turn="-1" '+(d.page<=1?'disabled':''))+' 第 '+d.page+' 页 '+
        btn('下一页','data-turn="1" '+(d.page*d.size>=d.total?'disabled':''))+'</div></section>':'');
  }
  if(['super_admin','observer','ops_admin','tech_ops','ai_trainer'].includes(role)){
    register('stats',async(root,active)=>{
      const s=await request('stats?'+params);
      if(!active())return;
      root.innerHTML='<section>'+filters(dimensions,params)+'<p>'+word(s.environment)+' 环境　H5　北京时间　'+
        esc(s.start||'最早')+' 至 '+esc(s.end||'今天')+'　结算截至 '+stamp(s.as_of)+'</p></section>'+results(s);
      ops.views(root,{rates:'交付指标',parts:'数量与原因',times:'阶段耗时'},view,key=>{view=key;});
      root.querySelectorAll('[data-drill]').forEach(b=>b.onclick=()=>{
        const p=new URLSearchParams(params);
        p.set('channel','h5');p.set('environment',s.environment);
        new URLSearchParams(b.dataset.drill).forEach((v,k)=>p.set(k,v));
        if(ops.tech)for(const k of Array.from(p.keys()))if(!['start','end','reason','version','prompt','voice_version','terminal','path','model','channel','environment'].includes(k))p.delete(k);
        ops.drill(p);
      });
      bindFilters(root,p=>{params=p;open('stats');});
    });
    register('usage',async(root,active)=>{
      const d=await request('usage?'+costs);
      if(!active())return;
      root.innerHTML='<section>'+filters(['start','end'],costs)+'<p>'+word(d.environment)+' 环境　北京时间　截至 '+stamp(d.as_of)+'</p></section>'+usage(d);
      if(d.items)ops.views(root,{summary:'用量汇总',calls:'调用明细'},costView,key=>{costView=key;});
      bindFilters(root,p=>{costs=p;open('usage');});
      root.querySelectorAll('[data-turn]').forEach(b=>b.onclick=()=>{
        costs.set('page',d.page+Number(b.dataset.turn));open('usage');
      });
      root.querySelectorAll('[data-use]').forEach(b=>b.onclick=()=>ops.drill({generation:b.dataset.use},'usage'));
    });
  }
})();
