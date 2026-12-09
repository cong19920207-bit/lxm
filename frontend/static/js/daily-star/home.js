import { guestSign, selectGuestSign } from './preference.js';
import { art } from './art.js';
import { button, element, signs } from './view.js';
import { backdrop, dateParts, icon, intro, picture, signGrid, signMedallion, swatch, validSign } from './zodiac.js';

function chooseSign(v, selected) {
  const page = element('section', null, 'z-page z-choose');
  const notice = element('div', null, 'z-notice');
  notice.setAttribute('role', 'status');
  const cancel = () => v.go('home', {reading: selected});
  const heading = element('div', null, 'z-choose-heading');
  heading.append(backdrop(), intro('我的星座', '选择星座', '点选后即可查看对应星语。'));
  let saving = false;
  async function save(sign, requestId = undefined) {
    if (saving) return;
    saving = true;
    page.inert = true;
    try {
      if (v.token) {
        if (!v.owner) throw new Error('账号信息暂时未加载');
        requestId ??= crypto.randomUUID();
        await v.private('me/sign', {method:'PUT', body:{...v.owner, sign, request_id:requestId}});
        if (!v.current()) return;
      } else selectGuestSign(sign);
      v.go('home', {reading:sign});
    } catch (error) { v.error(notice, error, () => save(sign, requestId)); }
    finally { saving = false; page.inert = false; }
  }
  page.append(heading, signGrid(selected, save), notice);
  if (!v.token) page.append(button('跟随当前日期', () => {
    selectGuestSign(null); v.go('home', {reading:null});
  }, 'z-secondary'));
  page.append(button('取消', cancel, 'z-secondary'));
  v.title.textContent = '选择我的星座';
  v.header({subtitle:'每日星语 · 星座', back:cancel, backLabel:'返回星语首页', backIcon:'back', action:null});
  v.main.replaceChildren(page);
  v.observe(page, 'select_page', false);
}

function summaryCard(v, sign, entry, retry) {
  const card = element('section', null, 'z-summary');
  card.append(backdrop('zodiac/' + sign));
  const content = entry.content || {};
  const fallback = entry.source === 'fallback';
  const reading = element('div', null, 'z-summary-reading');
  const label = element('p', null, 'z-summary-label');
  label.append(icon('spark'), element('span', entry.source_label || (fallback ? '今日生活灵感' : '今日星运')));
  reading.append(label);
  if (entry.available) {
    if (content.keyword) reading.append(element('h3', content.keyword));
    const overview = fallback ? content.text || content.overview || content.theme : content.overview;
    if (overview) reading.append(element('p', overview, 'z-summary-text'));
  } else {
    reading.append(element('p', '今天的星语还在准备中', 'z-summary-text'));
  }
  card.append(reading);
  const meta = element('div', null, 'z-summary-meta');
  if (entry.available && content.color_name) {
    const color = element('span', null, 'z-color-name');
    const sample = swatch(content.color_hex);
    if (sample) color.append(sample);
    color.append(element('span', content.color_name));
    meta.append(color);
  }
  if (entry.available && content.number != null) meta.append(element('span', '幸运数字 ' + content.number));
  const link = button(entry.available ? '查看完整星运' : '重试',
    entry.available ? () => v.go('detail', { sign }) : retry, 'z-summary-link');
  if (entry.available) {
    link.setAttribute('aria-label', '查看完整星运');
    link.append(icon('arrow'));
  }
  meta.append(link);
  card.append(meta);
  if (entry.available && content.greeting) {
    const greeting = element('div', null, 'z-summary-greeting');
    greeting.append(element('span', '小梦寄语'), element('p', content.greeting));
    card.append(greeting);
  }
  v.observe(card,'today_page',false);
  if(entry.available) {
    v.observe(card.querySelector('.z-summary-text'),'today_shown');
    v.observe(card.querySelector('.z-summary-greeting p'),'public_message_shown');
  }
  return card;
}

