/* 朋友圈内容页：从当前正式摘要进入已保存的配图记录。 */
let imageRecordRequest = 0;
let imageRecordOpener = null;
let imageRecordRefreshTimer;
const pendingImageRetries = new Map();
const imageStageNames = {route: '分类路由', extract: '画面提炼', image: '生图'};

function imageResultLabel(s) {
  if (!s?.batch_id) return imageLabel(s?.reason);
  if (s.outcome) return imageLabel(s.outcome);
  const stage = (s.current_stage || '').replace(/_save$/, '');
  const name = imageStageNames[stage];
  if (s.status === 'save_failed') return (name || '') + '保存失败';
  if (s.status === 'config_missing') return (name || '') + '缺少配置';
  if (stage === 'awaiting_provider') return '等待供应商接入';
  if (name) return (s.stages?.[stage] === 'pending' ? '等待' + name : name + '中');
  return imageLabel(s.status);
}

function imageRecordCell(s, pid) {
  const key = s?.outcome || s?.reason || s?.status;
  const shortReasons = {unknown: '无历史记录', video: '视频帖', uploaded_media: '已上传媒体',
    provider_unconfirmed: '到期未确认'};
  const label = shortReasons[key] || imageResultLabel(s);
  const tones = {complete: 'good', partial: 'warn', provider_unconfirmed: 'warn', config_missing: 'warn', source_changed: 'warn',
    route_failed: 'bad', extract_failed: 'bad', images_failed: 'bad', save_failed: 'bad'};
  const tone = tones[key] || (s?.batch_id ? 'active' : 'quiet');
  const counts = s?.batch_id && s.target != null && s.successful != null ? s.successful + '/' + s.target + ' 张' : '';
  const entries = {scheduled: '自动任务', admin_text: '后台文字', admin_ai: '后台 AI'};
  const branch = s?.branch ? imageLabel(s.branch).replace(/提炼$/, '') : (s?.batch_id ? '分支待确定' : '');
  const source = [entries[s?.entry] || s?.entry, branch].filter(Boolean).join(' · ');
  const hint = '查看配图记录\n' + imageSummary(s);
  return '<button type="button" class="image-record-link" onclick="openImageRecord(' + Number(pid) +
    ')" aria-label="' + imageEscape('查看配图记录，帖子 #' + pid + '，' + label + (counts ? '，已存 ' + counts : '')) +
    '" title="' + imageEscape(hint) + '"><span class="image-cell-line"><span class="image-cell-result" data-tone="' +
    tone + '">' + imageEscape(label) + '</span>' +
    (counts ? '<span class="image-cell-count">已存 ' + imageEscape(counts) + '</span>' : '') + '</span>' +
    (source ? '<span class="image-cell-source">' + imageEscape(source) + '</span>' : '') + '</button>';
}

function recordFields(rows) {
  return '<dl class="record-fields">' + rows.map(([name, value]) =>
    '<div><dt>' + imageEscape(name) + '</dt><dd>' + imageEscape(value ?? '未记录') + '</dd></div>'
  ).join('') + '</dl>';
}

function recordSection(title, html) {
  return '<section class="record-section"><h4>' + imageEscape(title) + '</h4>' + html + '</section>';
}

function recordDetails(title, html) {
  return '<details><summary>' + imageEscape(title) + '</summary>' + html + '</details>';
}

function recordText(value) {
  return '<p class="record-text">' + imageEscape(value ?? '未记录') + '</p>';
}

function recordMetrics(s) {
  return '<dl class="record-metrics">' + [['目标张数', s.target], ['实际返回', s.returned], ['已转存', s.successful]]
    .map(([label, value]) => '<div><dt>' + label + '</dt><dd>' + imageEscape(value ?? '未记录') + '</dd></div>').join('') + '</dl>';
}

function recordInputs(d, inputs) {
  const original = recordSection('当时最终正文', recordText(inputs.text));
  const comparison = d.text_changed ? '<div class="comparison">' + original +
    recordSection('当前正文（已修改）', recordText(d.current_text)) + '</div>' : original;
  return comparison + (inputs.description != null ? recordDetails('原创作描述', recordText(inputs.description)) : '') +
    recordDetails('当时场景、权重及人工设置', imagePre(inputs));
}

