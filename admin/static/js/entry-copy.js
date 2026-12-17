const byId = id => document.getElementById(id);
const api = '/api/admin/entry-copy/groups';
const fields = {first_text: 8, second_text: 10};
const editor = byId('editor');
const canWrite = () => ['super_admin', 'ops_admin'].includes(getAdminRole());
let page = 1, revision = 0, current, saving = false;
let deleted = false, mutating = false;
const removal = byId('removal');

function feedback(text, error = false) {
  byId('feedback').textContent = text;
  byId('feedback').classList.toggle('error', error);
}

function operation(label, run) {
  const button = document.createElement('button');
  button.className = 'btn btn-link';
  button.dataset.writeAction = '';
  button.textContent = label;
  button.onclick = () => { if (canWrite() && !mutating) run(); };
  return button;
}

function rowFor(group) {
  const row = document.createElement('tr');
  const code = document.createElement('code');
  code.textContent = group.id;
  row.insertCell().append(code);
  row.insertCell().textContent = group.first_text;
  row.insertCell().textContent = group.second_text;
  const status = document.createElement('span');
  status.className = group.enabled ? 'tag tag-success' : 'tag tag-default';
  status.textContent = group.deleted ? '已删除' : group.enabled ? '启用' : '停用';
  row.insertCell().append(status);
  if (canWrite()) {
    const actions = row.insertCell();
    if (group.deleted) {
      actions.append(operation('恢复', () => change(group, 'restore')));
    } else {
      const remove = operation('删除', () => confirmRemoval(group));
      remove.classList.add('remove');
      actions.append(operation('编辑', () => openEditor(group)),
        operation(group.enabled ? '停用' : '启用', () => change(group, group.enabled ? 'disable' : 'enable')),
        remove);
    }
  }
  return row;
}

function confirmRemoval(group) {
  byId('remove-id').textContent = 'ID  ' + group.id;
  byId('remove-first').textContent = group.first_text;
  byId('remove-second').textContent = group.second_text;
  byId('remove-error').textContent = '';
  byId('remove').onclick = () => change(group, 'delete');
  removal.showModal();
}

async function change(group, action) {
  if (!canWrite() || mutating) return;
  mutating = true;
  const messages = {enable:'已启用', disable:'已停用', delete:'已移至「已删除」', restore:'已恢复，当前为停用'};
  const body = action === 'delete' ? {first_text: group.first_text, second_text: group.second_text} : null;
  const library = document.querySelector('.copy-library');
  library.inert = true;
  byId('remove').disabled = byId('keep').disabled = true;
  const result = await adminRequest('POST', api + '/' + group.id + '/' + action, body, false,
                                    {silentErrorToast:true, timeoutMs:15000});
  library.inert = false;
  byId('remove').disabled = byId('keep').disabled = mutating = false;
  if (result?.code !== 0) {
    const message = result?.message || '操作失败，请刷新核对文案组状态。';
    if (removal.open) byId('remove-error').textContent = message;
    else feedback(message, true);
    return;
  }
  removal.close();
  if (action === 'restore') deleted = false;
  await load(action === 'restore' ? 1 : page, messages[action]);
}

async function load(target = 1, message = '') {
  const request = ++revision;
  byId('normal').setAttribute('aria-pressed', String(!deleted));
  byId('deleted').setAttribute('aria-pressed', String(deleted));
  byId('add').hidden = deleted || !canWrite();
  byId('groups').replaceChildren();
  byId('back').disabled = byId('forward').disabled = byId('empty').hidden = true;
  byId('total').textContent = byId('page-number').textContent = '';
  feedback('正在读取…');
  const result = await adminRequest('GET', api + '?page=' + target + '&deleted=' + deleted);
  if (request !== revision) return;
  if (result?.code !== 0) return feedback(message + ' 列表读取失败，请刷新。', true);
  const {list, total, page_size} = result.data;
  if (target > 1 && !list.length) return load(Math.max(1, Math.ceil(total / page_size)), message);
  page = target;
  byId('groups').replaceChildren(...list.map(rowFor));
  byId('total').textContent = '共 ' + total + ' 组';
  byId('empty').hidden = total !== 0;
  byId('page-number').textContent = '第 ' + page + ' 页';
  byId('back').disabled = page <= 1;
  byId('forward').disabled = page * page_size >= total;
  feedback(message || (canWrite() ? '' : '只读模式'));
}

function openEditor(group) {
  if (!canWrite() || saving) return;
  current = group;
  byId('editor-title').textContent = group ? '编辑文案组' : '新增文案组';
  byId('editor-hint').textContent = group ? 'ID  ' + group.id : '保存后默认为停用，可在列表中手动启用。';
  byId('save-error').textContent = '';
  for (const key in fields) byId(key).value = group?.[key] ?? '';
  validate(false);
  editor.showModal();
  byId('first_text').focus();
}

