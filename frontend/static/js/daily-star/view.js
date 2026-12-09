export const signs = Object.freeze({aries:'白羊座',taurus:'金牛座',gemini:'双子座',cancer:'巨蟹座',leo:'狮子座',virgo:'处女座',libra:'天秤座',scorpio:'天蝎座',sagittarius:'射手座',capricorn:'摩羯座',aquarius:'水瓶座',pisces:'双鱼座'});

export function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = String(text);
  if (className) node.className = className;
  return node;
}
export function button(label, action, className) {
  const node = element('button', label, className);
  node.type = 'button';
  node.addEventListener('click', () => {
    if (node.disabled) return;
    const pending = action();
    if (pending?.then) {
      node.disabled = true;
      pending.finally(() => {node.disabled=false;}).catch(() => {});
    }
  });
  return node;
}
export function panel(title, ...children) {
  const section = element('section', null, 'star-panel');
  section.append(element('h2', title), ...children);
  return section;
}
export function readToken() {
  try {return typeof window.readAuthToken === 'function' ? window.readAuthToken() : localStorage.getItem('token');}
  catch {return null;}
}
export function session(key, value) {
  try {
    if (value === undefined) return sessionStorage.getItem('daily-star:'+key);
    if (value === null) sessionStorage.removeItem('daily-star:'+key);
    else sessionStorage.setItem('daily-star:'+key,value);
  } catch {}
}
export function route(view, args={}) {
  const params = new URLSearchParams();
  if (view!=='home') params.set('view',view);
  for (const [key,value] of Object.entries(args)) if (value!=null) params.set(key,String(value));
  return '/pages/xingyu.html'+(params.size?'?'+params:'');
}