function recordTrialLinks(d) {
  const s = d.current, rec = d.record;
  if (!['super_admin', 'ai_trainer'].includes(getAdminRole()) || rec?.inputs?.image_run === 'retry' ||
      !(d.formal.length || d.origin || s.legacy_source === 'legacy_ai') ||
      ['uploaded_media', 'video'].includes(s.reason)) return '';
  const sourceId = rec?.kind === 'trial' ? rec.source_batch_id : rec?.id;
  const link = (purpose, title) => '<a href="' + imageEscape(imageLink(purpose, d.post_id, sourceId)) + '">' +
    imageEscape(title) + '</a>';
  const branch = rec?.kind === 'formal' && rec.branch;
  let extraction;
  if (branch) extraction = link(branch, imageLabel(branch) + '草稿试跑');
  else if (d.selected_summary.target === 0) extraction = '<span>无配图提炼输入</span>';
  else extraction = '<label>选择提炼用途<select id="image-trial-branch" class="form-control">' +
    imageOptions([['', '请选择'], ...['person_single', 'person_group', 'env_single', 'env_group'].map(k => [k, imageLabel(k)])]) +
    '</select></label>';
  return '<nav class="record-trial-links" aria-label="草稿试跑">' + link('route', '分类路由草稿试跑') + extraction + '</nav>';
}

function recordOverview(d) {
  const s = d.selected_summary, rec = d.record;
  if (!rec) {
    return recordSection('建帖来源', recordFields([['记录状态', imageLabel(s.record_state)], ['配图原因', imageLabel(s.reason)]])) +
      (d.origin ? recordInputs(d, d.origin.facts) : '') + recordTrialLinks(d);
  }
  const info = recordFields([['批次结果', imageResultLabel(s)], ['生成入口', imageLabel(s.entry)],
    ['正文来源', imageLabel(s.body_source)], ['原描述', imageLabel(s.description_state)],
    ['选型方式', imageLabel(s.selection)], ['图片类型', imageLabel(s.image_type)],
    ['提炼分支', imageLabel(s.branch)], ['张数来源', imageLabel(rec.inputs.rule)]]);
  const phaseRows = Object.entries(imageStageNames).map(([key, name]) => [
    name, d.reused_text?.stages[key] ? '沿用来源批次' : imageLabel(s.stages[key])
  ]);
  const validationError = rec.stages.extract?.result?.validation_error ?? rec.stages.image?.result?.validation_error;
  if (validationError) phaseRows.push(['提炼校验', validationError]);
  const kind = rec.inputs.image_run;
  const retry = ['retry', 'pipeline_retry'].includes(kind) ? recordSection(kind === 'retry' ? '仅重试生图' : '重跑配图全流程',
    recordFields([['原失败批次', rec.source_batch_id], ['发起（UTC）', rec.created_at], ['结束（UTC）', rec.closed_at]]) +
    '<button type="button" class="btn btn-default" data-source-batch="' + imageEscape(rec.source_batch_id) + '">查看原失败记录</button>') : '';
  return retry + recordSection('记录概况', recordMetrics(s) + info) + recordSection('阶段状态', recordFields(phaseRows)) +
    recordInputs(d, rec.inputs) + recordTrialLinks(d);
}

function recordScores(title, rows) {
  if (!rows?.length) return '';
  const items = rows.map(r => '<li><strong>' + imageEscape(imageLabel(r.type)) + '</strong> <b>' +
    imageEscape(r.score) + '</b><span>' + imageEscape(r.reason) + '</span></li>').join('');
  return recordDetails(title + ' · 模型评估值', '<ol class="record-scores">' + items + '</ol>');
}

function recordRouteResult(result) {
  return recordScores('画面主体', result?.subjects) + recordScores('环境子类型', result?.environment) +
    (result?.ties && Object.values(result.ties).some(Boolean) ? recordDetails('最高分完全并列 · 取舍依据', imagePre(result.ties)) : '');
}

