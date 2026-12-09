import { button, element, signs } from './view.js';
import { backdrop, dateParts, icon, intro, signGrid, signMedallion, swatch, validSign } from './zodiac.js';

const pageSize = 10;
const directions = [
  ['career', '事业', 'brief'], ['wealth', '财富', 'coins'],
  ['relationship', '感情', 'heart'], ['life', '生活', 'leaf']
];

export function pagination(page, total, size, go) {
  const nav = element('nav', null, 'star-pagination');
  nav.setAttribute('aria-label', '分页');
  if (page > 1) nav.append(button('上一页', () => go(page - 1)));
  if (page * size < total) nav.append(button('下一页', () => go(page + 1)));
  return nav;
}

export function historyTabs(v, sign) {
  const nav = element('nav', null, 'star-tabs z-history-tabs');
  nav.setAttribute('aria-label', '历史分类');
  const selected = validSign(v.params.get('sign')) ? v.params.get('sign') : sign;
  const publicTab = button('公共星语', () => v.go('history', { sign: selected }));
  const tarotTab = button('塔罗历史', () => v.protect('tarot-history', { sign: selected }));
  (v.view.startsWith('tarot') ? tarotTab : publicTab).setAttribute('aria-current', 'page');
  nav.append(publicTab, tarotTab);
  return nav;
}

function showFilter(v, sign, page) {
  const back = () => v.go('history', { sign, page });
  v.title.textContent = '筛选历史星座';
  v.header({ subtitle: '每日星语 · 星座', back, backLabel: '返回公共历史', backIcon: 'back',
    action: back, actionIcon: 'history', actionLabel: '历史' });
  const screen = element('section', null, 'z-page z-filter');
  screen.append(intro('公共星语历史', '选择星座', '查看所选星座近 30 天的公开记录。'),
    signGrid(sign, key => v.go('history', { sign: key })),
    button('返回公共历史', back, 'z-secondary'));
  v.main.replaceChildren(screen);
}

function filterControl(sign, open, change) {
  const control = element('div', null, 'z-filter-control');
  const menu = element('select');
  menu.setAttribute('aria-label', '历史星座');
  for (const [id, name] of Object.entries(signs)) menu.add(new Option(name, id));
  menu.value = sign;
  // Pointer activation opens the illustrated picker. Native option changes also
  // work for keyboard and assistive technology.
  menu.addEventListener('pointerdown', event => { if (event.button === 0) event.preventDefault(); });
  menu.addEventListener('click', event => { event.preventDefault(); open(); });
  menu.addEventListener('keydown', event => {
    if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); open(); }
  });
  menu.addEventListener('change', () => change(menu.value));
  control.append(menu, icon('filter-down'));
  return control;
}

function historyRow(v, row, sign, page) {
  const day = dateParts(row.date);
  const open = button('', () => v.go('history-detail', { sign, day: row.date, page }), 'z-history-row');
  open.setAttribute('aria-label', '查看 ' + row.date);
  const time = element('time', null, 'z-calendar-day');
  time.dateTime = row.date;
  time.append(element('strong', day.day), element('span', day.week));
  const preview = element('span', null, 'z-history-preview');
  if (row.available) {
    if (row.keyword || row.source === 'fallback') preview.append(element('strong', row.keyword || '今日生活灵感'));
    if (row.summary) preview.append(element('span', row.summary));
  } else {
    preview.append(element('strong', '此条星语暂不可用'));
  }
  open.append(time, preview, icon('next'));
  return open;
}

