import { art } from './art.js';
import { element } from './view.js';

function control(className) {
  const button = element('button', null, 'star-bar-control ' + className);
  button.type = 'button';
  const image = element('img');
  image.alt = '';
  button.append(image);
  return button;
}

export function mountHeader(root) {
  const bar = root.querySelector('header');
  const back = control('star-bar-back');
  const action = control('star-bar-action');
  const identity = element('div', null, 'star-bar-identity');
  const avatar = element('img', null, 'star-bar-avatar');
  avatar.alt = '';
  avatar.src = art('avatar');
  const labels = element('div', null, 'star-bar-labels');
  const title = element('h1', '每日星语');
  const subtitle = element('p', '林小梦');
  labels.append(title, subtitle);
  identity.append(avatar, labels);
  bar.replaceChildren(back, identity, action);

  function configure(button, label, icon, callback) {
    button.hidden = typeof callback !== 'function';
    button.onclick = callback || null;
    if (button.hidden) return;
    button.setAttribute('aria-label', label);
    const dark = root.classList.contains('star-tarot-page') && ['back', 'history'].includes(icon);
    button.firstElementChild.src = art('icon/' + icon + (dark ? '-dark' : ''));
  }

  function update(options) {
    if (options.title != null) title.textContent = options.title;
    subtitle.textContent = options.subtitle || '每日星语';
    const backIcon = options.backIcon === 'home' ? 'back' : (options.backIcon || 'back');
    configure(back, options.backLabel || '返回', backIcon, options.back);
    configure(action, options.actionLabel || '历史', options.actionIcon || 'history', options.action);
  }
  return { title, update };
}
