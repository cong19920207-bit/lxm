import { button, element } from './view.js';
import { heading, quotedWish, wishDate, wishIcon, writingPaper } from './wish-paper.js';

const categories = ['事业', '财富', '感情', '旅行', '成长', '生活', '其他'];

export function actionButton(label, action, secondary = false) {
  return button(label, action, secondary ? 'wish-button wish-button-secondary' : 'wish-button');
}

function labelFor(label, control, id) {
  const title = element('label', label, 'wish-field-label');
  control.id = id;
  title.htmlFor = id;
  return title;
}

function controlWithIcon(control, icon) {
  const box = element('div', null, 'wish-control');
  box.append(control, wishIcon(icon, 'wish-control-icon'));
  return box;
}

function submitButton(label) {
  const submit = element('button', label, 'wish-button');
  submit.type = 'submit';
  return submit;
}

export function wishForm({ wish, action, today, cancel, save, notify }) {
  const reflection = action === 'realize' || action === 'reflect';
  const form = element('form', null, reflection ? 'wish-form wish-reflection' : 'wish-form wish-edit');
  form.noValidate = true;
  const text = element('textarea');
  text.value = (reflection ? wish.reflection : wish?.body) || '';
  text.placeholder = reflection ? '写下此刻的感想…' : '写下一个小小的心愿…';
  const originalText = text.value;
  const originalCategory = wish?.category || '';
  const originalDate = wish?.expected_date || '';
  const category = element('select');
  const expected = element('input');
  const actions = element('div', null, 'wish-actions');
  if (reflection) {
    form.append(heading('我的心愿簿', action === 'reflect' ? '编辑实现感想' : '这条心愿实现了'), quotedWish(wish),
      labelFor('实现感想（可选）', text, 'wish-reflection'), writingPaper(text, true));
    actions.append(submitButton('确认保存'), actionButton('取消', cancel, true));
  } else {
    form.append(heading(wish ? '修改这条心愿' : '给未来的自己', wish ? '编辑心愿' : '投递一个新心愿'),
      labelFor('心愿内容', text, 'wish-body'), writingPaper(text, false));
    text.required = true;
    category.append(new Option('不分类', ''));
    for (const item of categories) category.append(new Option(item, item));
    category.value = originalCategory;
    expected.type = 'date';
    expected.value = originalDate;
    const dateField = controlWithIcon(expected, 'calendar');
    const shownDate = element('span', null, 'wish-date-display');
    shownDate.setAttribute('aria-hidden', 'true');
    dateField.append(shownDate);
    const syncDate = () => {
      expected.min = originalDate && expected.value === originalDate && originalDate < today ? originalDate : today;
      shownDate.textContent = expected.value ? wishDate(expected.value, true) : '选择日期';
    };
    expected.addEventListener('input', syncDate);
    expected.addEventListener('change', syncDate);
    syncDate();
    form.append(labelFor('分类（可选）', category, 'wish-category'), controlWithIcon(category, 'dropdown'),
      labelFor('期望日期（可选）', expected, 'wish-date'), dateField);
    actions.append(submitButton(wish ? '保存修改' : '确认投递'));
  }
  form.append(actions);
  const requestId = crypto.randomUUID();
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (form.inert) return;
    const value = text.value.trim();
    if (!reflection && !value) {
      notify('请填写心愿内容');
      text.focus();
      return;
    }
    if (Array.from(value).length > 200) {
      notify('文字不能超过 200 字');
      text.focus();
      return;
    }
    if (!reflection && expected.value && expected.value !== originalDate && expected.value < today) {
      notify('请选择今天或之后的期望日期');
      expected.focus();
      return;
    }
    const fields = reflection ? { action, confirmed: true, reflection: value || null } : {
      ...(wish ? { action: 'edit' } : {}), body: value,
      category: category.value || null, expected_date: expected.value || null
    };
    form.inert = true;
    try { await save(fields, requestId); } finally { form.inert = false; }
  });
  return {
    form, dirty: () => text.value !== originalText ||
      (!reflection && (category.value !== originalCategory || expected.value !== originalDate))
  };
}

export function confirmationCopy(wish, action) {
  const realized = wish?.status === 'realized';
  switch (action) {
    case 'discard-new':
      return ['放弃未保存的修改？', '本次填写的心愿内容还没有保存。', '放弃修改'];
    case 'discard-edit':
      return ['放弃未保存的修改？', '本次对这条心愿的编辑还没有保存。', '放弃修改'];
    case 'discard-reflection':
      return ['放弃未保存的修改？', '本次填写的实现感想还没有保存。', '放弃修改'];
    case 'archive':
      return ['归档这条心愿？', realized ? '归档会保留这条心愿的实现状态和感想。' : '归档后，可在「已归档」列表找到这条心愿。', '归档心愿'];
    case 'restore':
      return ['恢复这条心愿？', realized ? '这条心愿会回到「已实现」，并保留原来的感想。' : '恢复后，这条心愿会回到归档前的状态。', '恢复心愿'];
    case 'undo':
      return ['撤销实现？', '撤销后，这次实现日期和感想将被清除。', '撤销实现'];
    case 'delete':
      return [wish.archived ? '删除归档的心愿？' : '删除这条心愿？',
        wish.archived ? '这条归档心愿删除后无法恢复。' : '删除后，这条心愿和相关感想将无法恢复。', '确认删除'];
  }
}

export function wishConfirmation({ root, copy, danger, accept, busy, stay, closed }) {
  const [title, description, label] = copy;
  const dialog = element('dialog', null, 'wish-sheet');
  dialog.setAttribute('aria-labelledby', 'wish-confirm-title');
  dialog.setAttribute('aria-describedby', 'wish-confirm-description');
  const name = element('h3', title);
  name.id = 'wish-confirm-title';
  name.tabIndex = -1;
  const body = element('p', description);
  body.id = 'wish-confirm-description';
  const error = element('p', null, 'wish-sheet-error');
  error.setAttribute('role', 'alert');
  let settled = false;
  const keepEditing = () => {
    if (settled) return;
    settled = true;
    stay?.();
  };
  const close = () => { if (dialog.open) dialog.close(); };
  const cancel = () => {
    if (busy()) return;
    close();
    keepEditing();
  };
  const confirm = actionButton(label, () => { settled = true; return accept(); });
  if (danger) confirm.classList.add('wish-button-danger');
  const actions = element('div', null, 'wish-actions');
  actions.append(confirm, actionButton('取消', cancel, true));
  dialog.append(wishIcon(danger ? 'trash' : 'note', 'wish-sheet-icon'), name, body, error, actions);
  const resize = () => dialog.style.setProperty('--wish-dialog-width', root.getBoundingClientRect().width + 'px');
  resize();
  const observer = new ResizeObserver(resize);
  observer.observe(root);
  dialog.addEventListener('cancel', event => { event.preventDefault(); cancel(); });
  dialog.addEventListener('click', event => {
    if (event.target !== dialog) return;
    const rect = dialog.getBoundingClientRect();
    if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) cancel();
  });
  let disposed = false;
  const dispose = () => {
    if (disposed) return;
    disposed = true;
    observer.disconnect();
    close();
    dialog.remove();
    closed();
    keepEditing();
  };
  dialog.addEventListener('close', dispose, { once: true });
  root.append(dialog);
  dialog.showModal();
  name.focus({ preventScroll: true });
  return { dispose, report: message => { error.textContent = message; } };
}
