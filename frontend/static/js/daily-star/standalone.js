import { start } from './page.js';
const controller = new AbortController();
window.addEventListener('pagehide', () => controller.abort(), { once: true });
window.addEventListener('pageshow', event => { if (event.persisted) location.reload(); });
void start(document.querySelector('[data-star-root]'), { signal: controller.signal });
