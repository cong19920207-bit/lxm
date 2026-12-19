/* Dedicated sample data only. No model calls on initial render or in simulation. */
(function () {
  'use strict';
  const api = '/api/admin/prompt/';
  const labUrl = api + 'ordinary/';
  const scenarios = {step5:'direct',text:'text',voice:'mixed',memory:'correction'};
  const labels = {text:'文字润色',voice:'语音加工',direct:'直接朗读',skip:'跳过加工',process:'语音加工',
    failed:'整轮失败',status:'仅展示状态',d3:'技术回退',auto:'未指定',unknown:'未知',prefer_voice:'希望语音',
    voice_only:'只收语音',text_only:'只收文字',conflict:'要求冲突'};
  const label = s => labels[s] || s;
  const json = o => typeof o === 'string' ? o : JSON.stringify(o, null, 2);
  function el(tag, content, cls) {
    const node = document.createElement(tag);
    if (content != null) node.textContent = content;
    if (cls) node.className = cls;
    return node;
  }
  function detail(name, value) {
    const box=el('details');
    box.append(el('summary',name),el('pre',json(value)));
    return box;
  }
  function button(name, action, run, write=true) {
    const b=el('button',name,'btn btn-default btn-sm');
    b.type='button'; b.dataset.labAction=action;
    if (write) b.setAttribute('data-write-action','');
    b.onclick=run;
    return b;
  }
  function field(name, title, initial, rows) {
    const label=el('label',title), value=el('textarea',null,'form-control');
    value.rows=rows; value.value=initial || ''; value.setAttribute('data-write-action','');
    value.dataset.field=name;
    label.append(value);
    return [label,value];
  }
  function select(values, value, title) {
    const box=el('select',null,'form-control');
    box.setAttribute('aria-label',title);
    Object.entries(values).forEach(([key,label])=>box.add(new Option(label,key)));
    box.value=value;
    return box;
  }
  function preview(title, data) {
    const box=el('section',null,'lab-preview');
    const info=text=>box.append(el('div',text,'lab-hint'));
    box.append(el('h4',title+' · '+data.mode));
    info(data.origin+' · '+data.level+' · '+(data.capability==='enabled'?'可播放':data.capability));
    info(data.frequency.replace('【语音消息信息】','').trim().replace('\n',' · '));
    box.append(el('p','用户　'+data.input));
    box.append(el('div','要求 '+label(data.request.voice_request)+'　选择 '+label(data.selection)+
      '　许可 '+label(data.permission.route)));
    info('收听'+(data.listening.restricted?'受限':'正常')+' · '+data.listening.outcome+
        ' · 加工判断 '+(data.processing == null?'不适用':data.processing?'需要':'直读')+' · 文字抽样 '+data.sampling);
    info('Step5.5　'+label(data.branch)+' · '+data.arrangement.reason+' · '+(data.executed===false?'本例未进入此分支':'预计气泡'));
    if (data.memory) {
      box.append(el('p','可采用的事实'),el('pre',data.memory.values));
      info('采用 '+data.memory.adopted.length+' 条 · 跳过 '+data.memory.skipped.length+' 条 · 预约 '+data.memory.appointment);
      box.append(detail('事实依据、去重与跳过原因',data.memory));
    }
    data.bubbles.forEach(b=>{
      const head=b.type==='voice'?'语音 · '+b.style+' · 预计 '+b.estimated_seconds+' 秒':'文字';
      box.append(el('div',b.position+'　'+head+'　'+b.content,'lab-bubble lab-'+b.type));
    });
    if (!data.bubbles.length) info('没有交付气泡');
    info('Step5 '+data.budget.counter+'　'+data.budget.total_charge+' / '+data.budget.max_total+' · '+data.parser);
    box.append(detail('原稿、顺序、保护区间及核验',{原稿:data.source,用户要求:data.request,目标:data.targets,
      原文核对:data.arrangement.reason,限制:data.listening,许可:data.permission}),
      detail('变量来源、入包与裁剪',{变量:data.variables,输入:data.inputs,历史:data.history_ids,预算:data.budget}),
      detail('查看实际拼装文本',data.prompt));
    if (data.usage) box.append(detail('本次测试供应商用量',data.usage));
    info(data.safety);
    return box;
  }
  const mounted = new Map();
  async function mount(root) {
    const module=root.dataset.chatLab, path=labUrl+module;
    let state, gen=0, dirty=false, chosen=scenarios[module], busy=false;
    const status=el('div','正在读取版本…','lab-hint');
    status.setAttribute('role','status');
    const set=(text,err=false)=>{status.textContent=text;status.className=err?'lab-error':'lab-hint';};
    const cursor=()=>({active_version:state.active_version,revision:state.revision});
    const hasEdits=()=>dirty || !document.dispatchEvent(new CustomEvent('lab-check-saved',{detail:{module},cancelable:true}));
    async function send(method,url,body) {
      const res=await adminRequest(method,url,body);
      if (!res || res.code!==0) throw new Error(res?.message||'操作失败，请重新读取版本。');
      return res.data;
    }
    async function act(fn) {
      if (busy) return;
      busy=true;
      try {await fn();} catch(e) {set(e.message,true);}
      finally {busy=false;}
    }
    async function load() {
      const generation=++gen;
      const value=await send('GET',path);
      if (gen!==generation) return;
      state=value;
      dirty=false;
      root.dataset.dirty='false';
      root.dataset.active=String(value.active_version);
      root.dataset.revision=value.revision||'';
      const write=state.can_write && !root.hasAttribute('data-preview-only');
      const badge='生效 V'+state.active_version+(state.draft && write ? ' · 草稿 '+(state.tested?'已验证':'待验证'):'');
      const head=el('div',null,'lab-top'), actions=el('div',null,'lab-actions');
      head.append(el('h3',root.dataset.title || state.label+' · 普通聊天'),el('span',badge,'lab-tag'));
      const desc=module==='memory'?'只影响普通聊天。共享记忆模板、预约和通话保持原样。':
        module==='text'?'使用上方六段文字草稿，模拟抽样不改变正式概率。':
        '表达指引与示例可随版本发布。权限、原文依据、时限及回退规则由服务端校验。';
      root.replaceChildren(head,el('p',desc,'lab-hint'));
      const result=el('div',null,'lab-compare');
      const editor=state.draft||state.active;
      const source=select(state.draft && write ? {active:'生效版',draft:'草稿与生效版'}:{active:'生效版'},
        state.draft && write ? 'draft':'active','测试版本');
      const change=()=>{dirty=true;root.dataset.dirty='true';set('有未保存的修改。请先保存，再比较和测试。');};
      const controls=el('div',null,'lab-actions');
      const publish=button('发布当前草稿','publish',()=>operate('publish'));
      publish.className='btn btn-primary btn-sm';
      publish.disabled=!state.tested;
      if (write && module!=='text') {
        const [g,guide]=field('guide','表达指引',editor.guide,2);
        const [e,example]=field('example','补充示例（可选，JSON）',editor.example,3);
        const examples=el('details');
        examples.append(el('summary','编辑补充示例'),e);
        guide.oninput=example.oninput=()=>{change();publish.disabled=true;};
        const save=button(module==='step5'?'保存正文和指引':'保存草稿','save',()=>act(async()=>{
          if(module==='step5') return document.getElementById('btn-save-step5').click();
          const edits={guide:guide.value.trim(),example:example.value.trim()};
          await send('PUT',path+'/draft',{...cursor(),edits});
          await load(); notify();
          set('已保存。当前生效版保持不变。');
        }));
        root.append(g,examples);
        controls.append(save);
      }
      if (write) controls.append(publish);
      controls.append(button('重新读取','reload',()=>{
        if(!dirty || window.confirm('重新读取会丢弃本区未保存的修改。继续吗？')) act(load);
      },false));
      root.append(controls);
      if (write && state.draft) root.append(detail('比较草稿与生效内容',{草稿:state.draft,生效:state.active}));
      const cases=select(state.cases,chosen,'专用样例');
      const mockInput=field('mock','模拟模型返回（留空使用专用样例）','',4);
      const custom=el('details');
      custom.append(el('summary','自定义模拟返回，不计入发布验证'),mockInput[0]);
      const run=(live=false)=>act(async()=>{
        if (hasEdits()) return set('请先保存修改，或重新读取版本。',true);
        const useDraft=source.value==='draft';
        set(live?'正在请求真实模型，可能产生费用…':'正在核对样例…');
        result.replaceChildren();
        const data=await send('POST',api+'test',{...cursor(),module,mode:live?'model':'simulate',
          use_draft:useDraft,case:cases.value,mock:mockInput[1].value.trim()||null,confirm_cost:live?'CONFIRM':null});
        if (useDraft) result.append(preview('生效版',data.active));
        result.append(preview(useDraft?'当前草稿':'生效版',data.selected));
        if (useDraft) {
          if(data.dependencies.environment==='unconfigured') {
            set('当前未配置目标环境，可比较草稿，暂不能发布。');
          } else if(data.publish_ready) {
            publish.disabled=false;
            set('同修订 '+data.verified.length+' 组校验通过。发布前将再次检查依赖。');
            notify();
          } else set(module==='step5'?'模拟结果只供比较。主对话需通过真实型号及适用的搜索回执验证。':'自定义模拟仅供检查。');
        } else set('仅测试生效版，未改草稿。');
      });
      async function read() {
        const data=await send('GET',path+'/preview?case='+encodeURIComponent(cases.value));
        if(generation===gen) result.replaceChildren(preview('生效版',data));
      }
      function notify() {
        document.dispatchEvent(new CustomEvent('lab-updated',{detail:{module}}));
      }
      function operate(action,version) {
        if (hasEdits()) return set('请先保存当前修改。',true);
        const verb={publish:'发布',restore:'恢复为草稿',rollback:'回滚'}[action];
        showConfirmInput(verb+state.label, action==='restore'?'替换当前草稿，不修改生效版。':
          '生成新的生效版本。已领取的任务继续使用原版本。',verb,()=>act(async()=>{
            const dest=module==='step5'?api+'step5':path;
            const payload={...cursor(),confirm_text:'CONFIRM',version};
            if(module==='step5' && action==='publish'){delete payload.active_version;payload.test_passed=true;}
            await send('POST',dest+'/'+action,payload);
            await load();notify();set(verb+'成功。');
          }));
      }
      cases.onchange=()=>{chosen=cases.value;result.replaceChildren();if(!write)act(read);};
      source.onchange=()=>result.replaceChildren();
      actions.append(cases,source);
      if(write) {
        actions.append(button('模拟规则 · 免费','simulate',()=>run()),
          button('真实模型测试 · 可能计费','model',()=>showConfirmInput('真实模型测试',
            '会把专用样例和所选模板发送至模型服务，可能产生分词和模型费用。不会合成或发送消息。','确认测试',()=>run(true))));
        root.append(custom);
      }
      root.append(actions,status,result,detail('关联版本与环境',state.dependencies));
      if(write && state.verification?.checked_at) root.append(detail('本次草稿的验证记录',state.verification));
      if(write && state.history.length && ['voice','memory','text'].includes(module)) {
        const hist=el('details');
        hist.append(el('summary','版本历史与恢复'));
        state.history.forEach(h=>{
          const row=el('div',null,'lab-actions');
          row.append(el('span','V'+h.version+(h.active?' · 生效':'')+'　'+h.edited_by),
            button('恢复为草稿','restore',()=>operate('restore',h.version)));
          if(h.rollback_error) row.append(el('span',h.rollback_error,'lab-hint'));
          else if(!h.active)row.append(button('回滚','rollback',()=>operate('rollback',h.version)));
          hist.append(row,detail('查看 V'+h.version,{内容:h.fields,验证记录:h.verification}));
        });
        root.append(hist);
      }
      set(write?'比较同一专用样例。模拟不会调用模型或写入业务数据。':'只读预览，使用专用样例。');
      if (!write) await read();
    }
    mounted.set(module,load);
    root.replaceChildren(status);
    await act(load);
  }
  document.addEventListener('DOMContentLoaded',()=>{
    if (!['super_admin','ai_trainer','observer'].includes(getAdminRole())) return;
    document.querySelectorAll('[data-chat-lab]').forEach(mount);
  });
  document.addEventListener('lab-source-changed',e=>mounted.get(e.detail.module)?.());
})();