function tarotEntrance(v) {
  const section = element('section', null, 'z-tarot-entry');
  section.append(picture('nebula', 'z-tarot-sky'));
  const heading = element('h3');
  heading.append(icon('star'), element('span', '每日塔罗'));
  const message = element('p', v.scope.tarot ? '翻开今天的一点灵感' : '每日抽牌已暂停');
  const content = element('div', null, 'z-tarot-intro');
  content.append(heading, message);
  const history = button('塔罗历史', () => v.protect('tarot-history'), 'z-tarot-history-link');
  history.append(icon('arrow-gold'));
  section.append(content, history);
  if (v.scope.tarot) {
    const open = button('', () => v.go('tarot'), 'z-tarot-open');
    open.setAttribute('aria-label', '查看今日塔罗');
    section.append(open);
  }

  function showImage(src, name, reverse = false) {
    if (!src) return;
    const figure = element('figure', null, 'star-mini-art');
    const image = element('img', null, 'star-mini' + (reverse ? ' z-reversed' : ''));
    image.alt = name || '塔罗牌背';
    image.addEventListener('error', () => figure.remove(), { once: true });
    image.src = src;
    figure.append(image);
    section.append(figure);
  }

  if (v.owner) {
    void v.private('me/tarot').then(result => {
      if (!v.current()) return;
      if (result.available && result.image) {
        showImage(result.image, result.name, result.direction === 'reversed');
      } else if (result.state === 'undrawn' && result.card_back) {
        showImage(result.card_back, '塔罗牌背');
      }
    }).catch(() => {});
  } else if (v.scope.tarot) {
    showImage(art('private/back'), '塔罗牌背');
  }
  return section;
}

function wishEntrance(v) {
  const card = button('', () => v.protect('wishes'), 'z-wish-entry');
  card.setAttribute('aria-label', v.scope.wish ? '进入心愿簿' : '我的心愿');
  const count = element('span', v.scope.wish ? '留下一件期待的小事' : '心愿簿已暂停新增', 'z-wish-summary');
  card.append(picture('wish', 'z-wish-scene'), element('span', '心愿簿', 'z-entry-title'), count);
  if (v.owner) {
    void v.private('me/wishes?page_size=1').then(result => {
      if (!v.current() || !result.summary) return;
      const totals = '期待中 ' + result.summary.pending + '　·　已实现 ' + result.summary.realized;
      if (v.scope.wish) count.textContent = totals;
      else card.append(element('span', totals, 'z-wish-summary'));
    }).catch(() => {});
  }
  return card;
}

async function personalGreeting(v, host) {
  try {
    let reply = await v.private('me/greeting');
    if (reply.state === 'none') {
      reply = await v.private('me/greeting', { method: 'POST', body: { ...v.owner, page_date: v.scope.date } });
    }
    for (let i = 0; reply.state === 'running' && i < 3 && v.current(); i++) {
      await new Promise(done => setTimeout(done, 1200));
      if (!v.current()) return;
      reply = await v.private('me/greeting');
    }
    if (!v.current() || reply.state !== 'ready' || !reply.greeting) return;
    const aside = element('aside', null, 'z-personal');
    const text = element('div');
    text.append(element('h3', '小梦写给你'), element('p', reply.greeting));
    aside.append(picture('avatar', 'z-personal-avatar'), text);
    host.append(aside);
    v.observe(aside.querySelector('p'),'personal_message_shown');
  } catch { /* 私人寄语有独立的可用状态，不影响公共阅读。 */ }
}

