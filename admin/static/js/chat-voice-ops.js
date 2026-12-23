'use strict';
window.ChatVoiceOps=(()=>{
  const $=id=>document.getElementById(id), esc=v=>escapeAdminHtml(String(v??'')), role=getAdminRole();
  const tech=role==='tech_ops', base='/api/admin/chat-voice/', dialog=$('ops-detail');
  const terminals={iphone_safari:'iPhone Safari',ios_chrome:'iOS Chrome',android_chrome:'安卓 Chrome',
    wechat:'微信内置浏览器',desktop_chrome:'桌面 Chrome'};
  const pages={}, names={voice:'语音',text:'文字',mixed:'混合',failed:'失败',success:'成功',pending:'处理中',
    superseded:'已作废',unknown:'未知',missing:'缺失',invalid:'无效',na:'不适用',prefer_voice:'希望语音',
    voice_only:'只收语音',text_only:'只收文字',conflict:'要求冲突',auto:'自主选择',full:'完整满足',
    none:'未满足',unverified:'未核实',partial:'部分满足',unsettled:'待结算',skip:'跳过',direct:'直读',
    process:'加工',status:'仅状态',send:'发送',resend:'重试回复',legacy:'历史记录',h5:'H5',open:'OpenAPI',yes:'是',no:'否',
    ...terminals,
    not_current:'非当前失败组',limit:'额度用完',true:'是',false:'否',timeout_unknown:'超时，结果未知',
    gentle:'温柔',natural:'自然',happy:'开心',comforting:'安慰',playful:'轻松',cute:'俏皮撒娇',sleepy:'睡前',shy:'害羞'};
  const labels={environment:'环境',channel:'渠道',terminal:'终端',version:'配置版本',model:'模型',prompt:'提示词版本',
    input:'输入组合',request:'用户要求',choice:'模型选择',listening:'收听核验',path:'加工路径',form:'实际交付',
    reason:'原因',match:'请求满足',state:'结果',group:'原请求组',generation:'尝试编号',round:'成功轮',
    user:'账号 ID',message:'消息 ID',retry:'可重试',start:'开始日期',end:'结束日期',fallback:'技术回退',
    action:'生效动作',retry_action:'重试回复',server:'服务端节点',result:'结果',input_id:'末条输入',plays:'播放',
    durations:'耗时（毫秒）',missing:'缺测项',unknown:'未知',first:'首次动作',source:'来源',failures:'失败时点',
    pauses:'暂停区间',voice_request:'要求',reply_mode:'原始选择',need_voice_processing:'请求加工',permission:'许可',
    items:'各位置',position:'位置',type:'类型',style:'目标语气',matched:'匹配',complete:'完整',message_id:'消息',
    can_retry:'当前可重试',remaining:'组内剩余额度',pending:'在途数',denied:'不允许原因',version_id:'版本',
    draft_count:'原稿条数',speech_style:'整体语气',issues:'字段异常',requirement:'有效要求',restriction:'限制记录',
    level:'关系等级',model_id:'模型',members:'输入顺序',input_types:'输入类型',frequency:'最近语音',distance:'相距轮数',
    rounds:'最近十轮',last:'上次语音',known:'已核实',reply_reason:'不可用原因',config_version:'运行版本',prompt_version:'提示词版本',
    calls:'调用',time:'时间',outcome:'执行结果',accepted:'受理',elapsed_ms:'耗时（毫秒）',duration_ms:'时长（毫秒）',
    selected:'候选',facts:'写入回执',receipt:'回执',excluded:'未采用',sources:'来源依据',window:'候选范围',
    action_id:'动作来源',time_id:'时间来源',starts_at:'生效时间',expires_at:'截止时间',timezone_name:'时区',active:'当前生效',
    restricted:'受限制',route:'路径',notice:'收听未确认',results:'合成结果',voice_version:'音色版本',page_state:'页面状态',
    count:'总条数',first_type:'首条形式',voice_count:'语音条数',text_count:'文字条数',eligible:'可选语音'};
  const options={state:['success','failed','pending','superseded'],request:['prefer_voice','voice_only','text_only','auto','conflict','unknown'],
    choice:['voice','text','missing','invalid','unknown'],form:['voice','text','mixed','failed','status','superseded'],
    channel:['h5','open'],terminal:Object.keys(terminals),
    input:['voice','text','mixed'],match:['full','partial','none','unverified','unknown'],fallback:['true','false'],retry:['yes','no']};
  const word=v=>v==null?'未知':esc(Object.hasOwn(names,v)?names[v]:v);
  const btn=(label,attr)=>'<button type="button" class="ops-link" '+attr+'>'+esc(label)+'</button>';
  const stamp=s=>s?esc(new Date(s).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false})):'未知';
  const table=(heads,rows)=>'<div class="scroll"><table class="'+(heads.length>2?'ops-wide':'ops-small')+'"><thead><tr>'+
    heads.map(x=>'<th scope="col">'+esc(x)+'</th>').join('')+'</tr></thead><tbody>'+
    rows.map(row=>'<tr>'+row.map((v,i)=>'<td data-label="'+esc(heads[i])+'">'+(v===''?'':'<div>'+v+'</div>')+'</td>').join('')+'</tr>').join('')+
    '</tbody></table></div>';
  const tag=(s,warn=false)=>'<span class="ops-tag '+(warn?'warn':'')+'">'+word(s)+'</span>';
  function describe(v){
    if (!v || typeof v!=='object')return word(v);
    if (Array.isArray(v) && v.every(x=>typeof x!=='object')) return v.map(word).join('、')||'—';
    return Object.keys(v).length?'<dl>'+Object.entries(v).map(([k,x])=>'<dt>'+esc(Array.isArray(v)?Number(k)+1:labels[k]||k)+'</dt><dd>'+describe(x)+'</dd>').join('')+'</dl>':'—';
  }
  async function request(path,body){
    const r=await adminRequest(body?'POST':'GET',base+path,body,false,{returnErrorResponse:true,silentErrorToast:true});
    if (!r||r.code!==0) throw Error(r?.message||'请求未成功，请重试');
    return r.data;
  }
  const allowed=new Set(chatVoiceSections(role).map(([key])=>key));
  function register(key,fn){if(allowed.has(key))pages[key]=fn;}
  let revision=0;
  async function open(key){
    if(!pages[key] || $(key).hidden)return;
    const n=++revision, root=$(key);
    const current=()=>n===revision&&!root.hidden;
    root.innerHTML='<section role="status">正在读取…</section>';
    try{await pages[key](root,current);}
    catch(e){if(!current())return;root.innerHTML='<section><p class="warn">'+esc(e.message)+'</p>'+btn('重新加载','data-refresh')+'</section>';
      root.querySelector('button').onclick=()=>open(key);}
  }
  function views(root,labels,selected,change){
    const nav=document.createElement('nav');
    nav.className='ops-views';
    nav.setAttribute('aria-label',$('pane-title').textContent+'分区');
    for(const [key,label] of Object.entries(labels)){
      const button=document.createElement('button');
      button.textContent=label;
      button.dataset.view=key;
      button.setAttribute('aria-pressed',String(key===selected));
      button.onclick=()=>{
        if(button.getAttribute('aria-pressed')==='true')return;
        for(const item of nav.children)item.setAttribute('aria-pressed',String(item===button));
        show(key);
        change(key);
      };
      nav.append(button);
    }
    root.prepend(nav);
    function show(key){
      root.querySelectorAll('[data-result]').forEach(panel=>panel.hidden=panel.dataset.result!==key);
    }
    show(selected);
  }
  function modal(title,body){
    dialog.innerHTML='<div class="ops-head"><h2 id="ops-title">'+esc(title)+'</h2>'+btn('关闭','data-close')+'</div>'+body;
    dialog.querySelector('[data-close]').onclick=()=>dialog.close();
    if(!dialog.open)dialog.showModal();
    dialog.scrollTop=0;
  }
  dialog.addEventListener('close',()=>dialog.replaceChildren());
  function filters(keys,params){
    const field=k=>'<label>'+esc(labels[k]||k)+(options[k]?'<select name="'+k+'"><option value="">全部</option>'+
      options[k].map(v=>'<option value="'+esc(v)+'" '+(params.get(k)===v?'selected':'')+'>'+word(v)+'</option>').join('')+'</select>':
      '<input type="'+(['start','end'].includes(k)?'date':'text')+'" name="'+k+'" value="'+esc(params.get(k))+'">')+'</label>';
    const extra=keys.slice(4), used=extra.filter(k=>params.get(k));
    const group=list=>'<div class="ops-more">'+list.map(field).join('')+'</div>';
    const groups={
      '查找记录':['user','generation','group','round','message'],
      '请求与交付':['input','request','choice','listening','form','match','eligible','fallback','retry','reason'],
      '消息组成':['first_type','count','voice_count','text_count'],
      '环境与版本':['environment','channel','page_state','version','model','prompt','voice_version','path']
    };
    const grouped=Object.values(groups).flat();
    groups['其他条件']=extra.filter(k=>!grouped.includes(k));
    const controls=extra.length<=10?group(extra):Object.entries(groups).map(([title,list])=>{
      const fields=list.filter(k=>extra.includes(k));
      return fields.length?'<fieldset><legend>'+title+'</legend>'+group(fields)+'</fieldset>':'';
    }).join('');
    return '<form class="ops-filters">'+keys.slice(0,4).map(field).join('')+
      (extra.length?'<details><summary>更多筛选'+(used.length?'（已选 '+used.length+' 项）':'')+'</summary>'+controls+'</details>':'')+
      '<div class="ops-query"><button class="btn btn-primary">查询</button>'+btn('清空','data-clear')+'</div>'+
      (used.length?'<small>'+used.map(k=>esc(labels[k]||k)+' '+word(params.get(k))).join('　')+'</small>':'')+'</form>';
  }
  function bindFilters(root,update){
    root.querySelector('form').onsubmit=e=>{e.preventDefault();const p=new URLSearchParams();
      for(const [k,v] of new FormData(e.target))if(v.trim()) p.set(k,v.trim());update(p);};
    root.querySelector('[data-clear]').onclick=()=>update(new URLSearchParams());
  }
  function block(label,body,expanded=false){
    return '<details class="ops-section" '+(expanded?'open':'')+'><summary>'+esc(label)+'</summary>'+body+'</details>';
  }
  function attempt(r,technical){
    const title='<h2>'+word(r.operation)+' · '+stamp(r.accepted)+'　'+tag(r.state,r.state!=='success')+'</h2>'+
      '<p class="ops-id">'+esc(r.generation)+'</p>';
    if(technical)return '<section>'+title+block('故障明细',describe(r),true)+'</section>';
    const summary='计划 '+r.planned_voice+' 语音 '+r.planned_text+' 文字，交付 '+r.voice_count+' 语音 '+r.text_count+' 文字'+
      (r.fallback.length?'，第 '+r.fallback.join('、')+' 条回退':'');
    const messages=table(['正式消息','来源','时间','形式','已读','已听','操作'],r.messages.map(m=>[esc(m.id),
      m.role==='user'?'用户':'小梦',stamp(m.at),word(m.type)+(m.duration_ms?' · '+Math.ceil(m.duration_ms/1000)+' 秒':''),
      word(m.read),m.type==='voice'&&m.role==='assistant'?word(m.heard):'—',
      btn('查看原文','data-source="'+r.user+'/'+m.id+'"')+(m.playable&&role==='super_admin'&&api.playButton?api.playButton(r,m):'')]));
    const targets=r.targets_detail.length?table(['目标来源','原稿位置','交付位置','气泡 ID','完整满足'],r.targets_detail.map(t=>[
      btn('消息 '+t.message_id,'data-source="'+r.user+'/'+t.message_id+'"')+' '+describe(t.span),describe(t.draft_positions),
      describe(t.positions),describe(t.message_ids),word(t.complete)])):'';
    return '<section>'+title+'<p>'+word(r.request)+'　→　'+word(r.choice)+'　→　'+word(r.form)+'　'+tag(r.match,r.match!=='full')+'</p>'+
      '<b>'+summary+'</b>'+targets+messages+'<div class="ops-source"></div>'+
      Object.entries({input:'输入与 Step3',step5:'Step5 判断',validation:'服务端校验',processing:'Step5.5 加工',delivery:'合成与提交',memory:'后续处理'}).map(([k,t])=>
        block(t,r.nodes[k]?describe(r.nodes[k]):r.nodes.validation?.permission?.route==='status'&&k==='processing'?'未执行':'未返回')).join('')+
      block('等待时间与每次调用',describe(r.timing))+'</section>';
  }
  async function detail(id){
    modal('逐轮明细','<section>正在读取…</section>');
    try{
      const data=await request('records/'+encodeURIComponent(id));
      if (!dialog.open)return;
      modal('逐轮明细 · '+data.attempts.length+' 次尝试',data.attempts.map(r=>attempt(r,data.technical)).join(''));
      dialog.querySelectorAll('[data-source]').forEach(b=>b.onclick=async()=>{
        const space=b.closest('section').querySelector('.ops-source');
        space.textContent='正在核对…';
        try{space.textContent=(await request('sources/'+b.dataset.source)).content;}
        catch(_){space.textContent='来源已清理或无权查看';}
      });
      api.bindPlayback?.(dialog);
    }catch(e){if(dialog.open)modal('读取失败','<section>'+esc(e.message)+btn('重试','data-retry')+'</section>');
      const retry=dialog.querySelector('[data-retry]');if(retry)retry.onclick=()=>detail(id);}
  }
  let selection=new URLSearchParams(),back=null;
  const keys=['start','end','terminal','state','generation','reason','environment','channel','version','model','prompt','voice_version','path'];
  if(!tech)keys.push('user','group','round','message','input','request','choice','listening','form','match','fallback','retry','count','voice_count','text_count','page_state','first_type','eligible');
  if(['super_admin','ops_admin','observer','tech_ops'].includes(role)){
    register('records',async(root,active)=>{
      const d=await request('records?'+selection);
      if(!active())return;
      const rows=d.items.map(r=>[stamp(r.accepted)+'<small>'+word(r.terminal)+'</small>',
        '<span class="ops-id">'+esc(r.generation)+'</span>',...(d.technical?[word(r.phase),word(r.model),word(r.calls)]:
          [word(r.request),word(r.choice),word(r.form)+'<small>'+word(r.match)+'</small>']),
        tag(r.state,r.state!=='success')+'<small>'+word(r.reason||'—')+'</small>',btn(d.technical?'查看故障':'逐轮明细','data-detail="'+esc(r.generation)+'"')]);
      root.innerHTML='<section>'+filters(keys,selection)+'</section><section><div class="ops-head"><h2>'+
        (d.technical?'脱敏故障记录':'发送记录')+' · '+d.total+' 次尝试</h2>'+(!tech?btn('未受理与放弃','data-unsent'):'')+
        (back?btn('返回'+back.textContent,'data-back'):'')+'</div><p>'+esc(d.environment)+' · 北京时间 · 截至 '+stamp(d.as_of)+'</p>'+
        (rows.length?table(['受理时间','追踪编号',...(d.technical?['阶段','模型','加工调用']:['用户要求','模型选择','实际交付']),'结果','操作'],rows):'<p>当前条件下没有记录。</p>')+
        '<div class="cv-actions">'+btn('上一页','data-prev '+(d.page<=1?'disabled':''))+'第 '+d.page+' 页'+btn('下一页','data-next '+(d.page*d.size>=d.total?'disabled':''))+'</div></section>';
      bindFilters(root,p=>{selection=p;open('records');});
      for(const [k,move] of [['prev',-1],['next',1]])root.querySelector('[data-'+k+']').onclick=()=>{selection.set('page',d.page+move);open('records');};
      root.querySelectorAll('[data-detail]').forEach(b=>b.onclick=()=>detail(b.dataset.detail));
      if(back)root.querySelector('[data-back]').onclick=()=>back.click();
      if(!tech)root.querySelector('[data-unsent]').onclick=async()=>{
        try{const data=await request('unsubmitted?'+selection);
          modal('未受理与放弃','<section><p>按查询日期列出最近 100 条有准备记录的请求。缺失结果只标未知。</p>'+
            table(['账号','准备时间','结果','放弃时间'],data.map(r=>[esc(r.user),stamp(r.prepared),word(r.state),stamp(r.abandoned)]))+'</section>');}
        catch(e){modal('读取失败','<section>'+esc(e.message)+'</section>');}};
    });
  }
  const api={open,register,request,role,tech,base,esc,word,btn,tag,stamp,table,describe,modal,filters,bindFilters,views,block,labels,options,names,terminals,
    drill(p,source='stats'){selection=new URLSearchParams(p);back=document.querySelector('[data-pane="'+source+'"]');document.querySelector('[data-pane="records"]').click();}};
  return api;
})();