function recordTextStage(d, key, render) {
  const s = d.selected_summary;
  if (d.record.inputs.image_run !== 'retry') return render(s, d.record.stages[key], s.stages[key]);
  const source = d.reused_text;
  if (!source) return recordText('无法追溯本次重试的来源批次。');
  const stageSource = source.pipeline_retry ? '全流程重试批次' : '首次正式批次';
  const notice = '<p class="record-hint">沿用' + stageSource + '的结果，本次仅重试生图。 ' +
    '<button type="button" class="btn btn-link" data-source-batch="' + imageEscape(source.batch_id) +
    '">查看来源批次</button></p>';
  const stage = source.stages[key];
  return notice + (stage ? render(s, stage, stage.status) : recordText('来源批次缺少已保存的' + imageStageNames[key] + '记录。'));
}

function recordRouting(s, stage, status) {
  const result = stage?.result;
  const type = result?.image_type || s.image_type;
  return recordSection('选型结果', recordFields([['选型方式', imageLabel(s.selection)],
    ['路由状态', stage?.status === 'skipped' ? '人工指定，未执行自动路由' : imageLabel(status)],
    ['画面主体', imageLabel(result?.subject || s.subject)], ['图片类型', imageLabel(type)]])) + recordRouteResult(result);
}

function recordPlan(plan) {
  const shared = plan.shared;
  const constraints = shared && (typeof shared === 'object' ? recordFields(Object.entries(shared)) : recordText(shared));
  return recordSection('中文画面要点', recordText(plan.summary_zh)) +
    (constraints ? recordSection('共同约束', constraints) : '') +
    plan.plans.map((p, index) => '<article class="record-frame"><h4>画面计划 ' + imageEscape(p.position ?? index + 1) +
      '</h4>' + recordText(p.content_zh) + '<div class="record-english"><span>英文画面描述</span>' +
      recordText(p.description_en) + '</div>' + recordFields([['角度', p.angle], ['景别', p.shot], ['构图', p.composition]]) +
      '</article>').join('');
}

function recordExtraction(s, stage, status) {
  return recordSection('文本模型输出', recordFields([['提炼分支', imageLabel(s.branch)],
    ['提炼状态', imageLabel(status)], ['提炼模型', stage?.model ?? stage?.snapshot?.model]])) +
    (Array.isArray(stage?.result?.plans) ? recordPlan(stage.result) : recordText('尚无逐图提炼结果'));
}

function recordSubmission(d) {
  const rec = d.record, request = rec.request;
  if (!request) {
    return recordSection('尚无生图请求', recordText(rec.stages.image?.result?.validation_error ??
      ('生图阶段 · ' + imageLabel(d.selected_summary.stages.image))));
  }
  const sent = Boolean(request.first_submit_at);
  const payload = request.payload || {}, params = payload.parameters || {};
  const prompt = params.prompt ?? payload.prompt;
  const receipt = rec.stages.image?.result?.provider_receipt;
  const provider = payload.provider === 'volcengine_ark' ? '火山方舟' : payload.provider;
  const reference = params.image ?? payload.image;
  const negative = params.negative_prompt ?? payload.negative_prompt;
  const fields = [['供应商', provider], ['生图模型', params.model ?? payload.model], ['尺寸', params.size]];
  if (payload.target != null) fields.push(['目标张数', payload.target]);
  if (params.sequential_image_generation_options) fields.push(['组图上限', params.sequential_image_generation_options.max_images]);
  if (params.watermark != null) fields.push(['可见水印', params.watermark ? '开启' : '关闭']);
  if (reference != null || payload.provider === 'volcengine_ark') fields.push(['参考图', reference == null ? '无' : imageJson(reference)]);
  if (negative != null || payload.negative_state === 'not_submitted') fields.push(['负向提示词', negative ?? '无提交字段']);
  const statuses = {prepared: '待提交', submitting: '提交中', pending: '等待返回', unconfirmed: '结果待确认',
    terminal: '已返回结果', terminal_failed: '供应商返回失败', finished: '已结束', deadline: '已到截止时间'};
  const tracking = [['请求状态', statuses[request.status] || imageLabel(request.status)]];
  if (sent) tracking.push(['首次提交（UTC）', request.first_submit_at], ['截止时间（UTC）', request.deadline]);
  if (receipt) tracking.push(['供应商 HTTP 请求号', receipt.request_id], ['HTTP 状态', receipt.http_status]);
  if (request.task_id) tracking.push(['供应商任务号', request.task_id]);
  const copyPrompt = typeof prompt === 'string' ? '<button type="button" class="record-copy" data-copy="prompt">复制提示词</button>' : '';
  const raw = imagePre(request.payload) + '<button type="button" class="btn btn-default" data-copy="request">复制请求</button>';
  return '<div class="record-request"><div class="record-request-heading"><h4>' +
    (sent ? '实际提交的提示词' : '待提交的提示词') + '</h4>' + copyPrompt + '</div>' +
    recordText(prompt ?? '请求快照中未记录提示词') + '</div>' +
    recordSection(sent ? '已提交的请求参数' : '待提交的请求参数', recordFields(fields)) +
    recordSection('提交记录', recordFields(tracking)) +
    recordDetails(sent ? '实际提交的完整请求（1 份）' : '待提交的请求（已保存）', raw);
}

