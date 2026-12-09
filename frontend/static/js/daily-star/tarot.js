import { art } from './art.js';
import { historyTabs, pagination } from './public.js';
import { dateLabel, dateLine, historyRow, icon, illustration, reading, revealCard } from './tarot-card.js';
import { element, button, session, signs } from './view.js';

const recordId = /^[\da-f]{8}-[\da-f]{4}-[\da-f]{4}-[\da-f]{4}-[\da-f]{12}$/i;
const pageSize = 10;

function screen(v) {
  const root = element('div', null, 'tarot-screen');
  const sky = element('div', null, 'tarot-sky');
  sky.setAttribute('aria-hidden', 'true');
  sky.append(element('div', null, 'tarot-sky-tint'), element('div', null, 'tarot-landscape'),
    element('div', null, 'tarot-history-shade'));
  const content = element('div', null, 'tarot-content');
  root.append(sky, content);
  v.main.append(root);
  const asset = (property, name) => root.style.setProperty(property, 'url("' + art(name) + '")');
  asset('--tarot-nebula', 'nebula-full');
  asset('--tarot-moon', 'private/moon');
  asset('--tarot-title-mask', 'tarot/mask-history-title');
  function show(scene, body) {
    root.dataset.scene = scene;
    asset('--tarot-mask', 'tarot/mask-' + scene);
    content.replaceChildren(body);
  }
  show('state', element('p', '正在读取塔罗…', 'tarot-loading'));
  return {show, content};
}

function historyLink(open) {
  const link = button('塔罗历史', open, 'tarot-history-link');
  link.setAttribute('aria-label', '查看塔罗历史');
  link.append(icon('arrow'));
  return link;
}

function state(heading, message, actionText, action, openHistory) {
  const section = element('section', null, 'tarot-state');
  const controls = element('div', null, 'tarot-state-actions');
  controls.append(button(actionText, action, 'tarot-primary'));
  if (openHistory) controls.append(historyLink(openHistory));
  section.append(element('h2', heading), element('p', message), controls);
  return section;
}

function undrawn(v, today, draw, openHistory) {
  const section = element('section', null, 'tarot-draw');
  const figure = illustration(v, today, true, v.reload);
  if (today.card_back) {
    const flip = button('', draw, 'tarot-card-trigger');
    flip.setAttribute('aria-label', '翻开今日塔罗牌');
    figure.append(flip);
  }
  const hint = element('p', '轻点牌面或下方按钮，每天可抽一张。');
  hint.setAttribute('role', 'status');
  section.append(dateLine(today.date || v.scope.date), element('h2', '今日塔罗', 'tarot-title'),
    figure, element('h3', '翻开今天的一点灵感'), hint,
    button('抽取今日卡牌', draw, 'tarot-primary'), historyLink(openHistory));
  return section;
}

function pendingDraw(key) {
  try {
    const item = JSON.parse(session(key) || 'null');
    return item && recordId.test(item.id) && /^\d{4}-\d{2}-\d{2}$/.test(item.date) ? item : null;
  } catch {
    return null;
  }
}

