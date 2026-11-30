// Emit only the category. Text ranges stay in the browser and never enter the receipt.
export function observeStarView(v) {
  const targets=new Map(), sent=new Set(), pending=new Set();
  let frame=0;
  const listen=(target,name)=>target.addEventListener(name,schedule,{capture:true,passive:true,signal:v.signal});
  function visibleLine(node, text) {
    if(!node.isConnected || !node.textContent.trim() || node.closest('[hidden],[inert]'))return false;
    if(node.checkVisibility && !node.checkVisibility({opacityProperty:true,visibilityProperty:true}))return false;
    const r=document.createRange();r.selectNodeContents(node);
    const rects=text?r.getClientRects():[node.getBoundingClientRect()];
    for(const rect of rects){
      const x=(Math.max(0,rect.left)+Math.min(innerWidth,rect.right))/2;
      const top=Math.max(0,rect.top),bottom=Math.min(innerHeight,rect.bottom);
      if(rect.width<1 || x<0 || x>=innerWidth || bottom-top<1 || text && (top>rect.top+.5 || bottom<rect.bottom-.5))continue;
      const points=text?[top+1,(top+bottom)/2,bottom-1]:[(top+bottom)/2];
      if(points.every(y=>node.contains(document.elementFromPoint(x,y))))return true;
    }
    return false;
  }
  function check(){
    frame=0;
    if(!v.current() || document.hidden || document.prerendering || window.AppShell?.services.entry?.pending ||
        document.querySelector('#auth-login-modal.is-open,dialog[open],.wish-sheet-mask.is-open'))return;
    for(const [node, actions] of targets){
      if(!node.isConnected){targets.delete(node);continue;}
      for(const [action,text] of actions){
        if(sent.has(action)||pending.has(action)||!visibleLine(node,text))continue;
        if(!window.LxmVisitor?.currentReference())continue;
        pending.add(action);
        Promise.resolve(window.LxmVisitor.observe(action)).then(ok=>{if(ok)sent.add(action);}).finally(()=>pending.delete(action));
      }
    }
  }
  function schedule(){if(!frame && !v.signal.aborted)frame=requestAnimationFrame(check);}
  const changes=new MutationObserver(schedule);
  changes.observe(v.root.ownerDocument.body,{childList:true,attributes:true,subtree:true,attributeFilter:['class','hidden','inert','open']});
  for(const name of ['scroll','resize','home-startup-change','lxm-visitor-context','lxm-visitor-arrival','focus'])listen(window,name);
  listen(document,'visibilitychange');
  v.signal.addEventListener('abort',()=>{changes.disconnect();cancelAnimationFrame(frame);targets.clear();},{once:true});
  return (node,action,text=true)=>{
    if(!node)return;
    if(!targets.has(node))targets.set(node,new Map());
    targets.get(node).set(action,text);schedule();
  };
}
