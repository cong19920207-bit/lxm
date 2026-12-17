// Shared by the document opening and the isolated admin preview. No storage or media calls.
import './home-daylight.js';

const duration = 10000;
const layers = period => `
  <img class="knock-window" src="${period.url}" alt="">
  <div class="knock-person">
    <img class="knock-body" src="/static/images/home-scene/v4/character.2816096f87aa.webp" alt="">
    <img class="knock-eyes" src="/static/images/home-scene/v4/blink_crop.33f4a94e6931.webp" alt="">
  </div>
  <div class="knock-shade"></div>
  <div class="knock-caption" dir="auto"><span></span><i aria-hidden="true"></i></div>`;

const unit = value => Math.max(0, Math.min(1, value));
const ease = value => { const t = unit(value); return t * t * (3 - 2 * t); };

// Finish each line early enough to read it. A comma spends extra time before the next glyph.
function type(chars, progress) {
  const weights = chars.map(c => /[，,、]/u.test(c) ? 1.65 : 1);
  let left = unit(progress) * weights.reduce((sum, n) => sum + n, 0);
  return chars.filter((_, i) => { const visible = left > 0; left -= weights[i]; return visible; }).join('');
}

export function captionAt(ms, first, second) {
  if (ms < 2800) return '';
  if (ms < 5100) return type(first, (ms - 2800) / 1700);
  if (ms < 6000) return first.slice(0, Math.ceil(first.length * (1 - unit((ms - 5100) / 730)))).join('');
  return type(second, (ms - 6000) / 2350);
}

export class EntryPerformance {
  constructor(doc = document, period = HomeDaylight.current()) {
    this.host = doc.defaultView;
    const scene = this.scene = doc.createElement('div');
    scene.className = 'knock-scene';
    scene.innerHTML = layers(period);
    const find = selector => scene.querySelector(selector);
    this.person = find('.knock-person');
    this.blink = find('.knock-eyes');
    this.caption = find('.knock-caption');
    this.line = find('.knock-caption span');
    this.cursor = find('.knock-caption i');
    this.setWeather(period);
    const images = [...scene.querySelectorAll('img:not(.knock-lamp)')];
    for (const image of images) image.onerror = () => this.stop('unavailable');
    this.ready = Promise.all(images.map(img => img.decode())).then(() => {
      if (this.ended) return false;
      this.available = images.every(img => img.naturalWidth > 0);
      return this.available;
    }, () => false);
  }

  setBackground(period, url) {
    // Finish decoding the initial layers before changing the window behind them.
    this.ready.then(ready => {
      if (!ready || (this.ended && !this.scene.classList.contains('is-still'))) return;
      this.scene.querySelector('.knock-window').src = url;
      this.setWeather(period);
    });
  }

  setWeather(period) {
    const doc = this.scene.ownerDocument;
    this.scene.dataset.homePeriod = period.id;
    this.scene.querySelector('.knock-rain')?.remove();
    const lamp = this.scene.querySelector('.knock-lamp');
    if (!period.lamp) lamp?.remove();
    else if (!lamp) {
      const light = doc.createElement('img');
      light.className = 'knock-lamp';
      light.alt = '';
      light.src = '/static/images/home-scene/v4/lamp_glow.a1425ca6fb0a.webp';
      light.onerror = () => light.remove();
      this.person.before(light);
    }
    if (period.id !== 'rain') return;
    const rain = doc.createElement('div');
    rain.className = 'knock-rain';
    this.person.before(rain);
    for (let i = 0; i < 34; i++) {
      const drop = doc.createElement('i');
      drop.style.left = (i * 37 % 101) + '%';
      drop.style.animationDelay = (-i * 0.73) + 's';
      drop.style.animationDuration = (1.8 + (i % 6) * 0.7) + 's';
      rain.append(drop);
    }
  }

  play(root, {first_text, second_text}, onEnd) {
    if (!this.available || this.started || this.ended) return false;
    const screen = root.querySelector('.home-loading-screen');
    const avatar = screen?.querySelector('#loading-avatar');
    if (!avatar?.naturalWidth || !screen.querySelector('#home-loading-hero')?.naturalWidth) return false;
    this.screen = screen;
    this.started = true;
    this.onEnd = onEnd;
    this.first = Array.from(first_text);
    this.second = Array.from(second_text);
    this.startTime = this.host.performance.now();
    screen.append(this.scene);
    screen.classList.add('is-knocking');
    const tick = () => {
      if (this.ended) return;
      const ms = this.host.performance.now() - this.startTime;
      try {
        this.draw(ms);
      } catch {
        this.stop('unavailable');
        return;
      }
      if (ms >= duration) this.stop('complete');
      else this.frame = this.host.requestAnimationFrame(tick);
    };
    tick();
    if (this.ended) return false;
    this.deadline = this.host.setTimeout(tick, duration);
    return true;
  }

  draw(ms) {
    // Track the actual avatar centre during the initial brand animation and on resize.
    if (ms < 2800 || !this.opened) {
      const opening = ease((ms - 900) / 1900);
      const box = this.screen.getBoundingClientRect();
      const avatar = this.screen.querySelector('.loading-avatar-stack').getBoundingClientRect();
      const x = avatar.left + avatar.width / 2 - box.left;
      const y = avatar.top + avatar.height / 2 - box.top;
      const radius = 48 + opening * Math.hypot(box.width / 2, box.height - y);
      this.scene.style.clipPath = opening === 1 ? 'none' : `circle(${radius}px at ${x}px ${y}px)`;
      this.scene.style.opacity = String(ease((ms - 100) / 520));
      this.scene.style.setProperty('--turn', (1 - ease(ms / 730)) * -44 + 'deg');
      const face = this.person.offsetHeight * .226;
      this.scene.style.setProperty('--lift', ((y - face) * (1 - opening)) + 'px');
      this.scene.style.setProperty('--zoom', String(opening + (1 - opening) * 145 / this.person.offsetWidth));
      this.screen.style.setProperty('--knock-fade', String(1 - ease((ms - 900) / 650)));
      this.opened = opening === 1;
    }
    const close = Math.max(...[2000, 5670, 7890].map(at => ease(1 - Math.abs(at - ms) / 110)));
    this.blink.style.opacity = String(close);
    this.blink.style.clipPath = `inset(${48 * (1 - close)}% 0)`;
    const text = captionAt(ms, this.first, this.second);
    if (this.line.textContent !== text) this.line.textContent = text;
    this.caption.style.opacity = ms >= 2800 ? '1' : '0';
    const fall = unit((ms - 9000) / 900);
    this.cursor.style.transform = `translateY(${fall * fall * 60}px) scaleY(${1 - ease(fall * 3) * .81})`;
    this.cursor.style.opacity = String(1 - fall);
  }

  stop(reason = 'cancelled') {
    if (this.ended) return;
    this.ended = true;
    this.host.clearTimeout(this.deadline);
    this.host.cancelAnimationFrame(this.frame);
    if (reason === 'complete') this.scene.classList.add('is-still');
    else this.clear();
    this.onEnd?.(reason);
    this.onEnd = null;
  }

  clear() {
    this.scene.remove();
    this.screen?.classList.remove('is-knocking');
    this.screen?.style.removeProperty('--knock-fade');
  }
}