function recordMediaURL(raw) {
  if (!raw) return null;
  try {
    const url = new URL(raw, location.href);
    return ['http:', 'https:'].includes(url.protocol) ? url.href : null;
  } catch { return null; }
}

function recordImages(d) {
  const rec = d.record;
  const error = rec.stages.image?.result?.provider_error;
  const items = rec.images.map(item => {
    const url = recordMediaURL(item.url);
    return '<figure>' + (url ? '<a href="' + imageEscape(url) + '" target="_blank" rel="noopener">' +
      '<img loading="lazy" alt="第 ' + imageEscape(item.position) + ' 项已转存图片" src="' + imageEscape(url) + '"></a>' : '') +
      '<figcaption><strong>返回 ' + imageEscape(item.position) + '</strong> · ' + imageEscape(imageLabel(item.status)) +
      (item.created_at ? '<small>记录时间（UTC） ' + imageEscape(item.created_at) + '</small>' : '') +
      (item.provider_id != null ? '<small>返回标识 ' + imageEscape(item.provider_id) + '</small>' : '') +
      (item.detail?.error ? '<p class="record-error">' + imageEscape(imageJson(item.detail.error)) + '</p>' : '') +
      '</figcaption></figure>';
  }).join('');
  return recordSection('图片与失败项', recordText(imageResultLabel(d.selected_summary)) + recordMetrics(d.selected_summary) +
    (error ? '<p class="record-error">供应商反馈 · ' + imageEscape(imageJson(error)) + '</p>' : '') +
    (items ? (d.image_association ? '<p class="record-hint">按供应商返回顺序展示，与逐图计划的对应关系未确认。</p>' : '') +
      '<div class="record-gallery">' + items + '</div>' : recordText('无已保存图片项'))) +
    (rec.request?.returned != null ? recordDetails('原始返回项', imagePre(rec.request.returned)) : '');
}

function recordImageDebug(d) {
  const rec = d.record;
  const summary = d.selected_summary;
  const fields = [
    ['调试批次', rec.id], ['来源正式批次', rec.source_batch_id], ['操作人', rec.actor],
    ['开始（UTC）', rec.created_at], ['结束（UTC）', rec.closed_at], ['调试状态', imageResultLabel(summary)]
  ];
  if (rec.inputs.template_source) fields.push(['模板来源', rec.inputs.template_source === 'draft' ? '已保存草稿' : '生效模板']);
  const version = rec.inputs.template_version ?? rec.request?.payload?.template_version;
  if (version != null) fields.push(['模板版本', version]);
  if (rec.inputs.prompt_edited != null) fields.push(['本次提示词', rec.inputs.prompt_edited ? '已手动修改' : '模板生成']);
  return recordSection('独立生图调试', recordText('复用来源批次的画面提炼结果。调试图片仅保存在本记录。') +
    recordFields(fields)) + recordImages(d) + recordSubmission(d) + recordDetails('调试输入快照', imagePre(rec.inputs));
}

