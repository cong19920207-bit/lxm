/* A single Beijing date window drives the overview, analyses and device drill-down. */
window.UsageReport = (() => {
  const pages = {index:'默认首页', login:'登录', settings:'设置', unknown:'未知', chat:'聊天', feed:'朋友圈',
    diary:'日记', memory:'记忆', relationship:'关系', pet:'养宠', xingyu:'每日星语'};
  const clock = new Intl.DateTimeFormat('sv-SE', {timeZone:'Asia/Shanghai', dateStyle:'short', timeStyle:'medium'});
  const numbers = new Intl.NumberFormat('zh-CN', {maximumFractionDigits:2});
  const origins = ['main_login', 'main_guest', 'public', 'total'];
  const originLabels = ['主站登录', '主站游客', '独立公开朋友圈', '全帖合计'];
  const offsets = ['d1', 'd7', 'd14', 'd30'];
  const retentionStates = {uncollected:'未采集', not_due:'未到期', observing:'观察中', partial:'部分周期'};

  function el(tag, text, cls) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.append(text);
    return node;
  }
  function button(text, handler, cls = 'btn btn-default') {
    const node = el('button', text, cls);
    node.type = 'button';
    node.addEventListener('click', handler);
    return node;
  }
  function label(text, key) {
    const node = el('span', text);
    if (key) node.dataset.metric = key;
    return node;
  }
  function showCoverage(trigger, name, coverage) {
    const dialog = el('dialog', null, 'usage-coverage-dialog');
    dialog.setAttribute('aria-label', name + '的采集时段');
    const heading = el('h2', name + '的采集时段');
    const list = el('ul');
    for (const [from,to] of coverage.intervals) {
      list.append(el('li', clock.format(new Date(from)) + ' 至 ' + clock.format(new Date(to))));
    }
    const close = button('关闭', () => dialog.close());
    dialog.append(heading, el('p', '北京时间 · 截至 ' + clock.format(new Date(coverage.as_of))), list, close);
    dialog.addEventListener('close', () => { dialog.remove(); trigger.focus({preventScroll:true}); }, {once:true});
    document.body.append(dialog);
    dialog.showModal();
    close.focus({preventScroll:true});
  }
  function value(text, coverage, name, detail, progress) {
    const wrap = el('span', null, 'usage-value');
    if (coverage.status === 'uncollected') {
      wrap.append(el('span', '未采集', 'usage-empty-value'));
      return wrap;
    }
    wrap.append(el('span', text, 'usage-number'));
    if (progress != null) {
      const bar = el('progress');
      bar.max = 1;
      bar.value = progress;
      bar.setAttribute('aria-hidden','true');
      wrap.append(bar);
    }
    if (detail) wrap.append(el('small', detail, 'usage-ratio'));
    if (coverage.status === 'partial') {
      const badge = button('部分周期', event => showCoverage(event.currentTarget, name, coverage), 'usage-coverage');
      badge.setAttribute('aria-label', name + '部分周期，查看实际采集时段');
      wrap.append(badge);
    }
    return wrap;
  }
  function reading(metric, unit, name, withRatio = false, withBar = false) {
    const n = metric.value;
    const text = n == null ? '—' : numbers.format(unit === '%' ? n*100 : n) + unit;
    const detail = withRatio && metric.denominator != null ? metric.numerator + ' / ' + metric.denominator : '';
    return value(text, metric.coverage, name, detail, withBar ? n : null);
  }
  function metricTile(name, key, metric, unit) {
    const tile = el('div', null, 'usage-tile');
    tile.dataset.helpState = {partial:'部分周期', uncollected:'未采集'}[metric.coverage.status] || '';
    tile.append(el('dt', label(name, key)), el('dd', reading(metric, unit, name, unit === '%')));
    return tile;
  }
  function panel(id, title) {
    const node = el('section', null, 'usage-panel');
    node.id = id;
    const heading = el('h2', title);
    heading.id = id+'-heading';
    node.setAttribute('aria-labelledby', heading.id);
    node.append(heading);
    return node;
  }
  function table(headers, rows, name) {
    const wrap = el('div', null, 'usage-scroll');
    wrap.setAttribute('role','region');
    wrap.setAttribute('aria-label',name);
    wrap.tabIndex = 0;
    const t = el('table', null, 'usage-table');
    const head = t.createTHead().insertRow();
    for (const header of headers) {
      const th = el('th', Array.isArray(header) ? label(...header) : header);
      th.scope = 'col';
      head.append(th);
    }
    const body = t.createTBody();
    for (const cells of rows) {
      const tr = body.insertRow();
      for (const cell of cells) tr.insertCell().append(cell);
    }
    wrap.append(t);
    return wrap;
  }
  function pagination(data, label, go) {
    const count = Math.ceil(data.total/data.page_size);
    if (count < 2) return null;
    const nav = el('nav', null, 'usage-pagination');
    nav.setAttribute('aria-label', label+'分页');
    const previous = button('上一页', () => go(data.page-1));
    const next = button('下一页', () => go(data.page+1));
    previous.disabled = data.page <= 1;
    next.disabled = data.page >= count;
    nav.append(previous, el('span',data.page+' / '+count), next);
    return nav;
  }

  function overview(d) {
    const node = panel('usage-overview','主站总览');
    const main = el('dl', null, 'usage-kpis');
    const extra = el('dl', null, 'usage-secondary');
    main.append(metricTile('主站访问设备','main.devices',d.overview.devices,' 台'),
      metricTile('业务访问设备','main.business_devices',d.overview.business_devices,' 台'),
      metricTile('业务覆盖率','main.business_rate',d.overview.business_rate,'%'),
      metricTile('按主站设备平均停留','main.average_seconds',d.duration.all.average,' 秒'));
    extra.append(metricTile('全站有效前台时长','main.duration',d.duration.all.total,' 秒'),
      metricTile('无设备编号打开','main.unidentified',d.overview.unidentified_opens,' 次'),
      metricTile('独立公开朋友圈打开','public.opens',d.overview.public_opens,' 次'));
    node.append(main, extra);
    return node;
  }
  function features(d) {
    const node = panel('usage-features','功能排行');
    const headers = ['名次','功能',['访问设备','feature.devices'],['访问率','feature.rate'],
      ['来访次数','feature.visits'],['平均访问次数','feature.frequency'],['功能有效时长','feature.duration'],
      ['按设备平均停留','feature.average_seconds'],['功能结束占比','feature.exit_rate']];
    node.append(table(headers,d.features.map(r => {
      const name = pages[r.feature];
      return [r.rank ?? '—', name, reading(r.devices,' 台',name+'访问设备'),
        reading(r.rate,'%',name+'访问率',true,true), reading(r.visits,' 次',name+'来访次数'),
        reading(r.frequency,' 次',name+'平均访问次数',true),
        reading(d.duration.pages[r.feature].total,' 秒',name+'有效时长'),
        reading(r.average_seconds,' 秒',name+'平均停留',true), reading(d.ends.features[r.feature],'%',name+'结束占比',true)];
    }), '七项功能使用排行'));
    return node;
  }
  function retention(d) {
    const node = panel('usage-retention','主站首访设备留存');
    function retained(r) {
      const wrap = el('span',null,'usage-value');
      const state = retentionStates[r.status];
      if (r.numerator != null) {
        wrap.append(el('span',r.value == null ? '—' : numbers.format(r.value*100)+'%','usage-number'),
          el('small',r.numerator+' / '+r.denominator+' 台','usage-ratio'));
      }
      if (state) wrap.append(el('span',state,'usage-state'));
      return wrap;
    }
    const headers = ['首访北京日',['首访设备','main.cohort_origin'],...offsets.map(k => [k.toUpperCase(),'main.retention.'+k])];
    node.append(table(headers,d.retention.slice().reverse().map(row => [row.day,
      row.firsts == null ? '未采集' : row.firsts+' 台', ...offsets.map(k => retained(row.rates[k]))]), '设备首访批次'));
    return node;
  }
  function endings(d) {
    const node = panel('usage-ends','最后观测页面');
    node.append(table(['页面',['结束来访','main.ends']], Object.entries(d.ends.distribution).map(([key,m]) =>
      [pages[key],reading(m,' 次',pages[key]+'结束来访')]), '来访最后观测页面'));
    return node;
  }
  function chat(d) {
    const node = panel('usage-chat','文字聊天');
    const tiles = el('dl',null,'usage-chat-counts');
    tiles.append(metricTile('发起聊天','chat.starts',d.chat.started,' 次'),
      metricTile('完成首轮','chat.first',d.chat.first,' 次'), metricTile('完成三轮','chat.three',d.chat.three,' 次'));
    node.append(tiles);
    return node;
  }
  function posts(d,go) {
    const node = panel('usage-posts','单帖阅读与真实互动');
    const headers = ['原帖编号',...originLabels.map((text,i) => [text,'feed.read.'+origins[i]]),
      ['真实点赞','feed.likes'],['真实评论','feed.comments']];
    const data = d.posts;
    node.append(table(headers,data.rows.map(post => [String(post.post_id),
      ...origins.map((key,i) => value(post[key].devices+' 台 / '+post[key].visits+' 次',data.coverage[key],originLabels[i]+'阅读')),
      value(String(post.likes),data.coverage.likes,'真实点赞'),value(String(post.comments),data.coverage.comments,'真实评论')
    ]), '按原帖与入口查看阅读'));
    if (!data.rows.length) node.append(el('p','当前周期没有已发布原帖','usage-empty'));
    const pager = pagination(data,'单帖',go);
    if (pager) node.append(pager);
    return node;
  }
  function devices(d, days, isOpen, go) {
    const node = el('details',null,'usage-panel usage-devices');
    node.id = 'usage-devices';
    node.open = isOpen;
    const summary = el('summary');
    const heading = el('h2','按设备查看时长');
    const state = d.overview.devices.coverage.status;
    summary.append(heading,el('span',state === 'uncollected' ? '未采集' : d.devices.total+' 台','usage-device-count'));
    node.append(summary);
    const list = el('ul', null, 'usage-device-list');
    for (const id of d.devices.rows) {
      list.append(el('li',button(id,() => VisitorAnalytics.showDevice(id,d.last,days),'usage-device-link')));
    }
    node.append(list);
    if (!list.childElementCount) node.append(el('p',state === 'uncollected' ? '所选周期未采集' : '当前周期没有访问设备','usage-empty'));
    const pager = pagination(d.devices,'设备',go);
    if (pager) node.append(pager);
    return node;
  }

  function mount(root) {
    root.classList.add('usage-report');
    const url = new URL(location.href);
    let days = [1,7,30].includes(Number(url.searchParams.get('days'))) ? Number(url.searchParams.get('days')) : 7;
    let day = url.searchParams.get('day') || '';
    let postPage = 1, devicePage = 1, version = 0, rendered = false;
    const toolbar = el('div',null,'report-toolbar usage-toolbar');
    const periods = el('div',null,'usage-periods');
    periods.setAttribute('role','group');
    periods.setAttribute('aria-label','统计周期');
    const date = el('input');
    date.type = 'date';
    date.value = day;
    day = date.value;
    date.setAttribute('aria-label','统计截止日期');
    const labelDate = el('label','截止日期');
    labelDate.append(date);
    const stamp = el('p',null,'usage-stamp');
    const feedback = el('div',null,'usage-feedback');
    feedback.setAttribute('role','status');
    const content = el('div',null,'usage-content');

    const today = () => clock.format(new Date()).slice(0,10);
    date.max = today();
    function period(n) {
      days = n;
      postPage = devicePage = 1;
      void load();
    }
    for (const [n,text] of [[1,'今天'],[7,'近 7 天'],[30,'近 30 天']]) {
      const control = button(text,() => {
        if (n === 1) { day = ''; date.value = ''; }
        period(n);
      }, 'usage-period');
      control.dataset.days = String(n);
      periods.append(control);
    }
    date.addEventListener('change',() => { day = date.value; period(days); });
    toolbar.append(periods,labelDate,stamp);
    const directory = el('nav',null,'usage-directory');
    directory.setAttribute('aria-label','报表内导航');
    for (const [id,text] of [['usage-overview','总览'],['usage-features','功能排行'],['usage-retention','留存与末页'],
                             ['usage-chat','聊天与阅读'],['usage-devices','设备明细']]) {
      const link = el('a',text);
      link.href = '#'+id;
      if (id === 'usage-devices') link.addEventListener('click',openDeviceList);
      directory.append(link);
    }
    function openDeviceList() {
      const target = document.getElementById('usage-devices');
      if (target) target.open = true;
    }
    window.addEventListener('hashchange',() => { if (location.hash === '#usage-devices') openDeviceList(); });
    root.append(toolbar,directory,feedback,content);
    async function load() {
      const seq = ++version;
      for (const b of periods.children) {
        const active = Number(b.dataset.days) === days && (days !== 1 || !day || day === today());
        b.setAttribute('aria-pressed',String(active));
      }
      const args = new URLSearchParams({days,post_page:postPage,device_page:devicePage});
      if (day) args.set('day',day);
      content.setAttribute('aria-busy','true');
      feedback.textContent = '查询中…';
      let response;
      try { response = await adminRequest('GET','/api/admin/stats/usage?'+args); } catch {}
      if (seq !== version) return;
      content.setAttribute('aria-busy','false');
      if (!response || response.code !== 0) {
        feedback.replaceChildren(el('span','统计读取失败'),button('重试',load));
        if (rendered) feedback.append(el('span','下方保留上次查询结果'));
        return;
      }
      feedback.replaceChildren();
      const d = response.data;
      const initial = !rendered;
      const devicesOpen = content.querySelector('#usage-devices')?.open || (initial && location.hash === '#usage-devices');
      setDataReportFilters({days:String(days),day});
      date.value = d.last;
      stamp.replaceChildren(el('strong',d.first === d.last ? d.last : d.first+' 至 '+d.last),
        el('span','北京时间截至 '+clock.format(new Date(d.as_of))));
      const retentionGroup = el('div',null,'usage-retention-group');
      retentionGroup.append(retention(d),endings(d));
      const focused = document.activeElement;
      const pagerPanel = focused?.closest('.usage-pagination')?.parentElement.id;
      content.replaceChildren(overview(d),features(d),retentionGroup,chat(d),
        posts(d,n => { postPage = n; void load(); }),
        devices(d,days,devicesOpen,n => { devicePage = n; void load(); }));
      rendered = true;
      if (pagerPanel) {
        const controls = [...document.getElementById(pagerPanel).querySelectorAll('.usage-pagination button:enabled')];
        const nextFocus = controls.find(b => b.textContent === focused.textContent) || controls[0];
        nextFocus?.focus({preventScroll:true});
      }
      if (initial && [...directory.children].some(link => link.hash === location.hash)) {
        document.getElementById(location.hash.slice(1))?.scrollIntoView();
      }
    }
    void load();
  }
  return {mount};
})();
