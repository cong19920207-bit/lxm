import { observeStarView } from './observations.js';
import { readAccount } from './preference.js';
import { request } from './scope.js';
import { wishes } from './wishes.js';
import { tarot } from './tarot.js';
import { publicView } from './public.js';
import { home } from './home.js';
import { art } from './art.js';
import { mountHeader } from './header.js';
import { button, element, readToken, route, session, signs } from './view.js';

const views = new Set(['home','detail','history','history-detail','tarot','tarot-history','tarot-record','wishes','wish']);
const publicViews = new Set(['detail','history','history-detail']);
const stale = () => new DOMException('页面已更新','AbortError');

export function start(root,{signal,restored,identityChanged=false,navigate=(path,replace)=>replace?location.replace(path):location.assign(path)}) {
  const bar=mountHeader(root);
  const status=root.querySelector('[data-star-status]');
  const main=root.querySelector('[data-star-content]');
  let controller, instance, run=0, publicState, activeToken;
  const watch=new AbortController();
  const listen=(target,name,action)=>target.addEventListener(name,action,{signal:watch.signal});
  const channel=typeof BroadcastChannel!=='undefined'?new BroadcastChannel('lxm-daily-star-clear'):null;
  function shutdown() {
    run++; controller?.abort();watch.abort();channel?.close();
    main.replaceChildren(); instance=null;
  }
  function leave(next) {
    if(instance?.dirty?.()) {
      if(instance.confirmLeave) return instance.confirmLeave(next);
      if(!window.confirm('放弃未保存的修改？')) return;
    }
    return next();
  }
  function go(view,args={}) {
    if (['home','detail','history','history-detail'].includes(view) && !Object.hasOwn(args,'reading')) {
      const reading = instance?.params.get('reading') || instance?.selectedSign;
      if (Object.hasOwn(signs, reading)) args = {...args, reading};
    }
    return leave(()=>{
      if(view==='tarot' && instance?.owner)session('open-tarot:'+instance.owner.account_id,instance.scope.date);
      if(instance) instance.dirty=null;
      return navigate(route(view,args));
    });
  }
  async function load(snapshot = null) {
    controller?.abort(); controller=new AbortController();
    const requestSignal=controller.signal, epoch=++run, token=readToken();
    if (identityChanged || (activeToken !== undefined && activeToken !== token)) {
      // A clicked sign belongs to the reading started by the previous identity.
      const address = new URL(location.href);
      const hadReading = address.searchParams.has('reading');
      address.searchParams.delete('reading');
      if (hadReading && address.searchParams.get('view') === 'detail') address.searchParams.delete('sign');
      if (address.href !== location.href) history.replaceState(history.state, '', address);
      identityChanged = false;
      snapshot = null;
    }
    activeToken = token;
    publicState = {};
    const params=new URLSearchParams(location.search), raw=params.get('view') || 'home';
    const view=views.has(raw)?raw:'home';
    const current=()=>!signal.aborted && !requestSignal.aborted && epoch===run && readToken()===token;
    const ensure=()=>{if(!current()) throw stale();};
    const query=(path, options={})=>request(path,{...options,signal:requestSignal});
    const report=(host,error,retry=load)=>{
      if (!current() || error?.name==='AbortError') return;
      status.textContent='';
      const errorBox=element('div',null,'star-feedback');
      errorBox.setAttribute('role','alert');
      errorBox.append(element('p',error?.message || '暂时无法读取'),button('重试',retry));
      host.replaceChildren(errorBox);
      if(view==='detail' || host.classList.contains('z-home-public'))instance?.observe?.(errorBox,'today_page',false);
    };
    instance=null;
    root.dataset.view=view;
    root.classList.toggle('star-tarot-page',view.startsWith('tarot'));
    const exitStar=()=>leave(()=>navigate('/pages/index.html'));
    const defaultHeader={
      back:view==='home' ? exitStar : ()=>go('home'),
      backIcon:view==='home' ? 'home' : 'back',
      backLabel:view==='home' ? '返回 LXM 主页' : '返回星语首页',
      action:()=>go('history',{sign:instance?.selectedSign || instance?.scope.default_sign}),
      actionIcon:'history', actionLabel:'历史'
    };
    const header=options=>bar.update({...defaultHeader,...options});
    header({title:'每日星语',subtitle:'林小梦',action:null});
    main.replaceChildren(); status.textContent='正在读取今日星语…';
    try {
      const scope=snapshot?.scope || await query('scope'); ensure();
      publicState.scope = scope;
      status.textContent='';
      if (!scope.enabled) {
        root.classList.remove('star-tarot-page');
        header({title:'每日星语',subtitle:'林小梦',back:exitStar,backIcon:'back',action:exitStar,actionLabel:'返回首页',actionIcon:'home'});
        const closed=element('section',null,'star-closed');
        const scene=element('img');scene.alt='';scene.src=art('hero');
        closed.append(scene,element('h2','每日星语暂未开放'),button('返回首页',exitStar));
        main.append(closed);return;
      }
      header({subtitle:'每日星语'});
      const me=async(path,options={})=>{
        ensure();
        if (!token) throw stale();
        return options.method && options.method !== 'GET' ? query(path,{...options,token}) : background(path);
      };
      const background = path => readAccount(path, {signal:requestSignal, current,
        onUnauthorized:() => { if (!signal.aborted && !window.AppShell) void load(); }});
      const owner=token && view !== 'home' && !publicViews.has(view) ? await background('me/cleanup') : null;
      ensure();
      const v={root,main,title:bar.title,header,scope,owner,token,view,params,signal:requestSignal,current,go,error:report,reload:load,
        rememberToday:(path, value) => { publicState.path = path; publicState.value = value; },
        binding:() => background('me/cleanup'), accountSign:() => background('me/sign'),
        restoredChoice:snapshot?.path?.startsWith('today?sign='),
        public:async path=>{
          const canRestore = snapshot?.path === path;
          let value;
          try { value = canRestore ? snapshot.value : await query(path); }
          catch (error) {
            if (error.code === 10900 && current()) {
              const fresh = await query('scope'); ensure();
              if (!fresh.enabled || scope.zodiac !== fresh.zodiac) { void load({scope:fresh}); throw stale(); }
            }
            throw error;
          }
          ensure();
          if (canRestore) snapshot = null;
          return value;
        },
        private:async(path,options={})=>{
          ensure();
          const owner = v.owner;
          if(!owner) throw stale();
          const result=await me(path,options);
          ensure();
          const [now,latest]=await Promise.all([query('scope'),background('me/cleanup')]);
          ensure();
          if(now.date!==scope.date || ['enabled','tarot','wish','zodiac'].some(k=>now[k]!==scope[k]) ||
             owner.generation!==latest.generation || owner.account_id!==latest.account_id) {
            if (owner.generation !== latest.generation || owner.account_id !== latest.account_id) identityChanged=true;
            const keepPublic = now.enabled && scope.zodiac === now.zodiac && publicState.value;
            void load(keepPublic ? {...publicState,scope:now} : {scope:now}); throw stale();
          }
          return result;
        },
        protect:(target,args={})=>{
          if(token) {go(target,args);return;}
          const source=location.href;
          const address=new URL(location.href);
          address.searchParams.set('next',target);
          if (Object.hasOwn(signs, args.sign)) address.searchParams.set('next_sign',args.sign);
          history.replaceState(history.state,'',address);
          // A remounted shell reads next itself. A live standalone page resumes here.
          window.openLoginModal({onSuccess:()=>{if(!signal.aborted)return go(target,args);}});
          const dialog=document.getElementById('auth-login-modal');
          if(!dialog) return;
          const observer=new MutationObserver(()=>{
            if(dialog.classList.contains('is-open'))return;
            observer.disconnect();
            if(!readToken() && current()) history.replaceState(history.state,'',source);
          });
          observer.observe(dialog,{attributes:true,attributeFilter:['class']});
          requestSignal.addEventListener('abort',()=>observer.disconnect(),{once:true});
        }
      };
      v.observe=observeStarView(v);
      instance=v;
      if(token && views.has(params.get('next'))) {
        const sign=params.get('next_sign');
        navigate(route(params.get('next'),Object.hasOwn(signs,sign)?{sign}:{}),true);return;
      }
      if(view==='home') await home(v);
      else if(view==='wishes' || view==='wish') await wishes(v);
      else if(view.startsWith('tarot')) await tarot(v);
      else await publicView(v);
    } catch(e) {report(main,e);}
  }
  async function reconcile() {
    if (activeToken !== readToken()) { if (!signal.aborted) void load(); return; }
    const v = instance;
    if (!v?.owner || !v.current()) return;
    try {
      const latest = await v.binding();
      if (v.current() && (latest.generation !== v.owner.generation || latest.account_id !== v.owner.account_id)) { identityChanged=true; void load(); }
    } catch { /* Original public reading stays available. */ }
  }
  listen(window,'storage',e=>{if((e.key==='token' || e.key===null) && activeToken!==readToken()) void load();});
  listen(window,'pageshow',event=>{if(event.persisted) void reconcile();});
  listen(window,'beforeunload',e=>{if(instance?.dirty?.()){e.preventDefault();e.returnValue='';}});
  listen(document,'visibilitychange',()=>{if(!document.hidden) void reconcile();});
  listen(window,'focus',reconcile);
  if(channel) channel.onmessage=e=>{if(instance?.owner && e.data?.account===instance.owner.account_id && e.data.generation>instance.owner.generation) { identityChanged=true; void load(); }};

  signal.addEventListener('abort',shutdown,{once:true});
  void load(restored);
  return {
    captureState: () => publicState?.scope ? {starReading: publicState} : {},
    // The shell can also leave via browser history, outside this page's controls.
    guardLeave({signal: navigation}) {
      const active=instance;
      if(navigation.aborted) return false;
      if(!active?.current() || !active.dirty?.()) return true;
      if(!active.confirmLeave) return window.confirm('放弃未保存的修改？');
      return new Promise(resolve=>{
        let closePrompt;
        function finish(allowed) {
          navigation.removeEventListener('abort',cancel);
          active.signal.removeEventListener('abort',cancel);
          resolve(allowed);
        }
        const cancel=()=>{closePrompt?.();finish(false);};
        navigation.addEventListener('abort',cancel,{once:true});
        active.signal.addEventListener('abort',cancel,{once:true});
        closePrompt=active.confirmLeave(()=>finish(true),()=>finish(false));
      });
    }
  };
}
