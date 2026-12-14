import { art } from './art.js';
import { guestSign, isSign, preferenceChanged, readAccount } from './preference.js';
import { request } from './scope.js';
import { element, readToken, route, signs } from './view.js';

function cardContent(card, model) {
  const { state, sign, entry, recommended } = model;
  card.replaceChildren();
  card.hidden = state === 'closed';
  card.disabled = state === 'loading' || card.hidden;
  card.dataset.state = state;
  if (card.hidden) return;
  if (isSign(sign)) {
    const illustration = element('span', null, 'home-star-illustration');
    const image = element('img', null, 'home-star-art');
    image.src = art('zodiac/' + sign);
    image.alt = '';
    const badge = element('span', null, 'home-star-badge');
    const symbol = element('img');
    symbol.src = art('icon/sign-' + sign);
    symbol.alt = '';
    badge.append(symbol);
    illustration.append(image, badge);
    card.append(illustration);
  }
  const copy = element('span', null, 'home-star-copy');
  const title = element('strong', isSign(sign) && recommended ? '今日推荐' : '每日星语');
  if (isSign(sign)) title.append(element('span', ' · ' + signs[sign], 'home-star-sign'));
  const text = element('span');
  copy.append(title, text);
  card.append(copy, element('span', '›', 'home-card-chevron'));
  card.lastChild.setAttribute('aria-hidden', 'true');
  const messages = {loading:'正在读取今日星语…', scopeError:'暂时无法读取，点击重试', generic:'进入每日星语',
    empty:'今天的星语还在准备中', error:'今日星运暂时未加载'};
  if (state !== 'ready') { text.textContent = messages[state]; return; }

  const content = entry.content || {};
  const fallback = entry.source === 'fallback';
  const sentence = content.overview?.match(/^[^。！？!?]*[。！？!?]/u)?.[0] || content.overview || '';
  text.textContent = fallback ? '今日生活灵感 · ' + (content.text || content.overview || content.theme || '') : sentence;
  const luck = element('span', null, 'home-star-luck');
  if (content.number != null) luck.append(element('span', '幸运数字 ' + content.number));
  const color = element('span', null, 'home-star-color');
  if (content.color_name) {
    color.append('幸运色');
    if (/^#[a-f0-9]{6}$/i.test(content.color_hex)) {
      const swatch = element('i'); swatch.style.backgroundColor = content.color_hex; color.append(swatch);
    }
    color.append(content.color_name); luck.append(color);
  }
  if (luck.childElementCount) copy.append(luck);
  const style = getComputedStyle(card);
  const height = card.clientHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom);
  luck.hidden = true;
  const lineHeight = parseFloat(getComputedStyle(text).lineHeight);
  const gap = Math.max(0, height - copy.firstChild.offsetHeight - lineHeight);
  copy.style.rowGap = Math.min(parseFloat(getComputedStyle(copy).rowGap), gap) + 'px';
  if (!fallback && (!sentence || copy.offsetHeight > height || text.scrollWidth > copy.clientWidth) && content.keyword)
    text.textContent = '今日关键词 · ' + content.keyword;
  if (fallback) text.className = 'home-star-fallback';
  if (!luck.childElementCount) return;
  luck.hidden = false;
  if (luck.scrollWidth > copy.clientWidth && luck.childElementCount === 2) color.hidden = true;
  luck.hidden = copy.offsetHeight > height || luck.scrollWidth > copy.clientWidth;
}

export function mountStarCard(root, {signal, restored, navigate}) {
  const card = root.querySelector('[data-star-entry]');
  let model = restored || {state:'loading'};
  let boundAccount, owner = readToken(), run = 0, requestController;
  const retry = element('button', '重试账号星座', 'home-star-account-retry');
  retry.type = 'button'; card.after(retry);
  function paint(next) {
    model = next;
    cardContent(card, model);
    retry.hidden = !model.accountFailed;
  }
  async function load(snapshot) {
    requestController?.abort();
    requestController = new AbortController();
    const localSignal = requestController.signal;
    const id = ++run;
    if (owner !== readToken()) boundAccount = null;
    owner = readToken();
    const current = () => !signal.aborted && !localSignal.aborted && id === run && owner === readToken();
    if (!snapshot) paint({state:'loading'});
    try {
      const scope = snapshot?.scope || await request('scope', {signal:localSignal});
      if (!current()) return;
      if (!scope.enabled || !scope.zodiac) {
        paint({state:scope.enabled ? 'generic' : 'closed', scope}); return;
      }
      let revision = 0, accountFailed = false, recommended = Boolean(owner);
      async function today(choice) {
        const seq = ++revision;
        const sign = choice || scope.default_sign;
        try {
          const entry = await request(choice ? 'today?sign=' + choice : 'today', {signal:localSignal});
          if (current() && seq === revision) paint({state:entry.available ? 'ready' : 'empty', sign:entry.sign || sign,
            scope, entry, choice, recommended, accountFailed});
        } catch (error) {
          if (!current() || seq !== revision) return;
          if (error.code === 10900) {
            const fresh = await request('scope', {signal:localSignal}).catch(() => null);
            if (!current() || seq !== revision) return;
            if (!fresh || !fresh.enabled || !fresh.zodiac) {
              paint({state:!fresh ? 'scopeError' : fresh.enabled ? 'generic' : 'closed', scope:fresh}); return;
            }
          }
          paint({state:'error', scope, sign, choice, recommended, accountFailed});
        }
      }
      const initial = owner ? null : guestSign();
      if (snapshot && (owner || initial === snapshot.choice)) paint(snapshot);
      else void today(initial);
      if (!owner) return;
      try {
        const result = await readAccount('me/sign', {signal:localSignal, current, onUnauthorized:identityChanged});
        if (!current()) return;
        boundAccount = result;
        const choice = isSign(result.sign) ? result.sign : null;
        recommended = false;
        if (choice !== (snapshot?.choice || null)) await today(choice);
        else if (model.state !== 'loading') paint({...model, recommended, accountFailed:false});
      } catch {
        if (!current()) return;
        accountFailed = true;
        if (snapshot?.choice) await today(null);
        else paint({...model, recommended:true, accountFailed});
      }
    } catch {
      if (current()) paint({state:'scopeError'});
    }
  }
  function identityChanged() { if (owner !== readToken()) void load(); }
  card.addEventListener('click', () => {
    if (model.state === 'scopeError') void load();
    else navigate(route('home', isSign(model.sign) ? {reading:model.sign} : {}));
  }, {signal});
  retry.addEventListener('click', () => void load(), {signal});
  window.addEventListener('home-auth-change', identityChanged, {signal});
  window.addEventListener('storage', e => {
    if (owner !== readToken()) identityChanged();
    else if (!owner && preferenceChanged(e.key) && guestSign() !== model.choice) void load();
  }, {signal});
  window.addEventListener('pageshow', e => { if (e.persisted) void load(owner === readToken() ? model : null); }, {signal});
  const channel = typeof BroadcastChannel === 'function' ? new BroadcastChannel('lxm-daily-star-clear') : null;
  if (channel) channel.onmessage = ({data}) => {
    if (owner && (!boundAccount || data.account === boundAccount.account_id && data.generation > boundAccount.generation)) void load();
  };
  const resize = new ResizeObserver(() => { if (model.state === 'ready') cardContent(card, model); });
  resize.observe(card);
  signal.addEventListener('abort', () => { requestController?.abort(); resize.disconnect(); channel?.close(); }, {once:true});
  void load(restored?.scope ? restored : null);
  return {snapshot: () => model.scope && model.state !== 'loading' ? model : undefined};
}
