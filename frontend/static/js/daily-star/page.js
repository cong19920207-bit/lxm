import { observeStarView } from './observations.js';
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

export function start(root,{signal,navigate=(path,replace)=>replace?location.replace(path):location.assign(path)}) {
  const bar=mountHeader(root);
  const status=root.querySelector('[data-star-status]');
  const main=root.querySelector('[data-star-content]');
  let controller, instance, run=0;
  const watch=new AbortController();
  const listen=(target,name,action)=>target.addEventListener(name,action,{signal:watch.signal});
  const channel=typeof BroadcastChannel!=='undefined'?new BroadcastChannel('lxm-daily-star-clear'):null;
  function shutdown() {
    run++; controller?.abort();watch.abort();channel?.close();clearInterval(timer);
    main.replaceChildren(); instance=null;
  }
  function leave(next) {
    if(instance?.dirty?.()) {
      if(instance.confirmLeave) return instance.confirmLeave(next);
      if(!window.confirm('放弃未保存的修改？')) return;
    }
    return next();
  }
  function go(view,args) {
    return leave(()=>{
      if(view==='tarot' && instance?.owner)session('open-tarot:'+instance.owner.account_id,instance.scope.date);
      if(instance) instance.dirty=null;
      return navigate(route(view,args));
    });
  }
  async function load() {
    controller?.abort(); controller=new AbortController();
    const requestSignal=controller.signal, epoch=++run, token=readToken();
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
      const scope=await query('scope'); ensure();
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
      const me=async(path,options={})=>{ensure();if(!token)throw stale();return query(path,{...options,token});};
      const owner=token && !publicViews.has(view) ? await me('me/cleanup') : null;
      ensure();
      const v={root,main,title:bar.title,header,scope,owner,token,view,params,signal:requestSignal,current,go,error:report,reload:load,
        public:async path=>{const value=await query(path);ensure();return value;},
        private:async(path,options={})=>{
          ensure();
          if(!owner) throw stale();
          const result=await me(path,options);
          ensure();
          const [now,latest]=await Promise.all([query('scope'),me('me/cleanup')]);
          ensure();
          if(now.date!==scope.date || ['enabled','tarot','wish','zodiac'].some(k=>now[k]!==scope[k]) ||
             owner.generation!==latest.generation || owner.account_id!==latest.account_id) {
            void load(); throw stale();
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
    const v=instance;
    if (!v || !v.current()) {if(!signal.aborted) void load();return;}
    try {
      const now=await request('scope',{signal:v.signal});
      const bound=v.owner?await request('me/cleanup',{signal:v.signal,token:v.token}):null;
      if(v.current() && (now.date!==v.scope.date || ['enabled','tarot','wish','zodiac'].some(k=>now[k]!==v.scope[k])
        || bound?.generation!==v.owner?.generation)) void load();
    } catch {}
  }
  listen(window,'storage',e=>{if(e.key==='token' || e.key===null) void load();});
  listen(window,'beforeunload',e=>{if(instance?.dirty?.()){e.preventDefault();e.returnValue='';}});
  listen(document,'visibilitychange',()=>{if(!document.hidden) void reconcile();});
  listen(window,'focus',reconcile);
  if(channel) channel.onmessage=e=>{if(instance?.owner && e.data?.account===instance.owner.account_id && e.data.generation>instance.owner.generation) void load();};
  const timer=setInterval(()=>{if(!document.hidden)void reconcile();},30000);
  signal.addEventListener('abort',shutdown,{once:true});
  void load();
  return {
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
