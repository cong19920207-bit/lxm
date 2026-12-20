'use strict';
(()=>{
  const ops=window.ChatVoiceOps;
  const {role,register,request,esc,word,btn,table,stamp,filters,bindFilters,open}=ops;
  const units={ms:'毫秒',char:'字',byte:'字节',request:'次'};
  const types={asr:'识别',tts:'合成',call:'通话对照',request:'存储请求',playback:'回放流量'};
  const quantity=x=>x.quantity==null?'未知':esc(x.quantity)+' '+esc(units[x.unit]);
  const amount=x=>x.amount==null?'未知':esc(x.amount)+' '+esc(x.currency);
  let params=new URLSearchParams();
  function usage(d){
    return '<section><h2>用量与成本</h2><p>按实际调用日计量。已知用量与缺计量次数分列，金额按匹配的合同或账单计算。</p>'+
      [false,true].map(test=>{
        const rows=d.groups.filter(x=>x.testing===test).map(x=>[esc(types[x.kind]),word(x.model),
          word(x.region)+' / '+word(x.tier),x.count,quantity(x),x.unknown,amount(x),esc(x.basis.join('、')||'—')]);
        return '<h3>'+(test?'后台测试':'正式业务')+'</h3>'+(rows.length?
          table(['资源','模型或操作','地域 / 等级','次数','已知用量','缺计量','金额','依据'],rows):'<p>本期没有调用记录。</p>');
      }).join('')+'<h3>当前私有存量</h3><p>含历史保留文件，共 '+d.stock.objects+' 个，'+d.stock.quantity+
      ' 字节。另有 '+d.stock.pending+' 个临时对象待确认。'+word(d.stock.region)+' / '+word(d.stock.tier)+
      ' · 当前存量估价 '+amount(d.stock)+' '+esc(d.stock.basis||'')+'，月度实付以账单为准。</p></section>'+
      (d.items?'<section><h2>逐次核对 · '+d.total+' 笔</h2>'+table(['时间 / 编号','归属','资源','结果','用量','金额 / 依据','原请求或草稿'],
      d.items.map(i=>[stamp(i.at)+'<small>'+esc(i.call_id)+'</small>',i.testing?'测试':'正式',esc(types[i.kind])+
        '<small>'+word(i.model)+'</small>',word(i.outcome)+'<small>'+(i.elapsed_ms==null?'':esc(i.elapsed_ms)+' ms')+'</small>',
        quantity(i),amount(i)+'<small>'+esc(i.basis||'')+'</small>',(i.generation?
          btn('查看尝试','data-use="'+esc(i.generation)+'"')+'<small>'+esc(i.group)+'</small>':
          esc(i.subject))+(i.draft_state?'<small>'+word(i.draft_state)+'</small>':'')]))+
        '<div class="cv-actions">'+btn('上一页','data-turn="-1" '+(d.page<=1?'disabled':''))+' 第 '+d.page+' 页 '+
        btn('下一页','data-turn="1" '+(d.page*d.size>=d.total?'disabled':''))+'</div></section>':'');
  }
  if(['super_admin','observer','ops_admin','tech_ops','ai_trainer'].includes(role)){
    register('stats',async(root,active)=>{
      const d=await request('usage?'+params);
      if(!active())return;
      root.innerHTML='<section>'+filters(['start','end'],params)+'<p>'+word(d.environment)+' · 北京时间 · 截至 '+stamp(d.as_of)+'</p></section>'+usage(d);
      bindFilters(root,p=>{params=p;open('stats');});
      root.querySelectorAll('[data-turn]').forEach(b=>b.onclick=()=>{params.set('page',d.page+Number(b.dataset.turn));open('stats');});
      root.querySelectorAll('[data-use]').forEach(b=>b.onclick=()=>ops.drill({generation:b.dataset.use}));
    });
  }
})();
