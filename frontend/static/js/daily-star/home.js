import { art } from './art.js';
import { button, element, session, signs } from './view.js';
import { backdrop, dateParts, icon, intro, picture, signGrid, signMedallion, swatch, validSign } from './zodiac.js';

function skipKey(v) {
  return 'skip:' + (v.owner?.account_id || 'guest');
}

function chooseSign(v, selected, offer) {
  const page = element('section', null, 'z-page ' + (offer ? 'z-offer' : 'z-choose'));
  const notice = element('div', null, 'z-notice');
  notice.setAttribute('role', 'status');
  v.main.replaceChildren(page);
  v.observe(page,'select_page',false);
  let saving = false;
  const finish = () => v.params.has('choose') ? v.go('home') : v.reload();
  const skip = (explicit = false) => {
    if (saving) return;
    if(explicit)void window.LxmVisitor?.observe('skip');
    session(skipKey(v), v.scope.date);
    finish();
  };
  v.title.textContent = offer ? '我的星座' : '选择我的星座';
  v.header({ subtitle: '每日星语 · 星座', back: () => skip(), backLabel: '返回星语首页', backIcon: 'back',
    action: () => v.go('history', { sign: selected }), actionLabel: '历史', actionIcon: 'history' });

  async function save(sign, requestId) {
    if (saving) return;
    saving = true;
    page.setAttribute('aria-busy', 'true');
    notice.replaceChildren();
    try {
      if (v.owner) {
        requestId ??= crypto.randomUUID();
        await v.private('me/sign', { method: 'PUT', body: { ...v.owner, sign, request_id: requestId } });
        if (!v.current()) return;
        session('guest-sign', null);
      } else {
        const previous = session('guest-sign');
        session('guest-sign', sign);
        if (previous !== sign && session('guest-sign') === sign) {
          void window.LxmVisitor?.signal('star_guest_pick', null);
        }
      }
      finish();
    } catch (error) {
      v.error(notice, error, () => save(sign, requestId));
    } finally {
      saving = false;
      page.removeAttribute('aria-busy');
    }
  }

  const heading = element('div', null, 'z-choose-heading');
  heading.append(backdrop());
  if (offer) {
    const name = signs[offer];
    page.append(heading, intro('本次浏览的选择', '沿用' + name + '？'));
    const card = element('section', null, 'z-offer-card');
    const words = element('div');
    words.append(element('h3', name), element('p', '保存为我的星座后，首页会优先展示它的每日星语。'));
    card.append(signMedallion(offer, true), words);
    const actions = element('div', null, 'z-offer-actions');
    const defer = button('暂不采用', () => skip(true), 'z-flat-link');
    defer.append(icon('arrow-skip'));
    actions.append(button('使用这个星座', () => save(offer), 'z-primary'),
      button('重新选择', () => v.go('home', { choose: 'sign' }), 'z-secondary'), defer);
    page.append(card, notice, actions);
    return;
  }

  heading.append(intro('我的星座', '选择星座', '点选后即可查看对应星语。'));
  page.append(heading, signGrid(selected, save), notice, button('暂时跳过', () => skip(true), 'z-secondary'));
  if (!v.owner) page.append(element('p', '游客的选择仅在本次浏览中使用。', 'z-footnote'));
}

