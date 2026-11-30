/* 共享分区、权限与操作回执。业务模块注册自己的加载和交互。 */
window.StarAdmin = (() => {
  const sections = DAILY_STAR_SECTIONS;
  const pages = {};
  const params = new URLSearchParams(location.search);
  const requested = params.get('section');
  let section = Object.hasOwn(sections, requested) ? requested : 'content';
  if (section === 'settings') {
    // 兼容曾经指向业务配置的书签，保留选中的提示词或模板。
    const moved = ['prompts','templates'].find(key => Object.hasOwn(sections[key].configs, params.get('config')));
    if (moved) {
      section = moved;
      params.set('section', section);
      history.replaceState(history.state, '', location.pathname+'?'+params.toString()+location.hash);
    }
  }
  const panel = document.getElementById('star-panel');
  const workArea = panel.closest('fieldset');
  const status = document.getElementById('star-notice');
  const url = (values={}) => {
    const next = new URLSearchParams(params);
    Object.entries(values).forEach(([key,value]) => value==null || value==='' ? next.delete(key) : next.set(key,value));
    return '/admin/pages/daily-star.html?'+next.toString();
  };
  let actions = new Set();
  const has = key => actions.has(key);
  const e = value => escapeAdminHtml(String(value ?? ''));
  const btn = (action,label,fn,reason='',tone='default') => {
    if(action && !has(action)) return '';
    const button = '<button type="button" class="btn btn-'+e(tone)+'" data-command="'+e(fn)+'"'+(action?' data-write-action="'+e(action)+'"':'')+
      (reason?' disabled title="'+e(reason)+'"':'')+'>'+e(label)+'</button>';
    return reason ? '<span class="star-command">'+button+'<small>'+e(reason)+'</small></span>' : button;
  };
  const request = async (path,method='GET',body=null,file=false) => {
    const res = await adminRequest(method,'/api/admin/daily-star'+path,body,file,{silentErrorToast:true,returnErrorResponse:true});
    if(!res || res.code!==0) throw new Error(res?.message || '请求失败，请重试');
    return res.data;
  };
  function note(value){status.textContent=value || '';}
  function set(html){panel.innerHTML=html;applyObserverReadOnly(panel);}
  function filters(values){location.assign(url(values));}
  function table(head,rows,stackOnMobile=false){
    const wrapper=stackOnMobile?'star-admin-wrap star-stacked-list':'star-admin-wrap';
    const body=rows.map(row=>'<tr>'+row.map((cell,i)=>'<td'+(stackOnMobile?' data-label="'+e(head[i])+'"':'')+'>'+cell+'</td>').join('')+'</tr>').join('');
    return '<div class="'+wrapper+'"><table class="star-table"><thead><tr>'+head.map(x=>'<th scope="col">'+e(x)+'</th>').join('')+
      '</tr></thead><tbody>'+body+'</tbody></table></div>';
  }
  async function load(){
    set('<p class="star-empty">加载中…</p>');
    try{
      const permissions = await request('/permissions');
      actions=new Set(permissions.actions);
      if(pages[section]) await pages[section].load();
      else set('<p class="star-empty">暂无记录</p>');
    }catch(error){set('<div class="star-card"><p class="star-error">'+e(error.message)+'</p>'+btn(null,'重试','reload')+'</div>');}
  }
  async function dispatch(event){
    const button=event.target.closest('[data-command]');
    if(!button || button.matches(':disabled')) return;
    if(button.dataset.command==='reload'){await load();return;}
    const writing=button.hasAttribute('data-write-action');
    if(writing){
      workArea.disabled=true;
      workArea.setAttribute('aria-busy','true');
    }
    button.disabled=true;
    try{await pages[section]?.action?.(button.dataset.command,button);}
    catch(error){note(error.message);}
    finally{
      if(writing){workArea.disabled=false;workArea.removeAttribute('aria-busy');}
      if(button.isConnected)button.disabled=false;
    }
  }
  document.addEventListener('DOMContentLoaded',()=>{
    if(!checkAdminLogin())return;
    const current=sections[section];
    document.title=current.label+' · 每日星语';
    document.getElementById('sidebar-mount').innerHTML=renderSidebar('star-'+section);
    document.getElementById('header-mount').innerHTML=renderHeader('每日星语 · '+current.label,'star-page-title');
    const narrow=window.matchMedia('(max-width: 800px)');
    const siteNav=document.querySelector('.star-site-nav');
    const fitMenu=()=>{siteNav.open=!narrow.matches;};
    fitMenu();
    narrow.addEventListener('change',fitMenu);
    panel.addEventListener('click',dispatch);load();
  });
  return {pages,params,section,panel,url,has,e,btn,request,note,set,filters,table,load};
})();