async function copyImageRequest(button, request) {
  const payload = request.payload;
  const value = button.dataset.copy === 'prompt' ? payload.parameters?.prompt ?? payload.prompt : JSON.stringify(payload, null, 2);
  try {
    await navigator.clipboard.writeText(value);
    button.textContent = '已复制';
  } catch { button.textContent = '请选中文本复制'; }
}

function recordImageActions(d) {
  const rec = d.record, role = getAdminRole();
  if (rec?.kind !== 'formal') return '';
  const canWrite = ['super_admin', 'ai_trainer'].includes(role);
  const link = canWrite || role === 'observer' ? '<a href="' + imageEscape(imageLink('request', d.post_id, rec.id)) + '">生图请求调试</a>' : '';
  const outcome = d.selected_summary.outcome;
  const actions = [];
  let status = '';
  if (['retry', 'pipeline_retry'].includes(rec.inputs.image_run)) {
    const name = rec.inputs.image_run === 'pipeline_retry' ? '全流程重跑' : '生图重试';
    const stage = imageResultLabel(d.selected_summary);
    const started = rec.request?.first_submit_at || Object.values(rec.stages).some(s => s.attempts > 0 || s.status === 'running');
    status = name + (rec.closed_at ? '已结束' : started ? '进行中' : '已受理') + ' · ' + stage;
    if (!rec.closed_at && canWrite) {
      actions.push('<button type="button" class="btn btn-default" id="image-retry" disabled>仅重试生图</button>',
        '<button type="button" class="btn btn-primary" id="image-pipeline-retry" disabled>重跑配图全流程</button>');
    }
  }
  if (rec.closed_at && canWrite && ['images_failed', 'route_failed', 'extract_failed'].includes(outcome)) {
    if (d.current?.batch_id && d.current.batch_id !== rec.id) {
      actions.push('<span>当前正式批次已变更</span><button type="button" class="btn btn-default" data-source-batch="' +
        imageEscape(d.current.batch_id) + '">查看当前正式批次</button>');
    } else {
      if (outcome === 'images_failed') {
        actions.push(d.can_retry_image ? '<div class="record-retry-option"><button type="button" class="btn btn-default" id="image-retry">仅重试生图</button><small>沿用原提示词和参数</small></div>' :
          '<span>' + imageEscape(d.image_retry_reason) + '</span>');
      }
      if (d.can_retry_pipeline) {
        const steps = rec.inputs.manual_type ? '沿用指定类型，重新提炼、生图' : '重新分类、提炼、生图';
        actions.push('<div class="record-retry-option"><button type="button" class="btn btn-primary" id="image-pipeline-retry">重跑配图全流程</button><small>按当前正文' + (rec.inputs.manual_type ? '，' : '') + steps + '</small></div>');
      } else if (d.pipeline_retry_reason !== d.image_retry_reason || outcome !== 'images_failed') {
        actions.push('<span>' + imageEscape(d.pipeline_retry_reason) + '</span>');
      }
      if (d.can_retry_image || d.can_retry_pipeline) actions.push('<small>成功后补图至原帖</small>');
    }
  }
  return '<div class="record-image-actions">' + (status ? '<strong class="record-run-status" role="status">' + imageEscape(status) + '</strong>' : '') +
    link + actions.join('') +
    '<span id="image-action-status" role="status"></span></div>';
}

function recordCalls(d) {
  const rec = d.record;
  return Object.entries(imageStageNames).map(([key, title]) => {
    const stage = rec.stages[key];
    const status = imageLabel(d.selected_summary.stages[key]);
    if (!stage) return recordSection(title, recordText(status));
    const facts = [['阶段状态', status],
      [key === 'image' ? '生图提交' : '文本请求', (key === 'image' ? Number(Boolean(rec.request?.first_submit_at)) : stage.attempts) + ' 次']];
    if (stage.snapshot?.model) facts.push(['模型', stage.snapshot.model]);
    if (stage.snapshot?.prompt_version != null) facts.push(['Prompt 版本', stage.snapshot.prompt_version]);
    facts.push(['开始（UTC）', stage.started_at], ['结束（UTC）', stage.ended_at]);
    return recordSection(title, recordFields(facts) + recordDetails('查看阶段快照与调用明细', imagePre({
      snapshot: stage.snapshot, result: stage.result, started_at: stage.started_at, ended_at: stage.ended_at,
      attempts: rec.attempts.filter(attempt => attempt.stage === key)
    })));
  }).join('');
}

