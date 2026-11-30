window.StarUsage = (() => {
  const stepLabels={select_page:['选座页到达','台'],guest_pick:['游客选定','次'],saved_sign:['登录保存','次'],skip:['主动跳过','次'],
    public_history:['公共历史列表到达','台'],public_record:['公共历史正文展示','台'],tarot_history:['塔罗历史列表到达','台'],
    tarot_record:['塔罗历史正文展示','台'],first_draw:['首次抽牌成功','次'],interpretation:['首次解读展示','台'],reopen:['当日主动再开','次'],
    wishes:['进入心愿簿','台'],wish:['打开心愿详情','台'],public_message:['公共寄语展示','台'],personal_message:['小梦写给你展示','台']};
  const actions={create:'创建',edit:'编辑心愿',realize:'标记实现',reflect:'修改感想',undo:'撤销实现',archive:'归档',restore:'恢复',delete:'删除'};
  const number = new Intl.NumberFormat('zh-CN',{maximumFractionDigits:2});
  function render(d) {
    const s=StarAdmin,e=s.e,p=d.period;
    const mark=(label,key)=>'<span data-metric="'+e(key)+'">'+e(label)+'</span>';
    function value(m,unit) {
      if(m.paused)return '已暂停';
      if(m.coverage.status==='uncollected')return '未采集';
      const text=m.value==null?'—':number.format(m.value*(unit==='%'?100:1))+' '+unit;
      const raw=m.denominator==null?'':' · '+m.numerator+' / '+m.denominator;
      const range=m.coverage.status==='partial'?' · 部分周期 '+m.coverage.intervals.map(([a,b])=>s.time(a)+' 至 '+s.time(b)).join('、'):'';
      return e(text+raw+range);
    }
    function stepRows(keys){return keys.map(k=>[mark(stepLabels[k][0],'star.'+k),value(p.steps[k],stepLabels[k][1])]);}
    const tbl=(rows)=>s.table(['指标','所选周期'],rows);
    function business(key,body){
      const c=d.business_coverage[key];
      if(c.status==='uncollected'){
        const fragment=document.createElement('template');fragment.innerHTML=body;
        for(const tr of fragment.content.querySelectorAll('tbody tr')){
          for(const td of Array.from(tr.cells).slice(1))td.textContent='未采集';
        }
        return '<p>未采集</p>'+fragment.innerHTML;
      }
      return (c.status==='partial'?'<p>部分周期，自 '+e(s.time(c.covered_from))+'</p>':'')+body;
    }
    const visits=tbl([[mark('星语访问设备','feature.devices'),value(p.feature.devices,'台')],
      [mark('主站功能访问率','feature.rate'),value(p.feature.rate,'%')],[mark('平均访问次数','feature.frequency'),value(p.feature.frequency,'次')],
      [mark('按设备平均停留','feature.average_seconds'),value(p.feature.average_seconds,'秒')],
      [mark('今日星语展示率','star.today_rate'),value(p.today_rate,'%')],...stepRows(['public_message','personal_message'])]);
    const wishTable=s.table(['成功动作','周期参与账号','成功次数'],Object.entries(actions).map(([key,name])=>[
      e(name),mark(name+'人数','wish.'+key+'.accounts')+' '+value(p.wishes[key].accounts,'人'),
      mark(name+'次数','wish.'+key+'.count')+' '+value(p.wishes[key].count,key==='create'?'条':'次')]));
    const states={not_due:'未到期',uncollected:'未采集',observing:'观察中',partial:'部分周期'};
    const returning=s.table(['起始北京日','回访对象','D1 回访 / 基数','D7 回访 / 基数'],p.returns.map(r=>[e(r.day),
      mark(r.group==='device'?'星语访问设备':'星语登录账号','star.'+r.group+'_return'),...['d1','d7'].map(k=>{
        const m=r[k];return e(m.target+' · '+[states[m.status],m.numerator==null?'':m.numerator+' / '+m.denominator,
          m.value==null?'—':number.format(m.value*100)+'%'].filter(Boolean).join(' · '));})]));
    const content=s.table(['前台状态','星座数','星座'],Object.entries(d.coverage).map(([k,signs])=>[
      mark(({formal:'正式内容',fallback:'可用备用',unavailable:'不可用'})[k],'star.content'),String(signs.length),e(signs.map(x=>s.signs[x]).join('、')||'—')]));
    const gen=d.personal, ratio=gen.triggered?number.format(100*gen.success/gen.triggered)+'%':'—';
    const personal=tbl([[mark('个人生成成功率','star.generation'),e(gen.success+' / '+gen.triggered+' · '+ratio)],
      [mark('生产失败','star.generation.failed'),String(gen.failed)],[mark('生产降级','star.generation.fallback'),String(gen.fallback)]]);
    let usage=s.table(['用途','实际请求','输入 Token','输出 Token','缺用量次数','估算金额'],Object.entries(d.usage).map(([k,u])=>[
      mark(({public:'公共生成',personal:'个人生成',trial:'显式试跑'})[k],'star.model_usage'),String(u.requests),
      e(u.input_tokens??'缺失'),e(u.output_tokens??'缺失'),String(u.missing_usage),e(u.cost?u.cost.currency+' '+u.cost.amount:'—')]));
    for(const [name,key] of Object.entries({'实际请求':'star.model_usage','输入 Token':'star.model_input','输出 Token':'star.model_output','缺用量次数':'star.model_missing','估算金额':'star.model_cost'})){
      usage=usage.replace('>'+name+'</th>','>'+mark(name,key)+'</th>');
    }
    const stock=tbl(Object.entries(d.wishes.current).map(([k,n])=>[mark(({pending:'期待中',realized:'已实现',archived:'归档',total:'合计'})[k],'star.wish_stock'),n]));
    const old=tbl([['登录模块访问占比',d.visit],['游客设备访问占比',d.guests],['游客设备次日回访',d.guest_return_d1],['游客设备第 7 日回访',d.guest_return_d7]].map(([name,m],i)=>
      [mark(name,['old.star_login','old.star_guests','old.guest_d1','old.guest_d7'][i]),m.rate==null?'—':e(m.numerator+' / '+m.denominator+' · '+number.format(m.rate*100)+'%')]));
    return '<p class="star-meta">'+e(p.first+' 至 '+p.last+' · 北京时间截至 '+s.time(d.as_of))+'</p><div class="star-report-grid">'+
      s.card('星语到访与展示',visits)+s.card('星座选择',tbl(stepRows(['select_page','guest_pick','saved_sign','skip'])))+
      s.card('公共星语与塔罗历史',tbl(stepRows(['public_history','public_record','tarot_history','tarot_record'])))+
      s.card('当日塔罗',tbl([[mark('抽牌参与率','star.draw_rate'),value(p.draw_rate,'%')],...stepRows(['first_draw','interpretation','reopen'])]))+
      s.card('心愿簿',tbl(stepRows(['wishes','wish']))+wishTable)+s.card('按起始日回访',returning)+
      s.card(d.day+' · 12 星座内容覆盖',business('content',content))+
      s.card(d.day+' · 个人寄语生产',business('generation',personal))+
      s.card(d.day+' · 模型实际调用',business('model_usage',usage))+
      s.card('当前心愿存量 · '+s.time(d.as_of),business('wish_stock',stock))+
      s.card(d.day+' · 原有单日指标',old)+'</div>';
  }
  return {render};
})();
