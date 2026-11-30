import { button, element } from './view.js';
import { pagination } from './public.js';
import { folio, heading, wishBook, wishDate, wishIcon, wishStates } from './wish-paper.js';
import { actionButton, confirmationCopy, wishConfirmation, wishForm } from './wish-forms.js';

export async function wishes(v) {
  const host = element('section', null, 'wish-view');
  const notice = element('p', null, 'wish-notice');
  notice.setAttribute('role', 'status');
  v.main.append(host, notice);
  let filter = Object.hasOwn(wishStates, v.params.get('filter')) ? v.params.get('filter') : 'all';
  let page = Math.max(1, parseInt(v.params.get('page'), 10) || 1);
  let loading = 0, writing = false, sheet = null, posted = null;
  const listRoute = () => v.go('wishes', { filter, page });
  const home = () => v.go('home');
  const history = () => v.go('history', { sign: v.scope.default_sign });
  const header = (title, back, options = {}) => {
    v.title.textContent = title;
    v.header({ title, subtitle: '每日星语 · 我的心愿', back, action: history, actionLabel: '历史', actionIcon: 'history', ...options });
  };
  function notify(message = '') {
    notice.textContent = message;
  }
  function reset() {
    sheet?.dispose();
    v.dirty = null;
    v.confirmLeave = null;
    notify();
    if (host.querySelector('.wish-form, .wish-detail') && document.scrollingElement) document.scrollingElement.scrollTop = 0;
    host.replaceChildren();
  }
  function confirm(wish, action, accept, stay) {
    if (sheet || writing) { stay?.(); return; }
    sheet = wishConfirmation({
      root: v.root, copy: confirmationCopy(wish, action), danger: action === 'delete' || action === 'undo',
      accept, stay, busy: () => writing, closed: () => { sheet = null; }
    });
    return sheet.dispose;
  }
  v.signal.addEventListener('abort', () => sheet?.dispose(), { once: true });
  header(v.view === 'wish' ? '心愿详情' : '心愿簿', v.view === 'wish' ? listRoute : home, {
    backLabel: v.view === 'wish' ? '返回心愿列表' : '返回星语首页'
  });
  if (!v.owner) {
    const gate = element('div', null, 'wish-page wish-guest');
    gate.append(heading('我的心愿', '心愿簿'), actionButton('登录查看我的心愿', () => v.protect('wishes')));
    host.append(gate);
    return;
  }

  async function load() {
    const id = ++loading;
    reset();
    const pending = element('p', v.view === 'wish' ? '正在读取心愿…' : '正在读取心愿簿…', 'wish-loading');
    pending.setAttribute('role', 'status');
    host.append(pending);
    try {
      if (v.view === 'wish') {
        const wish = await v.private('me/wishes/' + Number(v.params.get('id')));
        if (v.current() && loading === id) showDetail(wish);
        return;
      }
      const data = await v.private('me/wishes?' + new URLSearchParams({ scope: filter, page, page_size: 10 }));
      if (!v.current() || loading !== id) return;
      if (!data.list.length && page > 1) {
        v.go('wishes', { filter, page: Math.max(1, Math.ceil(data.total / 10)) });
        return;
      }
      header('心愿簿', home, { backLabel: '返回星语首页' });
      v.observe(host,'wishes',false);
      host.replaceChildren(wishBook({
        data, filter, enabled: v.scope.wish, posted,
        onFilter: key => v.go('wishes', { filter: key, page: 1 }),
        onOpen: wish => v.go('wish', { id: wish.id, filter, page }),
        onCompose: () => edit(null, 'create'),
        pages: pagination(page, data.total, 10, next => v.go('wishes', { filter, page: next }))
      }));
    } catch (error) {
      if (!v.current() || loading !== id) return;
      const pane = element('div', null, 'wish-page wish-error');
      host.replaceChildren(pane);
      v.error(pane, error, load);
    }
  }

  function showDetail(wish) {
    reset();
    header('心愿详情', listRoute, { backLabel: '返回心愿列表' });
    const realized = wish.status === 'realized';
    const title = realized ? '实现的心愿' : wish.archived ? '归档的心愿' : '期待中的心愿';
    const detail = element('div', null, 'wish-page wish-detail');
    v.observe(detail,'wish',false);
    detail.append(heading('我的心愿簿', title), folio(wish));
    if (realized) {
      const reflection = element('div', null, 'wish-reflection-note');
      const label = element('h3', '实现感想');
      label.prepend(wishIcon('feather'));
      reflection.append(label, element('p', wish.reflection || '未填写感想'));
      if (wish.realized_at) reflection.append(element('p', '实现日期  ·  ' + wishDate(wish.realized_at, true), 'wish-realized-date'));
      detail.append(reflection);
    }
    const actions = element('div', null, 'wish-actions');
    const requestAction = action => {
      const requestId = crypto.randomUUID();
      confirm(wish, action, () => write(wish, { action, confirmed: true }, requestId));
    };
    if (!v.scope.wish) {
      detail.classList.add('wish-detail-paused');
      detail.append(element('p', '心愿簿已暂停新增和编辑。', 'wish-detail-note'));
      actions.append(actionButton('删除心愿', () => requestAction('delete'), true));
    } else if (wish.archived) {
      detail.classList.add('wish-detail-archived');
      if (!realized) detail.append(element('p', '恢复后会回到原来的心愿状态。', 'wish-detail-note'));
      actions.append(actionButton('恢复心愿', () => requestAction('restore')),
        actionButton('删除心愿', () => requestAction('delete'), true));
    } else {
      if (realized) {
        detail.classList.add('wish-detail-realized');
        actions.append(actionButton('编辑感想', () => edit(wish, 'reflect')),
          actionButton('撤销实现', () => requestAction('undo'), true));
      } else {
        actions.append(actionButton('标记实现', () => edit(wish, 'realize')),
          actionButton('编辑心愿', () => edit(wish, 'edit'), true));
      }
      const links = element('div', null, 'wish-management');
      for (const [text, action] of [['归档', 'archive'], ['删除心愿', 'delete']]) {
        const link = button(text, () => requestAction(action));
        link.append(wishIcon('action-arrow'));
        links.append(link);
      }
      actions.append(links);
    }
    detail.append(actions);
    host.append(detail);
  }

  function edit(wish, action) {
    if (!v.scope.wish || writing) return;
    reset();
    if (!wish) posted = null;
    const exit = () => wish ? showDetail(wish) : load();
    const discardAction = action === 'create' ? 'discard-new' : action === 'edit' ? 'discard-edit' : 'discard-reflection';
    function leave(next = exit, stay) {
      if (writing) { stay?.(); return; }
      if (!v.dirty?.()) { next(); return; }
      return confirm(wish, discardAction, () => {
        v.dirty = null;
        v.confirmLeave = null;
        sheet?.dispose();
        next();
      }, stay);
    }
    const titles = { create: '新心愿', edit: '编辑心愿', realize: '标记实现', reflect: '编辑感想' };
    header(titles[action], () => leave(), {
      backLabel: wish ? '返回心愿详情' : '返回心愿列表', action: () => leave(), actionLabel: '关闭', actionIcon: 'close'
    });
    const { form, dirty } = wishForm({ wish, action, today: v.scope.date, cancel: () => leave(), notify,
      save: (fields, requestId) => write(wish, fields, requestId) });
    v.dirty = dirty;
    v.confirmLeave = leave;
    host.append(form);
  }

  // A new wish belongs on the first page of the active collection. Consume the
  // old filters through the shell router so its native history entry stays in sync.
  function returnToCollection() {
    if (filter === 'all' && page === 1) return;
    filter = 'all';
    page = 1;
    const router = window.AppShell?.router;
    if (router) {
      router.consumeParam('filter');
      router.consumeParam('page');
    } else {
      const url = new URL(window.location.href);
      url.searchParams.delete('filter');
      url.searchParams.delete('page');
      window.history.replaceState(window.history.state, '', url);
    }
  }

  async function write(wish, fields, requestId) {
    if (writing || !v.current() || (!v.scope.wish && fields.action !== 'delete')) return;
    writing = true;
    notify();
    sheet?.report('');
    try {
      const result = await v.private('me/wishes' + (wish ? '/' + wish.id : ''), {
        method: 'POST', body: { ...v.owner, request_id: requestId, ...(wish ? { version: wish.version } : {}), ...fields }
      });
      if (!v.current()) return;
      v.dirty = null;
      v.confirmLeave = null;
      sheet?.dispose();
      if (!wish) {
        posted = { blessing: result.blessing };
        returnToCollection();
        await load();
      } else if (fields.action === 'delete') {
        listRoute();
      } else if (result.wish) {
        if (['archive', 'restore', 'realize', 'undo'].includes(fields.action)) {
          filter = result.wish.archived ? 'archived' : result.wish.status;
          page = 1;
        }
        showDetail(result.wish);
      } else {
        await load();
      }
    } catch (error) {
      if (!v.current() || error.name === 'AbortError') return;
      if (error.code === 10901) {
        await load();
        if (v.current()) notify('心愿已更新，请核对最新状态后重新操作。');
      } else {
        const message = error.message || '保存失败，可以重试';
        if (sheet) sheet.report(message);
        else notify(message);
      }
    } finally {
      writing = false;
    }
  }
  await load();
}