const imageRecordTabs = [
  ['overview', '概览', recordOverview],
  ['route', '分类路由', d => recordTextStage(d, 'route', recordRouting)],
  ['extract', '提炼结果', d => recordTextStage(d, 'extract', recordExtraction)],
  ['request', '生图请求', recordSubmission],
  ['images', '图片结果', recordImages],
  ['calls', '调用记录', recordCalls]
];

function recordSelectors(d) {
  const rec = d.record;
  function select(label, id, ids, placeholder, selected) {
    if (!ids.length) return '';
    return '<label>' + label + '<select class="form-control" id="' + id + '">' +
      imageOptions([['', placeholder], ...ids.map(value => [value, value])], selected) + '</select></label>';
  }
  return '<div class="record-tools">' +
    select('正式批次', 'image-formal', d.formal, '当前展示记录', rec?.kind === 'formal' ? rec.id : '') +
    select('文本试跑历史', 'image-history', d.trials, '选择试跑记录', rec?.kind === 'trial' ? rec.id : '') +
    select('独立生图调试历史', 'image-debug-history', d.image_debugs || [], '选择调试记录', rec?.kind === 'image_debug' ? rec.id : '') +
    '<button type="button" id="image-record-refresh" class="btn btn-default">刷新记录</button></div>';
}

