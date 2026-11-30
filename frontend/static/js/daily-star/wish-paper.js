import { art } from './art.js';
import { button, element } from './view.js';

export const wishStates = { all: '全部', pending: '期待中', realized: '已实现', archived: '已归档' };
const listTitles = { all: '我的记录', pending: '期待中的心愿', realized: '已实现的心愿', archived: '已归档的心愿' };
const businessDate = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: 'numeric', day: 'numeric'
});

export function wishDate(value, full = false) {
  if (!value) return '';
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return '';
  const parts = Object.fromEntries(businessDate.formatToParts(parsed).map(part => [part.type, part.value]));
  return full
    ? [parts.year, parts.month.padStart(2, '0'), parts.day.padStart(2, '0')].join('.')
    : parts.month + ' 月 ' + parts.day + ' 日';
}

function artwork(name, className) {
  const layer = element('span', null, 'wish-art ' + className);
  layer.setAttribute('aria-hidden', 'true');
  layer.style.backgroundImage = 'url("' + art(name) + '")';
  return layer;
}

export function wishIcon(name, className = '') {
  return artwork('icon/wish-' + name, 'wish-icon ' + className);
}

export function heading(kicker, title) {
  const group = element('div', null, 'wish-heading');
  group.append(element('p', kicker, 'wish-kicker'), element('h2', title, 'wish-title'));
  return group;
}

const stateOf = wish => wish.archived ? 'archived' : wish.status;

function smallStamp(state) {
  const stamp = element('span', null, 'wish-small-stamp wish-' + state);
  stamp.append(
    wishIcon('mini-' + state + '-base', 'wish-small-base'),
    wishIcon('mini-' + state + '-star', 'wish-small-mark'),
    element('span', wishStates[state])
  );
  return stamp;
}

function seal(state) {
  const stamp = element('span', null, 'wish-seal wish-' + state);
  if (state === 'realized') {
    stamp.append(wishIcon('realized-wax', 'wish-seal-wax'), wishIcon('realized-ring', 'wish-seal-wax-ring'),
      wishIcon('realized-highlight', 'wish-seal-highlight'));
  } else {
    stamp.append(wishIcon(state + '-ink', 'wish-seal-ink'), wishIcon(state + '-ring', 'wish-seal-ring'),
      artwork('wish-' + state + '-inner', 'wish-seal-inner'));
  }
  stamp.append(state === 'archived' ? wishIcon('archive', 'wish-seal-archive') : wishIcon(state + '-star', 'wish-seal-star'),
    element('span', wishStates[state], 'wish-seal-label'), wishIcon(state + '-dot', 'wish-seal-dot'));
  return stamp;
}

function stripPaper() {
  const material = element('span', null, 'wish-strip-material');
  material.setAttribute('aria-hidden', 'true');
  material.append(wishIcon('list-edge', 'wish-strip-edge'), artwork('wish-list-paper', 'wish-strip-face'));
  return material;
}

export function quotedWish(wish) {
  const quote = element('div', null, 'wish-quote');
  quote.append(stripPaper(), wishIcon('reflection-star', 'wish-quote-star'), element('p', wish.body));
  return quote;
}

function wishRow(wish, open) {
  const row = button('', () => open(wish), 'wish-row');
  row.dataset.wishId = wish.id;
  row.setAttribute('aria-label', '查看心愿，' + wish.body);
  const meta = element('span', null, 'wish-row-meta');
  meta.append(smallStamp(stateOf(wish)), element('span', [wish.category, wishDate(wish.created_at)].filter(Boolean).join('  ·  ')));
  row.append(stripPaper(), meta, element('span', wish.body, 'wish-row-body'), wishIcon('next', 'wish-row-next'));
  return row;
}

export function folio(wish) {
  const paper = element('article', null, 'wish-folio');
  paper.dataset.wishId = wish.id;
  const head = element('div', null, 'wish-folio-head');
  head.append(element('span', '投递日期'), element('p', wishDate(wish.created_at)));
  const meta = element('dl', null, 'wish-folio-meta');
  for (const [label, value] of [['分类', wish.category || '未分类'], ['期望日期', wishDate(wish.expected_date, true) || '未设置']]) {
    const field = element('div');
    field.append(element('dt', label), element('dd', value));
    meta.append(field);
  }
  paper.append(wishIcon('detail-bottom', 'wish-folio-bottom'), wishIcon('detail-middle', 'wish-folio-middle'),
    artwork('wish-detail-paper', 'wish-folio-face'), wishIcon('detail-tape', 'wish-folio-tape'),
    head, seal(stateOf(wish)), element('p', wish.body, 'wish-folio-body'), meta);
  return paper;
}

