import { button, element } from './view.js';
import { dateParts, picture } from './zodiac.js';

export function dateLabel(value, includeWeekday = false) {
  const date = dateParts(value);
  return includeWeekday && date.week ? date.short + '  ·  ' + date.week : date.short;
}

export function icon(name) {
  return picture('icon/tarot-' + name, 'tarot-icon');
}

export function cardPicture(v, src, name, size, reversed, retry) {
  const frame = element('div', null, 'star-art tarot-frame tarot-frame-' + size);
  const img = element('img', null, reversed ? 'tarot-image star-reversed' : 'tarot-image');
  img.alt = name;
  img.decoding = 'async';
  img.onerror = () => {
    if (!v.current() || !frame.isConnected) return;
    frame.classList.add('tarot-image-error');
    const action = button('重试图片', retry, 'tarot-image-retry');
    if (size === 'thumb') {
      action.setAttribute('aria-label', '重试图片 ' + name);
      frame.replaceChildren(action);
    } else {
      frame.replaceChildren(element('span', '卡面暂时加载失败'), action);
    }
  };
  frame.append(img);
  img.src = src;
  return frame;
}

export function illustration(v, record, isBack, retry) {
  const figure = element('figure', null, 'tarot-illustration');
  const source = isBack ? record.card_back : record.image;
  if (source) {
    figure.append(cardPicture(v, source, isBack ? '塔罗牌背' : record.name,
      isBack ? 'back' : 'face', !isBack && record.direction === 'reversed', retry));
  }
  return figure;
}

export function directionTag(direction) {
  return element('span', direction === 'reversed' ? '逆位' : '正位', 'tarot-direction');
}

export function dateLine(date) {
  const node = element('time', dateLabel(date, true), 'tarot-date');
  if (date) node.dateTime = date;
  return node;
}

export function reading(v, record, retry) {
  const section = element('section', null, 'tarot-reading');
  section.append(dateLine(record.date), element('h2', record.name, 'tarot-title'),
    illustration(v, record, false, retry));

  const meaning = element('section', null, 'tarot-meaning');
  meaning.setAttribute('aria-label', '牌面解读');
  const tags = element('div', null, 'tarot-meaning-tags');
  tags.append(directionTag(record.direction), element('span', (record.keywords || []).join('  ·  ')));
  meaning.append(tags, element('p', record.meaning));
  const tip = element('section', null, 'tarot-tip');
  const heading = element('h3');
  heading.append(icon('feather'), document.createTextNode('生活提示'));
  tip.append(heading, element('p', record.inspiration));
  section.append(meaning, tip);
  return section;
}

export async function revealCard(v, drawView, section, display) {
  const back = drawView.querySelector('.tarot-frame-back');
  const front = section.querySelector('.tarot-frame-face');
  const image = front?.querySelector('img');
  const motion = matchMedia('(prefers-reduced-motion: no-preference)');
  if (!motion.matches || !back?.querySelector('img') || !image?.decode) return display();

  // Decode the actual result in place, so slow or failed artwork can still use the normal reading and retry UI.
  section.hidden = true;
  drawView.after(section);
  let timeout;
  const ready = await Promise.race([
    image.decode().then(() => true, () => false),
    new Promise(resolve => { timeout = setTimeout(() => resolve(false), 1800); })
  ]);
  clearTimeout(timeout);
  if (!v.current() || !drawView.isConnected) return;
  section.hidden = false;
  if (!ready || !motion.matches || !back.querySelector('img')) return display();

  const start = back.getBoundingClientRect();
  const flip = element('div', null, 'tarot-flip');
  const glint = element('span', null, 'tarot-glint');
  section.classList.add('tarot-from-draw', 'tarot-turning');
  section.inert = true;
  display();
  front.replaceWith(flip);
  flip.append(back, front);
  front.append(glint);
  const end = flip.getBoundingClientRect();
  flip.style.setProperty('--start-y', (start.top + start.height / 2 - end.top - end.height / 2) + 'px');
  flip.style.setProperty('--start-scale', start.width / front.offsetWidth);
  flip.classList.add('is-turning');
  const turn = flip.getAnimations()[0];
  if (turn) await turn.finished.catch(() => {}); // Navigation or a motion preference change can cancel the turn.
  glint.remove();
  flip.replaceWith(front);
  section.classList.remove('tarot-turning');
  section.inert = false;
}

export function historyRow(v, card, open, retry) {
  const row = element('article', null, 'tarot-history-row');
  if (card.available && card.image) {
    row.append(cardPicture(v, card.image, card.name, 'thumb', card.direction === 'reversed', retry));
  } else {
    row.append(element('span', null, 'tarot-no-thumbnail'));
  }
  const copy = element('div', null, 'tarot-row-copy');
  const time = element('time', dateLabel(card.date));
  time.dateTime = card.date;
  const title = card.available ? card.name : '记录暂不可用';
  copy.append(time, element('h3', title));
  const action = button('', open, 'tarot-row-open');
  action.setAttribute('aria-label', '查看这张牌，' + title + '，' + dateLabel(card.date));
  row.append(copy);
  if (card.available) row.append(directionTag(card.direction));
  row.append(icon('next'), action);
  return row;
}
