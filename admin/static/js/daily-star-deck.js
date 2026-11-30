(() => {
  const S=StarAdmin,{e,btn,params}=S;
  let d,selection='back',imageEpoch=0,objectURL;
  const key=()=>'/decks/'+encodeURIComponent(d.version);
  const byId=()=>d.cards.find(c=>c.card_id===selection);
  const issueNames={upright:'正位',reversed:'逆位',state:'单牌审核',asset:'牌面图像',identity:'牌面标识',missing:'缺少此牌',
    keywords:'关键词',meaning:'中文牌义',inspiration:'今日灵感',source:'牌义来源',license:'许可证',translation:'中文版本',
    review:'审核记录',approval:'审核状态',safety:'内容安全',blocked:'已拦截',unavailable:'暂不可用'};
  function issueLabel(path,withCard=true){
    if(path==='card_back')return '统一卡背';
    const [id,...parts]=path.split('.');
    const label=parts.map(p=>issueNames[p]||p).join(' · ');
    return withCard?(d.cards.find(c=>c.card_id===id)?.name||id)+' · '+label:label;
  }
  function draftControls(buttons,reason){
    if(!buttons||d.state==='draft')return buttons;
    return '<fieldset disabled class="star-locked-controls"><legend>'+e(reason)+'</legend><div class="star-actions">'+buttons+'</div></fieldset>';
  }
  async function previewImage(version,card,asset){
    const epoch=++imageEpoch;
    if(objectURL){URL.revokeObjectURL(objectURL);objectURL=null;}
    if(!asset?.url)return;
    const scope=document.getElementById('star-image-preview');
    try{
      let src=asset.url;
      if(src.startsWith('/api/daily-star/assets/')){
        const path='/api/admin/daily-star/decks/'+encodeURIComponent(version)+'/images/'+encodeURIComponent(card)+'/'+encodeURIComponent(asset.version);
        const r=await fetch(path,{headers:{Authorization:'Bearer '+getAdminToken()},cache:'no-store'});
        if(!r.ok)throw Error('素材暂不可读');const blob=await r.blob();
        if(epoch!==imageEpoch||!scope?.isConnected)return;
        src=objectURL=URL.createObjectURL(blob);
      }
      if(epoch!==imageEpoch||!scope?.isConnected)return;
      scope.querySelectorAll('img').forEach(img=>{img.src=src;});
    }catch{if(epoch===imageEpoch&&scope?.isConnected)scope.append('素材暂不可读');}
  }
  function selectCard(card){
    selection=card==='back'||d.cards.some(c=>c.card_id===card)?card:'back';
    const c=byId(),asset=(c?c.asset:d.card_back)||{},editable=d.state==='draft';
    document.getElementById('star-card-select').value=selection;
    const issues=d.problems.filter(p=>c?p.startsWith(c.card_id+'.'):p==='card_back');
    const fields=direction=>{
      const text=c[direction],label=direction==='upright'?'正位':'逆位';
      if(!S.has('deck.edit')||!editable)return '<dl class="star-readout">'+[['关键词',text.keywords?.join('、')],['中文牌义',text.meaning],['今日灵感',text.inspiration]]
        .map(([name,value])=>'<div><dt>'+e(name)+'</dt><dd>'+e(value||'—')+'</dd></div>').join('')+'</dl>';
      return '<div class="star-fields">'+S.field(direction+'_keywords',label+'关键词',(text.keywords||[]).join('、'))+
        S.field(direction+'_meaning',label+'中文牌义',text.meaning,'textarea')+S.field(direction+'_inspiration',label+'今日灵感',text.inspiration,'textarea')+
        S.field(direction+'_source',label+'牌义来源',text.source)+S.field(direction+'_license',label+'许可证',text.license)+
        S.field(direction+'_translation',label+'中文版本',text.translation)+S.field(direction+'_english',label+'英文名',text.english)+'</div>';
    };
    document.getElementById('star-deck-card').innerHTML='<h3>'+e(c?c.name+' / '+(c.upright.english||''):'统一卡背')+'</h3>'+
      (issues.length?'<p class="star-error">需补齐 '+e(issues.map(p=>issueLabel(p,false)).join('、'))+'</p>':'')+'<div class="star-deck-assets"><div id="star-image-preview" class="star-images">'+
      (asset.url?'<figure><img alt="正向素材"><figcaption>正向</figcaption></figure>'+(c?'<figure><img alt="逆位素材" style="transform:rotate(180deg)"><figcaption>逆位</figcaption></figure>':''):'未绑定图像')+'</div>'+
      '<dl class="star-readout">'+[['素材来源',asset.source||'待补'],['权利依据',asset.rights||'待补'],['审核记录',asset.review||'待审核']]
        .map(([name,value])=>'<div><dt>'+e(name)+'</dt><dd>'+e(value)+'</dd></div>').join('')+(asset.ai_generated?'<div><dt>图像类型</dt><dd>AI 生成插画</dd></div>':'')+'</dl></div>'+
      (c?(editable&&S.has('deck.edit')?S.field('card_name','中文牌名',c.name):'')+'<fieldset class="star-direction"><legend>正位解读</legend>'+fields('upright')+'</fieldset>'+
        '<fieldset class="star-direction"><legend>逆位解读</legend>'+fields('reversed')+'</fieldset>':'')+
      (editable&&S.has('deck.edit')?'<details><summary>上传或替换图像</summary><div class="star-fields"><label>竖版 WebP<input type="file" accept="image/webp" id="star-upload"></label>'+
        S.field('source','图像来源')+S.field('rights','权利依据')+S.field('ai_generated','AI 生成','true',null,{true:'是',false:'否'})+'</div>'+btn('deck.edit','上传并回读','upload')+'</details>':'')+
      '<div class="star-actions">'+draftControls((c?btn('deck.edit','保存单牌','edit','','primary'):'')+
      btn('deck.edit','审核当前素材与解读','review-card'),'发布版本不能编辑')+'</div>';
    applyObserverReadOnly(S.panel);previewImage(d.version,selection,asset);
  }
  async function load(){
    const list=await S.request('/decks');const version=params.get('deck')||list[0]?.version;d=version?await S.request('/decks/'+encodeURIComponent(version)):null;
    const importButton=list.some(v=>v.version==='lxm-night-v1')?'':btn('deck.edit','导入原创暗夜牌组草稿','import','','primary');
    if(!d){
      S.set(S.card('塔罗牌库','<div class="star-empty">'+dailyStarIcon(DAILY_STAR_SECTIONS.deck.icon)+'<h3>暂无牌库</h3><p>导入牌组后可查看牌面、统一卡背和正逆位解读。</p>'+importButton+'</div>'));
      return;
    }
    const deckState=s=>s==='draft'?'草稿':S.label(s);
    const versions=list.length>1?S.nav('牌组版本',Object.fromEntries(list.map(v=>[v.version,v.version+' · '+deckState(v.state)])),d.version,k=>S.url({deck:k,card:null})):'';
    const versionActions='<div class="star-actions">'+importButton+btn('deck.edit','从此版建新草稿','clone')+'</div>';
    const status=d.version===d.active_version?'':'<div class="star-meta"><span>当前生效 '+e(d.active_version||'尚无')+
      '</span><span>与生效版差异 '+d.changed.length+' 张牌'+(d.back_changed?'及牌背':'')+'</span></div>';
    const draftButtons=btn('deck.validate','完整校验','validate')+btn('deck.edit','复核整套牌图和牌义','review-all')+
      btn('deck.publish','整组发布','publish',d.state==='draft'&&d.problems.length?'下方仍有 '+d.problems.length+' 个缺项':'','primary');
    const controls='<div class="star-actions star-block-end">'+draftControls(draftButtons,'此版已定稿')+
      btn('deck.withdraw','安全下架','withdraw',['active','retired'].includes(d.state)?'':'仅可下架已发布版本','caution')+'</div>';
    const problems=d.problems.length?'<details id="star-problems"><summary>定位缺项（'+d.problems.length+'）</summary><div class="star-problem-list">'+
      d.problems.map(p=>btn(null,issueLabel(p),'locate:'+p)).join('')+'</div></details>':'<p class="star-callout">22 张牌面、统一卡背和 44 组方向解读齐备</p>';
    const picker='<label class="star-card-picker">选择牌面<select id="star-card-select">'+S.options({back:'统一卡背',
      ...Object.fromEntries(d.cards.map(c=>[c.card_id,c.position+' '+c.name]))},selection)+'</select></label>';
    S.set(S.card(d.version+' · '+deckState(d.state),versions+status+controls+problems,versionActions)+
      S.card('牌面与解读','<div id="star-deck-card"></div>',picker));
    const el=document.getElementById('star-card-select');selectCard(params.get('card')||selection);el.onchange=()=>selectCard(el.value);
  }
  async function action(verb){
    if(verb==='import'){const r=await S.write('/decks/lxm-night-v1/create',null,'lxm-night-v1',{});S.receipt(r);return load();}
    if(verb==='clone'){const v=await S.dialog('从 '+d.version+' 建新草稿',S.field('version','新版本标识'),el=>{const n=S.values(el).version;if(!/^[a-z0-9][a-z0-9-]{0,63}$/.test(n))throw Error('使用小写英文、数字和短横线');return n;});
      if(!v)return;S.receipt(await S.write('/decks/'+v+'/create',d.revision,v,{from:d.version}));return S.filters({deck:v});}
    if(verb.startsWith('locate:')){const part=verb.slice(7).split('.');selection=part[0]==='card_back'?'back':part[0];document.getElementById('star-card-select').value=selection;selectCard(selection);
      const input=document.querySelector('[data-field="'+part.slice(1).join('_')+'"]');(input||document.getElementById('star-deck-card')).scrollIntoView();input?.focus();return;}
    let value={},confirm={reason:'content_review'},name=verb;
    if(verb==='upload'){
      const file=document.getElementById('star-upload').files[0],v=S.values();if(!file||file.size>2097152)throw Error('请选择不超过 2 MiB 的 WebP');
      const sha=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',await file.arrayBuffer())),x=>x.toString(16).padStart(2,'0')).join('');
      const data=new FormData();data.append('image',file);data.append('meta',JSON.stringify({operation_id:crypto.randomUUID(),expected:d.revision,target:d.version,reason:'content_review',
        value:{sha256:sha,source:v.source,rights:v.rights,ai_generated:v.ai_generated==='true'}}));S.receipt(await S.request(key()+'/images/'+selection,'POST',data,true));return load();
    }
    if(verb==='edit'){const vals=S.values();value={card:selection,name:vals.card_name};for(const dir of ['upright','reversed']){
      value[dir]=Object.fromEntries(['meaning','inspiration','english','source','license','translation'].map(k=>[k,vals[dir+'_'+k]]));
      value[dir].keywords=vals[dir+'_keywords'].split(/[、，]/).map(x=>x.trim()).filter(Boolean);}}
    if(verb.startsWith('review-')){name='review';value={card:verb==='review-all'?'all':selection};
      confirm=await S.confirm('确认素材与文案审核',d.version+' · '+(value.card==='all'?'22 张牌面、1 张卡背与 44 组牌义':selection)+'。请核对素材权利依据、来源及两方向文字。');}
    if(verb==='publish'){value={active_version:d.active_version};confirm=await S.confirm('确认整组发布',d.version+' 将替换 '+(d.active_version||'空牌库')+'，仅影响之后的新抽牌。');}
    if(verb==='withdraw'){const part=await S.dialog('选择安全下架范围',S.field('part','受影响内容','asset',null,selection==='back'?{asset:'统一卡背',deck:'整个牌组'}:{asset:'当前卡面',upright:'当前正位解读',reversed:'当前逆位解读'}),el=>S.values(el).part);
      if(!part)return;value={card:selection,part};const scope=await S.request(key()+'/impact?card='+selection+'&part='+part);
      confirm=await S.confirm('确认安全下架',d.version+' · '+selection+' · 涉及 '+scope.history_count+' 条已抽结果'+(scope.stops_new_draws?'，将暂停本组新抽牌。':'。'));}
    if(!confirm)return;const result=await S.write(key()+'/'+name,d.revision,d.version,value,confirm);S.receipt(result);await load();
  }
  S.pages.deck={load,action};
})();
