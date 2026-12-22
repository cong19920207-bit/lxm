'use strict';
((ops)=>{
  if(ops.role!=='super_admin')return;
  const {request,register,table,stamp,tag,word,btn,esc,base}=ops;
  Object.assign(ops.names,{grant:'加入名单',revoke:'撤销',preset:'受控预置',issue:'逐条申请',read:'实际读取',
    granted:'已授权',revoked:'已撤销',issued:'已签发',denied:'拒绝',read_failed:'读取失败'});
  Object.assign(ops.labels,{actor:'操作人 ID',object_ref:'对象引用',action:'动作',result:'结果'});
  Object.assign(ops.options,{action:['grant','revoke','preset','issue','read'],result:['granted','revoked','issued','denied','read','read_failed']});
  let params=new URLSearchParams(),playing=null,view='accounts';
  function stop(){
    const audio=playing;
    playing=null;
    if(!audio)return;
    audio.pause();
    URL.revokeObjectURL(audio.src);
    audio.removeAttribute('src');
    audio.load();
  }
  const reasons=items=>'<label>业务事由 <select required name="reason"><option value="">请选择事由</option>'+
    items.map(r=>'<option>'+esc(r)+'</option>').join('')+'</select></label>';
  register('access',async(root,current)=>{
    const data=await request('access?'+params);
    if(!current())return;
    root.innerHTML='<section data-result="accounts"><h2>真实音频预授权　'+esc(data.environment)+' 环境</h2>'+
      '<p>另一名有效超管可以授权。名单内仍需逐条申请，撤销后旧凭证失效。单超管仅支持受控预置。</p>'+
      table(['账号','状态','授权人','授权事由','生效时间','撤销时间','操作'],data.accounts.map(a=>[
        esc(a.name)+' · '+a.id,tag(a.listed&&a.enabled?'已授权':'未授权',!a.listed||!a.enabled)+(a.pending?' 待补记':''),
        a.by===0?'受控预置':esc(a.by||'—'),esc(a.reason||'—'),a.granted?stamp(a.granted):'—',a.revoked?stamp(a.revoked):'—',
        a.listed||a.id!==data.actor&&a.enabled&&!a.pending?btn(a.listed?'撤销':'授权','data-change="'+a.id+'" data-mode="'+(a.listed?'revoke':'grant')+'"'):'—']))+
      '<div id="grant-change"></div></section><section data-result="audit">'+ops.filters(['start','end','actor','action','object_ref','result','environment'],params)+
      '<p>北京时间，按最新时间列出前 200 条。可缩小时间范围查询。</p>'+
      (data.events.length?table(['操作人','时间','环境','对象引用','动作','事由','结果'],data.events.map(x=>[x.actor,stamp(x.at),esc(x.environment),
        esc(x.object_ref),word(x.action),esc(x.reason),word(x.result)])):'<p>当前条件下没有审计记录。</p>')+'</section>';
    ops.views(root,{accounts:'授权名单',audit:'审计记录'},view,key=>{view=key;});
    ops.bindFilters(root,p=>{params=p;ops.open('access');});
    root.querySelectorAll('[data-change]').forEach(b=>b.onclick=()=>{
      const panel=root.querySelector('#grant-change'),id=Number(b.dataset.change),mode=b.dataset.mode;
      panel.innerHTML='<form class="cv-actions">账号 '+id+' · '+word(mode)+reasons(data.reasons)+
        '<button class="btn btn-primary">确认变更</button>'+btn('取消','data-cancel')+'<span role="status"></span></form>';
      panel.querySelector('[data-cancel]').onclick=()=>panel.replaceChildren();
      panel.querySelector('form').onsubmit=async e=>{
        e.preventDefault();
        const f=e.target;
        f.querySelector('.btn').disabled=true;
        try{await request('access',{action:mode,environment:data.environment,admin_id:id,reason:f.elements.reason.value});await ops.open('access');}
        catch(_){f.querySelector('span').textContent='变更未确认，请重新读取名单。';}
      };
    });
  });
  ops.playButton=(r,m)=>btn('申请播放','data-play="'+r.user+'/'+m.id+'" data-owner="'+r.user+'" data-message="'+m.id+
    '" data-description="'+esc((m.role==='user'?'用户原声':'小梦回复')+' · '+stamp(m.at)+' · '+(m.duration_ms/1000)+' 秒')+'"');
  const dlg=document.getElementById('ops-detail');
  dlg.addEventListener('close',stop);
  window.addEventListener('pagehide',stop);
  document.addEventListener('visibilitychange',()=>{if(document.hidden)stop();});
  ops.bindPlayback=dialog=>{
    dialog.querySelectorAll('[data-play]').forEach(b=>b.onclick=async()=>{
      stop();
      const slot=b.closest('section').querySelector('.ops-source');
      slot.textContent='核对当前授权…';
      let data;
      try{data=await request('access');}catch(_){slot.textContent='未能确认授权';return;}
      if(!data.accounts.some(a=>a.id===data.actor&&a.listed&&a.enabled)){
        slot.textContent='你没有当前环境的播放预授权。';return;
      }
      slot.innerHTML='<form class="cv-actions"><strong>账号 '+esc(b.dataset.owner)+' · '+esc(b.dataset.description)+'</strong>'+
        reasons(data.reasons)+'<button class="btn btn-primary">申请并播放</button>'+btn('停止','data-stop')+
        '<p>仅限本条，勿粘贴原文或凭据。访问将留存审计记录。</p><span role="status"></span></form>';
      const f=slot.querySelector('form'),s=f.querySelector('span');
      let cancelled=false;
      f.querySelector('[data-stop]').onclick=()=>{cancelled=true;stop();slot.replaceChildren();};
      const valid=()=>!cancelled&&dialog.open&&s.isConnected&&!document.hidden;
      f.onsubmit=async e=>{
        e.preventDefault();stop();
        f.querySelector('.btn').disabled=true;
        try{
          s.textContent='正在申请…';
          const {ticket}=await request('access/issue',{user:+b.dataset.owner,message:+b.dataset.message,environment:data.environment,reason:f.elements.reason.value});
          if(!valid())return;
          const r=await fetch(base+'access/read/'+b.dataset.play,{cache:'no-store',headers:{Authorization:'Bearer '+getAdminToken(),'X-Chat-Admin-Ticket':ticket}});
          if(!r.ok)throw Error();
          const blob=await r.blob();
          if(!valid())return;
          const audio=playing=new Audio(URL.createObjectURL(blob));
          audio.onended=()=>{if(playing===audio){stop();s.textContent='播放结束';}};
          await audio.play();
          if(playing===audio)s.textContent='正在播放';
        }catch(_){stop();s.textContent='授权失效、申请被拒或读取失败。请重新核对后申请。';}
        finally{f.querySelector('.btn').disabled=false;}
      };
    });
  };
})(ChatVoiceOps);