function renderImageRecord(body, d, bid, preferredTab) {
  let activeTab = preferredTab;
  const rec = d.record, formal = rec?.kind === 'formal';
  const reload = batch => openImageRecord(d.post_id, batch, activeTab);
  body.classList.toggle('has-tabs', formal);
  if (formal) {
    const tabs = imageRecordTabs.map(([id, label]) => '<button type="button" role="tab" id="record-tab-' + id +
      '" aria-controls="record-panel-' + id + '">' + label + '</button>').join('');
    const panels = imageRecordTabs.map(([id]) => '<div id="record-panel-' + id + '" role="tabpanel" tabindex="0" ' +
      'aria-labelledby="record-tab-' + id + '" hidden></div>').join('');
    body.innerHTML = recordSelectors(d) + recordImageActions(d) + '<div class="record-tabs" role="tablist" aria-label="配图记录分类">' + tabs +
      '</div><div class="record-scroll">' + panels + '</div>';
    const scroller = body.querySelector('.record-scroll');
    function show(id, focus) {
      activeTab = id;
      for (const [key, , render] of imageRecordTabs) {
        const selected = key === id, tab = imageById('record-tab-' + key), panel = imageById('record-panel-' + key);
        tab.setAttribute('aria-selected', String(selected));
        tab.tabIndex = selected ? 0 : -1;
        panel.hidden = !selected;
        if (selected && !panel.hasChildNodes()) panel.innerHTML = render(d);
        if (selected && focus) tab.focus();
      }
      scroller.scrollTop = 0;
    }
    imageRecordTabs.forEach(([id], index) => {
      const tab = imageById('record-tab-' + id);
      tab.onclick = () => show(id, false);
      tab.onkeydown = e => {
        const count = imageRecordTabs.length;
        const next = {ArrowLeft: (index + count - 1) % count, ArrowRight: (index + 1) % count, Home: 0, End: count - 1}[e.key];
        if (next == null) return;
        e.preventDefault();
        show(imageRecordTabs[next][0], true);
      };
    });
    show(imageRecordTabs.some(([id]) => id === activeTab) ? activeTab : 'overview', false);
  } else {
    activeTab = 'overview';
    const trial = rec?.kind === 'trial';
    const content = trial ? recordSection('文本试跑对照', imageComparison(d, result => {
      if (Array.isArray(result.plans)) return recordPlan(result);
      if (result.subjects) return recordFields([['图片类型', imageLabel(result.image_type)]]) + recordRouteResult(result);
      return imagePre(result);
    })) + recordTrialLinks(d) : rec?.kind === 'image_debug' ? recordImageDebug(d) +
      '<button type="button" class="btn btn-default" data-source-batch="' + imageEscape(rec.source_batch_id) + '">查看来源正式批次</button>' : recordOverview(d);
    body.innerHTML = recordSelectors(d) + '<div class="record-scroll">' + content + '</div>';
  }
  for (const select of body.querySelectorAll('#image-formal, #image-history, #image-debug-history')) select.onchange = () => reload(select.value);
  imageById('image-record-refresh').onclick = () => reload(bid);
  const retryButtons = body.querySelectorAll('#image-retry:enabled, #image-pipeline-retry:enabled');
  const retryKey = button => imageActionKey(button.id === 'image-pipeline-retry' ? 'pipeline_retry' : 'retry', d.post_id, rec.id);
  if (Array.from(retryButtons).some(button => sessionStorage.getItem(retryKey(button)))) {
    imageById('image-action-status').textContent = '上次提交尚未查到新批次。再次点击同一按钮将沿用上次请求号。';
  }
  for (const retry of retryButtons) {
    const full = retry.id === 'image-pipeline-retry';
    const seq = imageRecordRequest, key = retryKey(retry);
    retry.onclick = async () => {
      if (retry.disabled || pendingImageRetries.has(d.post_id) || seq !== imageRecordRequest) return;
      for (const button of retryButtons) button.disabled = true;
      const feedback = imageById('image-action-status');
      feedback.textContent = full ? '正在创建全流程重试批次…' : '正在提交原生图请求…';
      try {
        const request = submitSavedImageAction(key, '/api/admin/feed/posts/' + d.post_id + '/' + retry.id,
          {source_batch_id: rec.id});
        pendingImageRetries.set(d.post_id, request);
        const res = await request;
        if (seq !== imageRecordRequest) return;
        if (res?.code === 0 && res.data?.id) {
          loadPosts();
          await openImageRecord(d.post_id, res.data.id, full ? 'overview' : 'images');
        } else if (res?.httpStatus === 409 || sessionStorage.getItem(key)) {
          await openImageRecord(d.post_id);
        } else {
          feedback.textContent = lfErrorText(res);
        }
      } finally {
        pendingImageRetries.delete(d.post_id);
        if (seq === imageRecordRequest) {
          for (const button of retryButtons) button.disabled = false;
        }
      }
    };
  }
  body.onchange = e => {
    if (e.target.id === 'image-trial-branch' && e.target.value) {
      const source = rec?.kind === 'trial' ? rec.source_batch_id : rec?.id;
      location.assign(imageLink(e.target.value, d.post_id, source));
    }
  };
  body.onclick = async e => {
    const source = e.target.closest('[data-source-batch]');
    if (source) { reload(source.dataset.sourceBatch); return; }
    const button = e.target.closest('[data-copy]');
    if (!button) return;
    await copyImageRequest(button, rec.request);
  };
}

async function openImageRecord(pid, bid, preferredTab = 'overview') {
  clearTimeout(imageRecordRefreshTimer);
  const seq = ++imageRecordRequest, body = imageById('image-record-body');
  const overlay = imageById('image-record-modal');
  if (!overlay.classList.contains('show')) imageRecordOpener = document.activeElement;
  openModal('image-record-modal');
  imageById('image-record-post').textContent = '帖子 #' + pid;
  const totals = imageById('image-record-totals');
  totals.hidden = true;
  imageById('image-record-context').textContent = '';
  overlay.querySelector('.modal-header button').focus();
  body.classList.remove('has-tabs');
  body.textContent = '读取中…';
  const url = new URL(location.href);
  url.searchParams.set('post', pid);
  if (bid) url.searchParams.set('batch', bid);
  else url.searchParams.delete('batch');
  history.replaceState(null, '', url);
  const pending = pendingImageRetries.get(Number(pid));
  if (pending) {
    await pending.catch(() => {});
    if (seq !== imageRecordRequest) return;
  }
  const res = await adminRequest('GET', imageTraceURL(pid, bid), null, false, imageOpts);
  if (seq !== imageRecordRequest) return;
  if (res?.code !== 0) {
    body.textContent = lfErrorText(res) + ' ';
    const retry = document.createElement('button');
    retry.textContent = '重读记录';
    retry.className = 'btn btn-default';
    retry.onclick = () => openImageRecord(pid, bid, preferredTab);
    body.append(retry);
    return;
  }
  displayImageRecord(body, res.data, bid, preferredTab);
}

