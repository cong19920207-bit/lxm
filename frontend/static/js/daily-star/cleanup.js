import { request } from './scope.js';
import { button, element, readToken } from './view.js';

const retainedDraw = '今天已使用的抽牌次数仍然有效。';
const recordTypes = ['本人星座设置', '塔罗抽牌记录', '心愿和感想', '当日个人寄语'];

export function mountCleanup(root, signal) {
  const host = root.querySelector('[data-star-cleanup]');
  if (!host) return;
  host.setAttribute('aria-labelledby', 'star-cleanup-label');
  host.innerHTML = `
    <h2 class="star-cleanup-label" id="star-cleanup-label">数据管理</h2>
    <div class="star-cleanup-card">
      <button class="star-cleanup-trigger" type="button" aria-labelledby="star-cleanup-title" aria-describedby="star-cleanup-description" aria-expanded="false" aria-controls="star-cleanup-content">
        <span class="star-cleanup-icon" aria-hidden="true">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" focusable="false"><path d="M3 6h18M9 6V3h6v3M5 6l1 14h12l1-14M10 10v6m4-6v6"/></svg>
        </span>
        <span><span class="star-cleanup-title" id="star-cleanup-title">清理每日星语数据</span><span class="star-cleanup-description" id="star-cleanup-description">星座、塔罗、心愿与个人寄语</span></span>
        <svg class="star-cleanup-chevron" width="14" height="14" viewBox="0 0 14 14" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="m5 3 4 4-4 4"/></svg>
      </button>
      <div class="star-cleanup-content" id="star-cleanup-content" data-clear-steps aria-live="polite" hidden></div>
    </div>`;
  const trigger = host.querySelector('button');
  const area = host.querySelector('[data-clear-steps]');
  let revision = 0;

  function reset() {
    revision++;
    area.replaceChildren();
    area.hidden = true;
    trigger.disabled = false;
    trigger.setAttribute('aria-expanded', 'false');
  }
  function close() {
    reset();
    trigger.focus();
  }
  function show(content, ...rest) {
    trigger.setAttribute('aria-expanded', 'true');
    area.hidden = false;
    area.replaceChildren(content, ...rest);
  }
  function actions(label, action, danger = false) {
    const group = element('div', null, 'star-cleanup-actions');
    group.append(button('取消', close, 'star-cleanup-button is-secondary'),
      button(label, action, danger ? 'star-cleanup-button is-danger' : 'star-cleanup-button'));
    return group;
  }
  function note(text = retainedDraw) {
    return element('p', text, 'star-cleanup-note');
  }
  function showReceipt(key) {
    const receipt = element('div', null, 'star-cleanup-receipt');
    const mark = element('span', null, 'star-cleanup-receipt-mark');
    mark.setAttribute('aria-hidden', 'true');
    mark.innerHTML = '<svg width="17" height="17" viewBox="0 0 17 17" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" focusable="false"><path d="m4 9 3 3 6-7"/></svg>';
    const collapse = button('收起', close, 'star-cleanup-collapse');
    receipt.append(mark, element('h3', '每日星语数据已清理', 'star-cleanup-subtitle'), note('操作编号 ' + key), collapse);
    show(receipt);
    collapse.focus({ preventScroll: true });
  }

  const privateSections = host.closest('#settings-private-sections');
  const identityObserver = new MutationObserver(() => { if (privateSections.hidden) reset(); });
  if (privateSections) identityObserver.observe(privateSections, { attributes: true, attributeFilter: ['hidden'] });
  host.hidden = false;
  signal.addEventListener('abort', () => { identityObserver.disconnect(); reset(); }, { once: true });
  window.addEventListener('storage', event => { if (event.key === 'token' || event.key === null) reset(); }, { signal });
  trigger.addEventListener('click', () => {
    if (!area.hidden) { close(); return; }
    const token = readToken();
    if (!token) return;
    const id = ++revision;
    const current = () => id === revision && !signal.aborted && readToken() === token && root.contains(host);
    const api = (path, options = {}) => request(path, { ...options, token, signal });
    const continueCleanup = async () => {
      try {
        const bound = await api('me/cleanup');
        if (!current()) return;
        const key = crypto.randomUUID();
        const body = { ...bound, operation_id: key, confirmed: true };
        async function complete() {
          if (!current() || trigger.disabled) return;
          trigger.disabled = true;
          show(note('正在清理…'));
          try {
            let receipt;
            try { receipt = await api('me/cleanup', { method: 'POST', body }); }
            catch (error) {
              if (error.name === 'AbortError') throw error;
              receipt = await api('me/cleanup/' + key);
            }
            if (!current()) return;
            if (receipt.operation_id !== key || receipt.state !== 'success') throw new Error('清理尚未完成');
            const fresh = await api('me/cleanup');
            if (!current()) return;
            if (fresh.account_id !== bound.account_id || fresh.generation !== bound.generation + 1) { close(); return; }
            try {
              sessionStorage.removeItem('daily-star:draw:' + bound.account_id + ':' + bound.generation);
              sessionStorage.removeItem('daily-star:skip:' + bound.account_id);
            } catch {}
            if (typeof BroadcastChannel !== 'undefined') {
              const channel = new BroadcastChannel('lxm-daily-star-clear');
              channel.postMessage({ account: bound.account_id, generation: fresh.generation });
              channel.close();
            }
            showReceipt(key);
          } catch (error) {
            if (current() && error.name !== 'AbortError') show(note('暂未确认清理结果'), actions('核对并重试', complete));
          } finally {
            if (current()) trigger.disabled = false;
          }
        }
        const confirmation = element('div', null, 'star-cleanup-confirmation');
        const title = element('h3', '确认清理每日星语数据？', 'star-cleanup-subtitle');
        title.tabIndex = -1;
        confirmation.append(title, element('p', '本账号的四类星语记录将被删除，无法恢复。', 'star-cleanup-warning'),
          note(), actions('确认清理', complete, true));
        show(confirmation);
        title.focus({ preventScroll: true });
      } catch {
        if (current()) show(note('暂时无法读取清理状态'), actions('重试', continueCleanup));
      }
    };
    const list = element('ul', null, 'star-cleanup-list');
    for (const kind of recordTypes) list.append(element('li', kind));
    show(element('h3', '将清理以下四类记录', 'star-cleanup-subtitle'), list, note(), actions('继续清理', continueCleanup));
  }, { signal });
  return () => {
    if (area.hidden) return false;
    if (!trigger.disabled) close();
    return true;
  };
}