export function writingPaper(control, isReflection) {
  const paper = element('div', null, 'wish-writing-paper' + (isReflection ? ' wish-writing-long' : ''));
  const counter = element('span', '', 'wish-character-count');
  const length = () => Array.from(control.value).length;
  const update = () => { counter.textContent = length() + ' / 200'; };
  const limit = () => {
    if (length() > 200) control.value = Array.from(control.value).slice(0, 200).join('');
    update();
  };
  control.addEventListener('input', event => event.isComposing ? update() : limit());
  control.addEventListener('compositionend', limit);
  update();
  paper.append(artwork(isReflection ? 'wish-reflection-paper' : 'wish-form-paper', 'wish-writing-face'),
    wishIcon('form-tape', 'wish-writing-tape'), control, counter);
  return paper;
}

function bottle(summary) {
  const header = element('div', null, 'wish-summary');
  const counts = element('dl', null, 'wish-counts');
  for (const key of ['pending', 'realized']) {
    const group = element('div', null, 'wish-count-' + key);
    group.append(element('dt', wishStates[key]), element('dd', summary[key]));
    counts.append(group);
  }
  header.append(heading('我的心愿', '心愿簿'), counts);
  return header;
}

function footer(enabled, compose) {
  const dock = element('div', null, 'wish-dock');
  const send = button('', compose, 'wish-send');
  send.disabled = !enabled;
  const envelope = element('span', null, 'wish-envelope');
  envelope.append(wishIcon(enabled ? 'envelope' : 'disabled-envelope', 'wish-envelope-drawing'),
    wishIcon(enabled ? 'wax' : 'disabled-wax', 'wish-envelope-wax'));
  send.append(envelope, element('span', enabled ? '投递一个新心愿' : '暂停投递'),
    wishIcon(enabled ? 'send-arrow' : 'lock', 'wish-send-end'));
  dock.append(send);
  return dock;
}

function receipt(blessing) {
  const note = element('div', null, 'wish-receipt');
  note.setAttribute('role', 'status');
  note.append(artwork('wish-success-paper', 'wish-receipt-paper'), wishIcon('success-check', 'wish-receipt-check'),
    element('strong', '心愿已投递'));
  if (blessing) note.append(element('p', blessing));
  return note;
}

export function wishBook({ data, filter, enabled, posted, onFilter, onOpen, onCompose, pages }) {
  const book = element('section', null, 'wish-book');
  book.style.setProperty('--wish-bottle-art', 'url("' + art('wish') + '")');
  const scroll = element('div', null, 'wish-book-scroll');
  scroll.append(bottle(data.summary));
  const content = element('div', null, 'wish-book-content');
  if (posted) {
    book.classList.add('wish-book-posted');
    content.append(receipt(posted.blessing));
  }
  if (!enabled) {
    book.classList.add('wish-book-paused');
    content.append(element('p', '心愿簿已暂停新增，可查看或删除已有心愿。', 'wish-pause-note'));
  }
  const filters = element('nav', null, 'wish-filters');
  filters.setAttribute('aria-label', '心愿筛选');
  for (const [key, label] of Object.entries(wishStates)) {
    const tab = button(label, () => { if (filter !== key) onFilter(key); });
    tab.setAttribute('aria-pressed', String(key === filter));
    filters.append(tab);
  }
  content.append(filters, element('h3', listTitles[filter], 'wish-records-title'));
  const records = element('div', null, 'wish-records');
  for (const wish of data.list) records.append(wishRow(wish, onOpen));
  if (!data.list.length) {
    const empty = element('div', null, 'wish-empty');
    const emblem = element('div', null, 'wish-empty-emblem');
    emblem.append(wishIcon('empty-base', 'wish-empty-base'), wishIcon('empty-star', 'wish-empty-star'));
    empty.append(emblem, element('p', '把一个小小的期待收藏起来吧'));
    records.append(empty);
  }
  content.append(records);
  if (pages.childElementCount) content.append(pages);
  scroll.append(content);
  const topArt = element('div', null, 'wish-book-top-art');
  topArt.setAttribute('aria-hidden', 'true');
  book.append(topArt, scroll, footer(enabled, onCompose));
  return book;
}