function displayImageRecord(body, d, bid, preferredTab) {
  const totals = imageById('image-record-totals');
  const counts = d.formal_totals;
  totals.querySelector('strong').textContent = counts
    ? '重试 ' + counts.manual_retries + ' 次，累计失败 ' + counts.failed_batches + ' 次'
    : '无可追溯记录';
  totals.classList.toggle('has-failures', counts?.failed_batches > 0);
  totals.hidden = false;
  imageById('image-record-context').textContent = [imageLabel(d.generation_status), imagePublication(d),
    '计划发布 ' + formatWallClock(d.scheduled_publish_time)].join(' · ');
  renderImageRecord(body, d, bid, preferredTab);
  const rec = d.record;
  if (rec?.kind === 'formal' && !rec.closed_at && ['retry', 'pipeline_retry'].includes(rec.inputs.image_run)) {
    watchImageRetry(body, d, bid, imageRecordRequest);
  }
}

function watchImageRetry(body, previous, bid, seq) {
  async function refresh() {
    if (seq !== imageRecordRequest) return;
    const res = await adminRequest('GET', imageTraceURL(previous.post_id, previous.record.id), null, false,
      {...imageOpts, timeoutMs: 10000});
    if (seq !== imageRecordRequest) return;
    const feedback = imageById('image-action-status');
    if (res?.code !== 0) {
      feedback.textContent = '进度暂时无法读取，请刷新记录。';
      if (![401, 403, 404].includes(res?.httpStatus || res?.code)) imageRecordRefreshTimer = setTimeout(refresh, 5000);
      return;
    }
    feedback.textContent = '';
    if (JSON.stringify(res.data) === JSON.stringify(previous)) {
      imageRecordRefreshTimer = setTimeout(refresh, 2000);
      return;
    }
    const activeTab = body.querySelector('[role="tab"][aria-selected="true"]').id.replace('record-tab-', '');
    const scrollTop = body.querySelector('.record-scroll').scrollTop;
    const panel = body.querySelector('[role="tabpanel"]:not([hidden])');
    const expanded = new Set(Array.from(panel.querySelectorAll('details[open] > summary'), el => el.textContent));
    const focusId = body.contains(document.activeElement) && document.activeElement.id;
    displayImageRecord(body, res.data, bid, activeTab);
    for (const summary of body.querySelectorAll('[role="tabpanel"]:not([hidden]) details > summary')) {
      if (expanded.has(summary.textContent)) summary.parentElement.open = true;
    }
    body.querySelector('.record-scroll').scrollTop = scrollTop;
    if (focusId) imageById(focusId)?.focus({preventScroll: true});
    if (res.data.record.closed_at) loadPosts();
  }
  imageRecordRefreshTimer = setTimeout(refresh, 2000);
}

function closeImageRecord() {
  clearTimeout(imageRecordRefreshTimer);
  imageRecordRequest++;
  closeModal('image-record-modal');
  const url = new URL(location.href);
  url.searchParams.delete('post');
  url.searchParams.delete('batch');
  history.replaceState(null, '', url);
  if (imageRecordOpener?.isConnected) imageRecordOpener.focus();
  imageRecordOpener = null;
}

imageById('image-record-modal')?.addEventListener('keydown', e => {
  if (e.key === 'Escape') { e.preventDefault(); closeImageRecord(); return; }
  if (e.key !== 'Tab') return;
  const focusable = Array.from(e.currentTarget.querySelectorAll('button, select, a[href], summary, [tabindex]'))
    .filter(el => el.tabIndex >= 0 && !el.disabled && el.getClientRects().length);
  const first = focusable[0], last = focusable[focusable.length - 1];
  if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
  else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
});