export async function tarot(v) {
  const page = Math.max(1, parseInt(v.params.get('page'), 10) || 1);
  const sign = Object.hasOwn(signs, v.params.get('sign')) ? v.params.get('sign') : v.scope.default_sign;
  const listArgs = {page, sign};
  const openHistory = () => v.protect('tarot-history', listArgs);
  const home = () => v.go('home');
  const list = v.view === 'tarot-history', detail = v.view === 'tarot-record';
  v.root.classList.add('star-tarot-page');
  const header = (subtitle = '每日星语 · 塔罗', snapshot = detail) => v.header({
    title: list ? '塔罗历史' : snapshot ? '塔罗记录' : '今日塔罗',
    subtitle, back: snapshot ? openHistory : home, backLabel: snapshot ? '返回塔罗历史' : '返回星语首页',
    actionIcon: 'history', actionLabel: list ? '公共星语历史' : '塔罗历史',
    action: list ? () => v.go('history', {sign}) : openHistory
  });
  header();
  const pageView = screen(v);

  function showState(...options) {
    pageView.show('state', state(...options));
  }
  function showReading(record, inHistory, action, drawView) {
    const snapshot = inHistory && record.date !== v.scope.date;
    if (inHistory) header(snapshot ? '塔罗快照 · ' + dateLabel(record.date) : '每日星语 · 塔罗', snapshot);
    if (!record.available) {
      showState('这一张牌暂不可用', dateLabel(record.date), '返回塔罗历史', openHistory);
      return;
    }
    const section = reading(v, record, () => reloadRecord(record.id, inHistory));
    const foot = element('div', null, 'tarot-reading-foot');
    const link = button(snapshot ? '返回塔罗历史' : '查看塔罗历史', openHistory, 'tarot-secondary');
    foot.append(link);
    section.append(foot);
    function display() {
      pageView.show('reading', section);
      const meaning = section.querySelector('.tarot-meaning p');
      if (inHistory) v.observe(meaning, 'tarot_record');
      if (action) v.observe(meaning, action);
    }
    if (drawView) return revealCard(v, drawView, section, display);
    display();
  }
  async function loadRecord(id) {
    if (!recordId.test(id)) throw new Error('这条记录暂不可用');
    return v.private('me/tarot/history/' + encodeURIComponent(id));
  }
  async function reloadRecord(id, inHistory) {
    try {
      const record = await loadRecord(id);
      if (v.current()) showReading(record, inHistory);
    } catch (e) {
      if (!v.current() || e.name === 'AbortError') return;
      if (e.code === 10902 || !recordId.test(id)) {
        showState('这一张牌暂不可用', '可以回到历史查看其他记录。', '返回塔罗历史', openHistory);
      } else {
        showState('暂时无法读取这张牌', e.message, '重试', () => reloadRecord(id, inHistory), openHistory);
      }
    }
  }
  async function showHistory() {
    const response = await v.private('me/tarot/history?' + new URLSearchParams({page_size:pageSize, page}));
    if (!v.current()) return;
    void window.LxmVisitor?.signal('star_history', v.token);
    if (response.total && !response.list.length && page > 1) {
      v.go('tarot-history', {page:Math.ceil(response.total / pageSize), sign});
      return;
    }
    const section = element('section', null, 'tarot-history');
    v.observe(section,'tarot_history',false);
    const tabs = historyTabs(v, sign);
    if (!response.total) {
      section.classList.add('tarot-empty');
      section.append(tabs, element('h2', '还没有抽牌记录'),
        button('查看今日塔罗', () => v.go('tarot'), 'tarot-primary'));
      pageView.show('empty', section);
      return;
    }
    section.append(element('p', '我的抽牌记录', 'tarot-history-kicker'), element('h2', '塔罗历史', 'tarot-title'), tabs);
    let currentMonth;
    for (const card of response.list) {
      const month = card.date.slice(0, 7);
      if (currentMonth !== month) {
        const [year, number] = month.split('-');
        section.append(element('h3', year + ' 年 ' + Number(number) + ' 月', 'tarot-month'));
        currentMonth = month;
      }
      section.append(historyRow(v, card, () => v.go('tarot-record', {id:card.id, ...listArgs}), v.reload));
    }
    if (response.total > pageSize) {
      section.append(pagination(page, response.total, pageSize, next => v.go('tarot-history', {page:next, sign})));
    }
    pageView.show('history', section);
  }
  if (!v.owner) {
    if (list || detail) {
      showState('塔罗历史', '登录后可以回看自己的抽牌记录。', '登录查看塔罗历史', openHistory);
    } else if (v.scope.tarot) {
      showState('翻开今天的一点灵感', '登录后可以抽取今天的卡牌，回看自己的抽牌记录。',
        '抽取今日卡牌', () => v.protect('tarot'));
    } else {
      showState('抽牌暂未开放', '登录后可以回看自己的抽牌记录。', '返回星语首页', home, openHistory);
    }
    return;
  }
  if (detail) return reloadRecord(v.params.get('id') || '', true);
  if (list) return showHistory();

  const key = 'draw:' + v.owner.account_id + ':' + v.owner.generation;
  const prior = pendingDraw(key);
  let attempt = prior?.date === v.scope.date ? prior : null;
  let submitting = false;
  function clearAttempt(item) {
    if (item && pendingDraw(key)?.id === item.id) session(key, null);
  }
  function uncertain() {
    showState('抽牌结果尚未确认', '核对上次抽牌后，即可查看这次的结果。', '核对上次抽牌', draw, openHistory);
  }
  function showToday(record, readingAction, drawView) {
    if (record.state === 'drawn') {
      clearAttempt(attempt);
      attempt = null;
      return showReading(record, false, readingAction, drawView);
    } else if (record.state === 'cleared') {
      clearAttempt(attempt);
      attempt = null;
      showState('今天的记录已清除', '今天的抽牌次数已经使用。明天可以再来翻开一张牌。',
        '返回星语首页', home, openHistory);
    } else if (attempt) {
      uncertain();
    } else if (v.scope.tarot && record.can_draw) {
      pageView.show('draw', undrawn(v, record, draw, openHistory));
    } else {
      showState('抽牌暂未开放', '可以回看之前的抽牌记录。', '返回星语首页', home, openHistory);
    }
  }
  async function draw() {
    if (submitting || !v.current()) return;
    submitting = true;
    const drawView = pageView.content.querySelector('.tarot-draw');
    if (drawView) {
      drawView.setAttribute('aria-busy', 'true');
      drawView.querySelectorAll('.tarot-card-trigger, .tarot-primary').forEach(control => { control.disabled = true; });
      drawView.querySelector('[role="status"]').textContent = '正在翻开今天的牌…';
    }
    try {
      attempt ||= {date:v.scope.date, id:crypto.randomUUID()};
      session(key, JSON.stringify(attempt));
      const result = await v.private('me/tarot', {
        method:'POST', body:{...v.owner, page_date:attempt.date, request_id:attempt.id}
      });
      if (v.current()) await showToday(result, result.id===attempt.id?'interpretation':null, drawView);
    } catch (e) {
      if (!v.current() || e.name === 'AbortError') return;
      if (e.code === 10901) {
        clearAttempt(attempt);
        attempt = null;
        showState('业务日已更新', '请刷新后再抽。', '刷新', v.reload, openHistory);
      } else if (e.code === 10900 || e.code === 10902) {
        clearAttempt(attempt);
        attempt = null;
        showState('抽牌暂未开放', '可以回看之前的抽牌记录。', '返回星语首页', home, openHistory);
      } else {
        uncertain();
      }
    } finally {
      submitting = false;
    }
  }
  const today = await v.private('me/tarot');
  if (!v.current()) return;
  const reopenKey='open-tarot:'+v.owner.account_id;
  const activeOpen=session(reopenKey)===v.scope.date;
  session(reopenKey,null);
  showToday(today, attempt && today.id===attempt.id?'interpretation':activeOpen?'reopen':null);
  if (prior && prior.date !== v.scope.date) {
    // An earlier business day is reconciled with a read, never with today's draw action.
    const recovery = element('section', null, 'tarot-recovery');
    pageView.content.after(recovery);
    async function recover() {
      try {
        const record = await loadRecord(prior.id);
        if (!v.current()) return;
        clearAttempt(prior);
        recovery.replaceChildren(element('h2', '上次抽牌 · ' + record.date),
          historyRow(v, record, () => v.go('tarot-record', {id:record.id, ...listArgs}), recover));
      } catch (e) {
        if (!v.current() || e.name === 'AbortError') return;
        if (e.code === 10902) {
          clearAttempt(prior);
          recovery.replaceChildren(element('p', '上一业务日没有可恢复的抽牌记录，请刷新后继续'), button('刷新', v.reload));
        } else {
          recovery.replaceChildren(element('p', '上次抽牌结果尚未确认'), button('核对上次抽牌', recover));
        }
      }
    }
    await recover();
  }
}