function summaryCard(v, sign, entry, retry) {
  const card = element('section', null, 'z-summary');
  card.append(backdrop('zodiac/' + sign));
  const content = entry.content || {};
  const textOnly = Boolean(content.text && !content.keyword);
  const reading = element('div', null, 'z-summary-reading');
  const label = element('p', null, 'z-summary-label');
  label.append(icon('spark'), element('span', entry.source_label || (textOnly ? '今日生活灵感' : '今日星运')));
  reading.append(label);
  if (entry.available) {
    if (content.keyword) reading.append(element('h3', content.keyword));
    const overview = content.overview?.match(/^[^。！？]*[。！？]/u)?.[0] || content.overview || content.text;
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
  const link = button(entry.available ? '星座详情' : '重试',
    entry.available ? () => v.go('detail', { sign }) : retry, 'z-summary-link');
  if (entry.available) {
    link.setAttribute('aria-label', '查看星座详情');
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

  function showImage(src, name, generated, reverse) {
    if (!src) return;
    const figure = element('figure', null, 'star-mini-art');
    const image = element('img', null, 'star-mini' + (reverse ? ' z-reversed' : ''));
    image.alt = name || '塔罗牌背';
    image.addEventListener('error', () => figure.remove(), { once: true });
    image.src = src;
    figure.append(image);
    if (generated) figure.append(element('figcaption', 'AI 生成插画'));
    section.append(figure);
  }

  if (v.owner) {
    void v.private('me/tarot').then(result => {
      if (!v.current()) return;
      if (result.available && result.image) {
        showImage(result.image, result.name, result.ai_generated, result.direction === 'reversed');
      } else if (result.state === 'undrawn' && result.card_back) {
        showImage(result.card_back, '塔罗牌背', result.ai_generated, false);
      }
    }).catch(() => {});
  } else if (v.scope.tarot) {
    showImage(art('private/back'), '塔罗牌背', false, false);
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
  let choice = null;
  const guest = session('guest-sign');
  if (v.owner && v.scope.zodiac) {
    try { choice = (await v.private('me/sign')).sign; }
    catch { if (!v.current()) return; }
  }
  if (!v.current()) return;
  const selected = validSign(choice) ? choice : !v.token && validSign(guest) ? guest : v.scope.default_sign;
  v.selectedSign = selected;
  const manual = v.params.get('choose') === 'sign';
  const prompt = !validSign(choice) && (v.owner || !validSign(guest)) && session(skipKey(v)) !== v.scope.date;
  if (v.scope.zodiac && (manual || prompt)) {
    chooseSign(v, selected, !manual && v.owner && validSign(guest) ? guest : null);
    return;
  }

  v.title.textContent = '林小梦';
  v.header({ subtitle: '每日星语' + (v.scope.zodiac ? ' · ' + signs[selected] : ''),
    backIcon: 'home', backLabel: '返回 LXM 主页', action: () => v.go('history', { sign: selected }),
    actionIcon: 'history', actionLabel: '历史' });
  const page = element('div', null, 'z-page z-home');
  const head = element('div', null, 'z-home-head');
  const when = dateParts(v.scope.date);
  head.append(backdrop(), element('p', [when.short, when.week].filter(Boolean).join('　·　'), 'z-home-date'),
    element('h2', '每日星语', 'z-home-title'));
  const phase = element('p', null, 'z-phase');
  head.append(phase);
  if (v.scope.zodiac) {
    const pick = button('', () => v.go('home', { choose: 'sign' }), 'z-home-sign');
    pick.setAttribute('aria-label', '选择我的星座');
    pick.append(icon('sign-' + selected), element('span', signs[selected], 'star-sign-name'), icon('down'));
    head.append(pick);
  }

  const summary = element('div', null, 'z-home-public');
  const actions = element('div', null, 'z-entrances');
  const personal = element('div');
  actions.append(tarotEntrance(v), wishEntrance(v));
  page.append(head, summary, actions, personal);
  v.main.replaceChildren(page);
  if (!v.scope.zodiac) return;
  v.observe(page,'today_page',false);

  async function loadPublic() {
    try {
      const entry = await v.public('today?sign=' + selected);
      if (!v.current()) return;
      phase.replaceChildren();
      if (entry.moon_phase) phase.append(icon('moon'), element('span', entry.moon_phase));
      summary.replaceChildren(summaryCard(v, selected, entry, loadPublic));
    } catch (error) { v.error(summary, error, loadPublic); }
  }
  if (v.owner) void personalGreeting(v, personal);
  await loadPublic();
}