export async function home(v) {
  const pinned = v.params.get('reading');
  const guest = guestSign();
  let choice = validSign(pinned) ? pinned : !v.token ? guest : null;
  let selected = choice || v.scope.default_sign;
  v.selectedSign = selected;
  if (v.scope.zodiac && v.params.get('choose') === 'sign') {
    if (v.token) v.owner = await v.binding();
    if (v.current()) chooseSign(v, selected);
    return;
  }

  const page = element('div', null, 'z-page z-home');
  const head = element('div', null, 'z-home-head');
  const date = element('p', null, 'z-home-date');
  const phase = element('p', null, 'z-phase');
  const pick = button('', () => v.go('home', {choose:'sign', reading:selected}), 'z-home-sign');
  pick.setAttribute('aria-label', '选择我的星座');
  const summary = element('div', null, 'z-home-public');
  const account = element('div');
  const actions = element('div', null, 'z-entrances');
  const personal = element('div');
  const showActions = () => actions.replaceChildren(tarotEntrance(v), wishEntrance(v));
  function showSign(day, sign) {
    selected = v.selectedSign = sign;
    const when = dateParts(day);
    date.textContent = [when.short, when.week].filter(Boolean).join('　·　');
    pick.replaceChildren(icon('sign-' + sign), element('span', signs[sign], 'star-sign-name'), icon('down'));
    v.title.textContent = '林小梦';
    v.header({ subtitle:'每日星语' + (v.scope.zodiac ? ' · ' + signs[sign] : ''),
      backIcon:'home', backLabel:'返回 LXM 主页', action:() => v.go('history', {sign:selected}),
      actionIcon:'history', actionLabel:'历史' });
  }
  showSign(v.scope.date, selected);
  head.append(backdrop(), date, element('h2', '每日星语', 'z-home-title'), phase);
  if (v.scope.zodiac) head.append(pick);
  page.append(head, account, summary, actions, personal);
  v.main.replaceChildren(page);
  showActions();
  let revision = 0;
  async function loadPublic() {
    const id = ++revision;
    try {
      const path = choice ? 'today?sign=' + choice : 'today';
      const entry = await v.public(path);
      if (!v.current() || revision !== id) return;
      v.rememberToday(path, entry);
      showSign(entry.date || v.scope.date, entry.sign || choice || v.scope.default_sign);
      phase.replaceChildren();
      if (entry.moon_phase) phase.append(icon('moon'), element('span', entry.moon_phase));
      summary.replaceChildren(summaryCard(v, selected, entry, loadPublic));
    } catch (error) { if (id === revision) v.error(summary, error, loadPublic); }
  }
  if (v.scope.zodiac) {
    v.observe(page, 'today_page', false);
    if (v.token && !choice) account.textContent = '今日推荐';
    // During restoration, do not start a default-sign read before the account binding is known.
    if (!v.restoredChoice || choice || !v.token) void loadPublic();
  }
  if (!v.token) return;
  async function accountChoice() {
    try {
      v.owner = await v.binding();
      if (!v.current()) return;
      showActions();
      if (!v.scope.zodiac) return;
      if (!personal.childNodes.length) void personalGreeting(v, personal);
      const result = await v.accountSign();
      if (!v.current()) return;
      if (result.account_id !== v.owner.account_id || result.generation !== v.owner.generation) {
        throw new Error('账号选择已更新，请重试');
      }
      account.replaceChildren();
      if (!validSign(pinned)) {
        const next = validSign(result.sign) ? result.sign : null;
        if (next !== choice || (v.restoredChoice && !summary.childNodes.length)) {
          choice = next; void loadPublic();
        }
      }
      if (!result.sign && guest) {
        const notice = element('div');
        const save = async (id = crypto.randomUUID()) => {
          try {
            await v.private('me/sign', {method:'PUT', body:{...v.owner, sign:guest, request_id:id}});
            if (v.current()) { if (pinned === guest) v.reload(); else v.go('home', {reading:guest}); }
          } catch (error) { v.error(notice, error, () => save(id)); }
        };
        account.append(button('将' + signs[guest] + '设为我的星座', () => save(), 'z-secondary'),
          button('暂不采用', () => account.replaceChildren(), 'z-flat-link'), notice);
      }
    } catch (error) {
      if (!v.current()) return;
      if (v.restoredChoice && !summary.childNodes.length) void loadPublic();
      account.replaceChildren(element('span', validSign(pinned) ? '账号星座暂时未加载' : '今日推荐'),
        button('重试账号星座', accountChoice, 'z-flat-link'));
    }
  }
  await accountChoice();
}
