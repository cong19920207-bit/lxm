import { start } from './page.js';
const controller = new AbortController();
window.addEventListener('pagehide', event => { if (!event.persisted) controller.abort(); });
void start(document.querySelector('[data-star-root]'), { signal: controller.signal });