async function historyList(v, sign, page) {
  const open = () => v.go('history', { sign, page, choose: 'filter' });
  const targetHistory = () => v.protect('tarot-history', { sign });
  v.title.textContent = '公共星语历史';
  v.header({ subtitle: '公共记录 · 最近 30 天', back: () => v.go('home'), backLabel: '返回星语首页',
    backIcon: 'back', action: targetHistory, actionIcon: 'cards', actionLabel: '查看塔罗历史' });
  const result = await v.public('history?' + new URLSearchParams({ sign, page, page_size: pageSize }));
  if (!v.current()) return;
  void window.LxmVisitor?.signal('star_history', v.token);
  const empty = !result.list.length;
  const screen = element('section', null, 'z-page z-history' + (empty ? ' z-history-empty' : ''));
  screen.append(intro('最近 30 天', '公共星语历史', empty ? '' : '回看每个星座留在日历里的生活灵感。'),
    historyTabs(v, sign), filterControl(sign, open, key => v.go('history', { sign: key })));
  if (empty) {
    const state = element('div', null, 'z-empty-history');
    state.append(icon('book-empty'), element('p', result.total ? '本页暂无记录' : '近 30 天暂无此星座的公开记录'),
      button('切换星座', open, 'z-secondary'));
    screen.append(state);
  } else {
    const list = element('div', null, 'z-calendar');
    let lastMonth;
    for (const row of result.list) {
      const month = dateParts(row.date).month;
      if (month !== lastMonth) {
        list.append(element('h3', month));
        lastMonth = month;
      }
      list.append(historyRow(v, row, sign, page));
    }
    screen.append(list);
  }
  screen.append(pagination(page, result.total, pageSize, next => v.go('history', { sign, page: next })));
  v.main.replaceChildren(screen);
  v.observe(screen,'public_history',false);
}

function detailHero(sign, item, date) {
  const hero = element('div', null, 'z-detail-hero');
  const day = dateParts(date);
  hero.append(backdrop('zodiac/' + sign), element('p', day.dotted + '　·　' + day.week, 'z-detail-date'),
    element('h2', signs[sign], 'z-title'));
  if (item.content.keyword) {
    const keyword = element('p', '关键词　·　' + item.content.keyword, 'z-detail-keyword');
    const rule = element('span', null, 'z-keyword-rule');
    rule.append(icon('spark-detail'));
    hero.append(keyword, rule);
  }
  return hero;
}

function formalReading(sign, item, day) {
  const content = item.content;
  const body = element('div', null, 'z-reading-body');
  const overview = element('section', null, 'z-overview');
  overview.append(element('h3', '综合'), element('h4', content.theme), element('p', content.overview));
  if (item.source_label) overview.prepend(element('p', item.source_label, 'z-source-label'));
  body.append(overview);

  const areas = element('section', null, 'z-directions');
  const grid = element('div', null, 'z-directions-grid');
  for (const [key, label, artName] of directions) {
    if (!content[key]) continue;
    const area = element('div', null, 'z-direction z-direction-' + key);
    const heading = element('h4');
    const disc = element('span', null, 'z-direction-disc');
    disc.append(icon(artName));
    heading.append(disc, element('span', label));
    area.append(heading, element('p', content[key]));
    grid.append(area);
  }
  if (grid.childElementCount) {
    areas.append(element('h3', '生活里的四个方向'), grid);
    body.append(areas);
  }

  const luck = element('section', null, 'z-luck');
  const items = element('div', null, 'z-luck-grid');
  for (const [key, label] of [['color_name', '幸运色'], ['number', '幸运数字'], ['item', '幸运物']]) {
    if (content[key] == null) continue;
    const tile = element('div');
    const value = element('p');
    if (key === 'color_name') {
      const sample = swatch(content.color_hex);
      if (sample) value.append(sample);
    }
    value.append(element('span', content[key]));
    tile.append(element('h4', label), value);
    items.append(tile);
  }
  if (items.childElementCount) {
    luck.append(element('h3', '今日幸运'), items);
    body.append(luck);
  }

  const advice = element('div', null, 'z-advice');
  for (const [key, label] of [['do', '宜'], ['avoid', '忌']]) {
    if (!content[key]?.length) continue;
    const line = element('div');
    const value = Array.isArray(content[key]) ? content[key].join('、') : content[key];
    line.append(element('h3', label), element('p', value));
    advice.append(line);
  }
  if (advice.childElementCount) body.append(advice);
  if (content.greeting) {
    const greeting = element('section', null, 'z-reading-greeting');
    const heading = element('h3');
    heading.append(icon('feather'), element('span', '小梦寄语'));
    greeting.append(heading, element('p', content.greeting));
    body.append(greeting);
  }
  return [detailHero(sign, item, day), body];
}