function validate(showErrors = true) {
  let valid = true;
  for (const [key, max] of Object.entries(fields)) {
    const input = byId(key);
    const length = Array.from(input.value).length;
    const error = !input.value.trim() ? '请输入文案，不能只填空格' : length > max ? '最多 ' + max + ' 个字符，含标点' : '';
    byId(key + '-count').textContent = length + ' / ' + max;
    byId(key + '-error').textContent = showErrors ? error : '';
    input.setAttribute('aria-invalid', String(showErrors && !!error));
    if (error) valid = false;
  }
  byId('save').disabled = saving || !valid;
  byId('preview').disabled = saving || !valid;
  return valid;
}

// A shadow tree keeps the loading artwork, IDs and typography out of the admin shell.
const preview = byId('preview-dialog');
const stage = byId('preview-stage').attachShadow({mode: 'open'});
let previewRun;

function endPreview() {
  previewRun?.performance?.stop();
  previewRun = null;
  stage.replaceChildren();
}

async function playPreview() {
  if (!canWrite() || saving || !validate() || preview.open) return;
  const pair = {first_text: byId('first_text').value, second_text: byId('second_text').value};
  const run = previewRun = {};
  const status = byId('preview-status');
  status.textContent = '正在准备预览…';
  preview.showModal();
  try {
    const styles = ['entry-loading', 'entry-performance'].map(name => new Promise((resolve, reject) => {
      const link = document.createElement('link');
      link.rel = 'stylesheet';
      link.href = '/static/css/' + name + '.css';
      link.onload = resolve;
      link.onerror = reject;
      stage.append(link);
    }));
    const [{EntryPerformance}, {loadingFor, populateLoadingParticles}] = await Promise.all([
      import('/static/js/app/entry-performance.js'), import('/static/js/app/entry-loading.js'), ...styles
    ]);
    if (previewRun !== run) return;
    const artwork = document.createElement('div');
    const period = HomeDaylight.current();
    artwork.innerHTML = loadingFor(period);
    populateLoadingParticles(artwork, window.matchMedia('(prefers-reduced-motion: reduce)').matches);
    artwork.querySelector('.home-loading-footer').remove();
    artwork.querySelector('.home-loading-screen').style.position = 'absolute';
    stage.append(artwork);
    const performance = run.performance = new EntryPerformance(document, period);
    const [ready] = await Promise.all([performance.ready, ...Array.from(artwork.querySelectorAll('img'), img => img.decode())]);
    if (previewRun !== run) return;
    status.textContent = '';
    status.style.zIndex = '10000';
    if (!ready || !performance.play(artwork, pair, reason => {
      if (reason === 'complete') status.textContent = '预览结束';
      else if (reason === 'unavailable') status.textContent = '素材加载失败，请关闭后重试';
    })) throw Error('preview unavailable');
  } catch {
    if (previewRun !== run) return;
    endPreview();
    status.textContent = '素材加载失败，请关闭后重试';
  }
}

async function save(event) {
  event.preventDefault();
  if (saving || !canWrite() || !validate()) return;
  const pair = {first_text: byId('first_text').value, second_text: byId('second_text').value};
  saving = true;
  for (const el of byId('pair').querySelectorAll('input,button')) el.disabled = true;
  byId('save-error').textContent = '';
  const result = await adminRequest(current ? 'PUT' : 'POST', current ? api + '/' + current.id : api,
                                    pair, false, {silentErrorToast: true, timeoutMs: 15000});
  saving = false;
  for (const el of byId('pair').querySelectorAll('input,button')) el.disabled = false;
  if (result?.code !== 0) {
    byId('save-error').textContent = result?.message || '保存失败，已保留输入。请核对连接和原组状态。';
    return;
  }
  editor.close();
  await load(current ? page : 1, current ? '文案组已保存' : '已新增文案组，当前为停用');
}

if (checkAdminLogin()) {
  byId('sidebar-mount').innerHTML = renderSidebar('entry-copy');
  byId('header-mount').innerHTML = renderHeader('入场动画文案配置', 'page-title');
  restoreSidebarScroll();
  byId('actions').hidden = byId('add').hidden = !canWrite();
  byId('add').onclick = () => openEditor(null);
  byId('keep').onclick = () => removal.close();
  removal.oncancel = event => { if (mutating) event.preventDefault(); };
  byId('normal').onclick = () => { deleted = false; load(); };
  byId('deleted').onclick = () => { deleted = true; load(); };
  byId('cancel').onclick = () => editor.close();
  byId('preview').onclick = playPreview;
  byId('close-preview').onclick = () => preview.close();
  preview.onclose = endPreview;
  editor.oncancel = event => { if (saving) event.preventDefault(); };
  byId('pair').oninput = () => { byId('save-error').textContent = ''; validate(); };
  byId('pair').onsubmit = save;
  byId('back').onclick = () => load(page - 1);
  byId('forward').onclick = () => load(page + 1);
  byId('refresh').onclick = () => load(page);
  applyObserverReadOnly(document);
  document.querySelector('main').hidden = false;
  load();
}
