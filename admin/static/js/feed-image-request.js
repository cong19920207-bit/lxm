function mountImageRequestDebug({write, dirty, config}) {
  const post = imageById('debug-post'), source = imageById('debug-source'), historyList = imageById('debug-history');
  const context = imageById('debug-context'), result = imageById('debug-result');
  if (write) imageById('debug-controls').append(imageById('request-debug-writer').content.cloneNode(true));
  const template = imageById('debug-template'), previewButton = imageById('debug-preview'), note = imageById('debug-status');
  const panel = imageById('debug-preview-panel'), prompt = imageById('debug-prompt'), submit = imageById('debug-run');
  const recover = imageById('debug-recover');
  const params = new URLSearchParams(location.search);
  const returnPost = params.get('return_post') || params.get('post'), returnBatch = params.get('return_batch') || params.get('batch');
  let selected = null, preview = null, displayed = null;
  let selectionSeq = 0, previewSeq = 0, resultSeq = 0, poll;
  const submitting = new Set();
  post.value = params.get('post') || '';

  function remember(debugId) {
    const url = new URL(location.href);
    if (params.get('from') === 'record') {
      if (returnPost) url.searchParams.set('return_post', returnPost);
      if (returnBatch) url.searchParams.set('return_batch', returnBatch);
    }
    for (const [key, value] of [['post', post.value.trim()], ['batch', source.value], ['debug', debugId]]) {
      if (value) url.searchParams.set(key, value);
      else url.searchParams.delete(key);
    }
    history.replaceState(null, '', url);
  }

  function refreshButtons() {
    if (!write) return;
    const key = selected && imageActionKey('debug', selected.post_id, selected.id);
    const pending = key && sessionStorage.getItem(key);
    const busy = submitting.has(key);
    recover.hidden = !pending || busy;
    previewButton.disabled = !selected || busy || !!pending || !config() || (template.value === 'draft' && !config().has_draft);
    submit.disabled = !preview || !prompt.value.trim() || busy || !!pending;
  }

  function clearPreview(message = '') {
    previewSeq++;
    preview = null;
    if (!write) return;
    panel.hidden = true;
    prompt.value = '';
    imageById('debug-payload').textContent = '';
    note.textContent = message;
    refreshButtons();
  }

  function syncTemplate() {
    if (!write) return;
    template.options[1].disabled = !config()?.has_draft;
    if (template.selectedOptions[0]?.disabled) template.value = 'active';
    clearPreview();
  }

  function clearResult() {
    clearTimeout(poll);
    resultSeq++;
    displayed = null;
    result.replaceChildren();
  }

  async function readResult(id) {
    clearTimeout(poll);
    const seq = ++resultSeq;
    if (!id) { clearResult(); return; }
    if (displayed?.id !== id) {
      displayed = null;
      result.textContent = '正在读取调试记录…';
    }
    const response = await adminRequest('GET', imageTraceURL(post.value.trim(), id), null, false, imageOpts);
    if (seq !== resultSeq) return;
    const doc = response?.data, record = doc?.record;
    if (response?.code !== 0 || record?.kind !== 'image_debug' || record.id !== id) {
      result.textContent = response?.code === 0 ? '所选记录不是生图调试批次' : lfErrorText(response);
      return;
    }
    displayed = record;
    const href = imageURL('feed-posts.html', {post: doc.post_id, batch: record.source_batch_id});
    result.innerHTML = recordImageDebug(doc) + '<a href="' + imageEscape(href) + '">查看来源正式批次</a>';
    if (!record.closed_at && record.status === 'running') poll = setTimeout(() => readResult(id), 1800);
  }
  result.onclick = e => {
    const button = e.target.closest('[data-copy]');
    if (button && displayed?.request) copyImageRequest(button, displayed.request);
  };

  function resetSelection() {
    selectionSeq++;
    selected = null;
    source.replaceChildren();
    historyList.replaceChildren();
    context.textContent = '';
    clearResult();
    clearPreview();
  }

  async function readContext(batch, debugId) {
    resetSelection();
    const seq = selectionSeq, pid = post.value.trim();
    if (!/^[1-9]\d*$/.test(pid)) { context.textContent = '请输入有效的帖子 ID'; return; }
    context.textContent = '正在读取正式批次…';
    const response = await adminRequest('GET', imageTraceURL(pid, batch), null, false, imageOpts);
    if (seq !== selectionSeq) return;
    if (response?.code !== 0) { context.textContent = lfErrorText(response); return; }
    const doc = response.data, rec = doc.record;
    if (rec?.kind === 'formal' && String(doc.post_id) === pid && (!batch || rec.id === batch)) selected = rec;
    source.innerHTML = imageOptions([['', '选择正式批次'], ...doc.formal.map(id => [id, id])], selected?.id);
    const debugIds = doc.image_debugs || [];
    historyList.innerHTML = imageOptions([['', debugIds.length ? '选择调试记录' : '暂无调试记录'], ...debugIds.map(id => [id, id])], debugId);
    context.textContent = selected ? '正式批次 · ' + imageLabel(selected.branch) + ' · 目标 ' +
      (selected.inputs.target ?? '未记录') + ' 张' : '需要选择有画面提炼结果的正式批次';
    refreshButtons();
    remember(historyList.value);
    if (historyList.value) await readResult(historyList.value);
  }

  post.oninput = resetSelection;
  post.onchange = () => readContext();
  source.onchange = () => readContext(source.value);
  historyList.onchange = () => {
    clearPreview();
    remember(historyList.value);
    readResult(historyList.value);
  };
  imageById('debug-refresh').onclick = () => readContext(source.value, historyList.value);

  async function showPreview() {
    if (!selected || previewButton.disabled) return;
    if (dirty.size && template.value === 'draft') { clearPreview('请先保存模板草稿，再预览。'); return; }
    clearPreview('正在生成请求预览…');
    const seq = previewSeq, rec = selected;
    previewButton.disabled = true;
    const res = await adminRequest('POST', '/api/admin/feed/posts/' + rec.post_id + '/image-request/preview',
      {source_batch_id: rec.id, template_source: template.value}, false, imageOpts);
    if (seq !== previewSeq) return;
    const data = res?.data;
    const finalPrompt = data?.payload?.parameters?.prompt;
    if (res?.code !== 0 || typeof finalPrompt !== 'string' || !finalPrompt.trim() || !data.request_hash) {
      clearPreview(res?.code === 0 ? '预览缺少完整请求或最终提示词' : lfErrorText(res));
      return;
    }
    preview = data;
    prompt.value = finalPrompt;
    imageById('debug-payload').textContent = imageJson(data.payload);
    panel.hidden = false;
    note.textContent = '已预览' + (data.template_source === 'draft' ? '草稿' : '生效') + '版本 ' +
      (data.template_version ?? '默认') + '。执行调试将实际调用生图供应商。';
    refreshButtons();
  }

  async function run(reconcile) {
    if (!selected || (!reconcile && (!preview || submit.disabled))) return;
    const rec = selected, key = imageActionKey('debug', rec.post_id, rec.id), seq = selectionSeq;
    const previousHistory = historyList.value;
    if (submitting.has(key) || (reconcile && !sessionStorage.getItem(key))) return;
    let body;
    if (!reconcile) {
      const original = preview.payload.parameters.prompt;
      body = {source_batch_id: rec.id, template_source: preview.template_source, expected_prompt: original,
        expected_request_hash: preview.request_hash};
      if (prompt.value !== original) body.prompt = prompt.value;
    }
    submitting.add(key);
    clearPreview('正在提交调试请求…');
    try {
      const response = await submitSavedImageAction(key, '/api/admin/feed/posts/' + rec.post_id + '/image-request/debug', body);
      if (selectionSeq !== seq) return;
      if (response?.code !== 0 || !response.data?.id) {
        note.textContent = sessionStorage.getItem(key) ? '受理结果待核实，可用原请求号核实上次调试。' : lfErrorText(response);
        return;
      }
      const id = response.data.id;
      if (!Array.from(historyList.options).some(o => o.value === id)) historyList.add(new Option(id, id), 1);
      note.textContent = '调试已受理，结果保存在本帖调试历史。';
      if (historyList.value !== previousHistory) return;
      historyList.value = id;
      remember(id);
      await readResult(id);
    } finally {
      submitting.delete(key);
      refreshButtons();
    }
  }

  if (write) {
    const fields = imageById('config-fields');
    fields.addEventListener('config-loaded', syncTemplate);
    fields.addEventListener('config-changing', () => clearPreview());
    fields.addEventListener('input', () => { if (template.value === 'draft') clearPreview('请先保存修改后的模板草稿。'); });
    template.onchange = () => clearPreview();
    previewButton.onclick = showPreview;
    prompt.oninput = () => {
      if (!preview) return;
      const payload = {...preview.payload, parameters: {...preview.payload.parameters, prompt: prompt.value}};
      imageById('debug-payload').textContent = imageJson(payload);
      refreshButtons();
    };
    submit.onclick = () => run(false);
    recover.onclick = () => run(true);
    syncTemplate();
  }
  readContext(params.get('batch'), params.get('debug'));
  adminRequest('GET', '/api/admin/feed/posts?size=100', null, false, imageOpts).then(response => {
    if (response?.code !== 0) return;
    const candidates = imageById('debug-candidates');
    for (const row of response.data.list) candidates.append(new Option(String(row.content_text || '').slice(0, 45), row.id));
  });
}