function fallbackReading(sign, date, content) {
  const head = element('div', null, 'z-fallback-head');
  head.append(backdrop(), intro(dateParts(date).short, signs[sign]));
  const card = element('section', null, 'z-fallback-card');
  const heading = element('h3');
  heading.append(icon('feather-gold'), element('span', '今日生活灵感'));
  card.append(heading, element('p', content.text || content.overview || content.theme));
  return [head, card];
}

async function detail(v, sign, past, page) {
  const day = past ? v.params.get('day') || v.scope.date : v.scope.date;
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) throw new Error('日期无效');
  const toHistory = () => v.go('history', { sign, ...(past ? { page } : {}) });
  const historyLabel = past && day !== v.scope.date ? '返回公共历史' : '查看公共历史';
  v.title.textContent = past ? '历史星语' : '今日星座详情';
  const header = {
    subtitle: (past ? signs[sign] : '每日星语') + ' · ' + dateParts(day).short,
    back: past ? toHistory : () => v.go('home'),
    backLabel: past ? '返回星语历史列表' : '返回星语首页', backIcon: 'back',
    action: toHistory, actionIcon: 'history', actionLabel: '历史'
  };
  v.header(header);
  if(!past)v.observe(v.root,'today_page',false);
  const explicit = past || validSign(v.params.get('sign')) || validSign(v.params.get('reading'));
  const path = (past ? 'history/' + day : 'today') + (explicit ? '?sign=' + sign : '');
  const item = await v.public(path);
  if (!v.current()) return;
  if (!past) v.rememberToday(path, item);
  if (validSign(item.sign)) sign = v.selectedSign = item.sign;
  void window.LxmVisitor?.signal(past ? 'star_history' : 'star_detail', v.token);
  const screen = element('article', null, 'z-page');
  const date = item.date || day;
  if (!past && date !== day) v.header({...header, subtitle:'每日星语 · ' + dateParts(date).short});
  const historyLink = button(historyLabel, toHistory, 'z-secondary');
  if (!item.available) {
    v.header({ ...header, subtitle: '每日星语' });
    screen.classList.add('z-unavailable');
    screen.append(signMedallion(sign), element('h2', '这一天的星语暂不可用'),
      element('p', signs[sign] + '　·　' + dateParts(date).dotted),
      button('重试', v.reload, 'z-primary'), historyLink);
  } else {
    const short = item.source === 'fallback' && !!item.content?.text;
    screen.classList.add(short ? 'z-fallback' : 'z-detail');
    screen.append(...(short ? fallbackReading(sign, date, item.content) : formalReading(sign, item, date)));
    if (item.disclosure) screen.append(element('p', item.disclosure, 'z-footnote z-disclosure'));
    screen.append(historyLink);
  }
  v.main.replaceChildren(screen);
  if(!past)v.observe(screen,'today_page',false);
  if(item.available){
    for(const line of screen.querySelectorAll('.z-overview p:not(.z-source-label),.z-direction p,.z-fallback-card p')){
      v.observe(line,past?'public_record':'today_shown');
    }
    if(!past)v.observe(screen.querySelector('.z-reading-greeting p'),'public_message_shown');
  }
}

export async function publicView(v) {
  const arg = v.params.get('sign');
  const sign = validSign(arg) ? arg : validSign(v.params.get('reading')) ? v.params.get('reading') : v.scope.default_sign;
  const page = Math.max(1, parseInt(v.params.get('page'), 10) || 1);
  v.selectedSign = sign;
  if (v.view === 'history') {
    if (v.params.get('choose') === 'filter') showFilter(v, sign, page);
    else await historyList(v, sign, page);
  } else {
    await detail(v, sign, v.view === 'history-detail', page);
  }
}
