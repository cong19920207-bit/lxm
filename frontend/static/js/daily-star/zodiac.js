import { art } from './art.js';
import { button, element, signs } from './view.js';

export const validSign = sign => Object.hasOwn(signs, sign);

export function dateParts(value) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value || '');
  if (!match) return { short: '', dotted: '', week: '', month: '', day: '' };
  const [, year, month, day] = match;
  const weekday = new Date(value + 'T00:00:00Z').getUTCDay();
  return {
    short: Number(month) + ' 月 ' + Number(day) + ' 日',
    dotted: [year, month, day].join('.'),
    week: '星期' + '日一二三四五六'[weekday],
    month: year + ' 年 ' + Number(month) + ' 月',
    day: Number(day)
  };
}

export function picture(name, className) {
  const image = element('img', null, className);
  image.alt = '';
  image.draggable = false;
  image.src = art(name);
  return image;
}

export const icon = name => picture('icon/' + name, 'z-icon');

export function backdrop(name = 'hero') {
  const frame = element('div', null, 'z-backdrop');
  frame.setAttribute('aria-hidden', 'true');
  frame.append(picture(name, 'z-scene'));
  return frame;
}

export function intro(eyebrow, title, description) {
  const box = element('div', null, 'z-intro');
  if (eyebrow) box.append(element('p', eyebrow, 'z-kicker'));
  box.append(element('h2', title, 'z-title'));
  if (description) box.append(element('p', description, 'z-description'));
  return box;
}

export function swatch(color) {
  if (!/^#[0-9a-f]{6}$/i.test(color)) return null;
  const sample = element('span', null, 'star-swatch');
  sample.style.backgroundColor = color;
  sample.setAttribute('aria-hidden', 'true');
  return sample;
}

export function signMedallion(sign, offer = false) {
  const medal = element('span', null, 'z-medallion' + (offer ? ' z-medallion-offer' : ''));
  const kind = offer ? 'offer' : 'empty';
  const constellation = offer && sign === 'libra';
  const glyph = icon(constellation ? 'constellation-libra' : 'sign-' + sign);
  if (constellation) glyph.classList.add('z-constellation');
  medal.append(icon(kind + '-ring-outer'), icon(kind + '-ring-inner'), glyph);
  return medal;
}

export function signGrid(selected, onSelect) {
  const grid = element('div', null, 'z-sign-grid');
  const groups = ['fire', 'earth', 'air', 'water'];
  for (const [i, [key, name]] of Object.entries(signs).entries()) {
    const item = button('', () => onSelect(key), 'z-sign-option');
    item.setAttribute('aria-pressed', String(key === selected));
    const marker = element('span', null, 'z-sign-marker');
    marker.append(icon('sign-disc-' + groups[i % groups.length]), icon('sign-' + key));
    item.append(marker, element('span', name));
    if (key === selected) {
      const check = element('span', null, 'z-sign-check');
      check.append(icon('sign-check-disc'), icon('check'));
      item.append(check);
    }
    grid.append(item);
  }
  return grid;
}
