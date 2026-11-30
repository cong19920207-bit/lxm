/* Date-range reports share charts, guarded reads and the existing Excel export. */
window.LegacyReport = (() => {
  function mount(root, type) {
    const charts = new Map();
    let dashData = null, latestQuery = 0, lastResult = null;
    const filters = root.querySelector('.report-filters');
    const startDate = filters.elements.start_date, endDate = filters.elements.end_date;
    const message = root.querySelector('.report-status');
    const formatDay = new Intl.DateTimeFormat('sv-SE', {timeZone:'Asia/Shanghai',dateStyle:'short'});
    const today = formatDay.format(new Date());
    const monthStart = new Date(today+'T12:00:00Z');
    monthStart.setUTCDate(monthStart.getUTCDate()-29);
    const initial = new URL(location.href);
    startDate.value = initial.searchParams.get('start_date') || formatDay.format(monthStart);
    endDate.value = initial.searchParams.get('end_date') || today;

    function range() {
      if (!filters.reportValidity()) return null;
      const span = endDate.valueAsNumber - startDate.valueAsNumber;
      if (span < 0 || span > 90 * 86400000) {
        showToast(span < 0 ? '结束日期不能早于开始日期' : '时间范围最大90天','warning');
        return null;
      }
      return new URLSearchParams({report_type:type,start_date:startDate.value,end_date:endDate.value});
    }
    function getChart(id) {
      const element = document.getElementById(id);
      if (!element || !window.echarts) return null;
      if (!charts.has(id)) charts.set(id, window.echarts.init(element));
      return charts.get(id);
    }
    function fmtDash(v) {
      if (v === null || v === undefined) return '—';
      return String(v);
    }

    function fmtPercent(v) {
      if (v === null || v === undefined) return '—';
      return typeof v === 'number' ? v.toFixed(1) + '%' : fmtDash(v);
    }

    function applyDashboardCards() {
      if (!dashData) return;
      var r = dashData.retention || {};
      var c = dashData.conversation || {};
      var ai = dashData.ai_performance || {};

      var el;

      el = document.getElementById('ur-ret-1d');
      if (el) el.textContent = fmtPercent(r.next_day_retention);
      el = document.getElementById('ur-ret-7d');
      if (el) el.textContent = fmtPercent(r.day7_retention);

      el = document.getElementById('cr-total-rounds');
      if (el) el.textContent = fmtDash(c.total_conversation_rounds);
      el = document.getElementById('cr-avg-today');
      if (el) {
        el.textContent = c.avg_rounds_today === null || c.avg_rounds_today === undefined
          ? '—'
          : String(c.avg_rounds_today);
      }

      el = document.getElementById('ai-llm-ms');
      if (el) {
        if (ai.llm_avg_response_ms === null || ai.llm_avg_response_ms === undefined) {
          el.textContent = '—';
        } else {
          el.textContent = String(ai.llm_avg_response_ms) + ' ms';
        }
      }
      el = document.getElementById('ai-llm-ok');
      if (el) el.textContent = fmtPercent(ai.llm_success_rate);
      el = document.getElementById('ai-persona');
      if (el) el.textContent = fmtPercent(ai.persona_deviation_rate);
      el = document.getElementById('ai-block');
      if (el) el.textContent = fmtPercent(ai.content_block_rate);
    }

    function setTotalRegUsers(n) {
      var el = document.getElementById('ur-total-reg');
      if (el) el.textContent = n === null || n === undefined ? '—' : String(n);
    }

    async function loadDashboard() {
      var res = await adminRequest('GET', '/api/admin/stats/dashboard');
      if (res && res.code === 0) {
        dashData = res.data || {};
        applyDashboardCards();
      }
    }

    async function loadTotalUsers() {
      var res = await adminRequest('GET', '/api/admin/users?page=1&page_size=1');
      if (res && res.code === 0 && res.data) {
        setTotalRegUsers(res.data.total);
      } else {
        setTotalRegUsers(null);
      }
    }

    function renderUserCharts(list, levelDist) {
      var dates = list.map(function (x) { return x.date; });
      var newUsers = list.map(function (x) { return x.new_users || 0; });
      var activeUsers = list.map(function (x) { return x.active_users || 0; });

      var line = getChart('chart-user-line');
      if (line) {
        line.setOption({
          tooltip: { trigger: 'axis' },
          legend: { bottom: 0, data: ['新增用户', '活跃账号'] },
          grid: { left: 48, right: 24, top: 24, bottom: 48 },
          xAxis: { type: 'category', data: dates, boundaryGap: false },
          yAxis: { type: 'value', minInterval: 1 },
          series: [
            { name: '新增用户', type: 'line', smooth: true, data: newUsers, itemStyle: { color: '#1890ff' }, lineStyle: { color: '#1890ff' } },
            { name: '活跃账号', type: 'line', smooth: true, data: activeUsers, itemStyle: { color: '#52c41a' }, lineStyle: { color: '#52c41a' } }
          ]
        }, true);
      }

      var pieData = (levelDist || []).map(function (row) {
        return {
          name: row.name + '(' + row.level + '级)',
          value: row.count || 0
        };
      });

      var pie = getChart('chart-user-pie');
      if (pie) {
        pie.setOption({
          tooltip: { trigger: 'item' },
          legend: { bottom: 0, type: 'scroll' },
          series: [{
            type: 'pie',
            radius: ['40%', '70%'],
            data: pieData.length ? pieData : [{ name: '暂无', value: 0 }]
          }]
        }, true);
      }

      var sumNew = list.reduce(function (a, x) { return a + (x.new_users || 0); }, 0);
      var el = document.getElementById('ur-period-new');
      if (el) el.textContent = String(sumNew);
    }

    function renderConvCharts(list, emotionDist) {
      var dates = list.map(function (x) { return x.date; });
      var rounds = list.map(function (x) { return x.conversation_rounds || 0; });

      var line = getChart('chart-conv-line');
      if (line) {
        line.setOption({
          tooltip: { trigger: 'axis' },
          legend: { bottom: 0, data: ['对话轮次'] },
          grid: { left: 48, right: 24, top: 24, bottom: 40 },
          xAxis: { type: 'category', data: dates, boundaryGap: false },
          yAxis: { type: 'value', minInterval: 1 },
          series: [{
            name: '对话轮次',
            type: 'line',
            smooth: true,
            data: rounds,
            itemStyle: { color: '#1890ff' },
            lineStyle: { color: '#1890ff' }
          }]
        }, true);
      }

      var pieData = (emotionDist || []).map(function (row) {
        var label = row.emotion ? String(row.emotion) : '未标注';
        return { name: label, value: row.count || 0 };
      });

      var pie = getChart('chart-conv-pie');
      if (pie) {
        pie.setOption({
          tooltip: { trigger: 'item', formatter: '{b}: {c} ({d}%)' },
          legend: { bottom: 0, type: 'scroll' },
          series: [{
            type: 'pie',
            radius: ['40%', '70%'],
            data: pieData.length ? pieData : [{ name: '暂无', value: 0 }]
          }]
        }, true);
      }

      var sumR = list.reduce(function (a, x) { return a + (x.conversation_rounds || 0); }, 0);
      var el = document.getElementById('cr-period-rounds');
      if (el) el.textContent = String(sumR);
    }

    function renderFeatureTableAndChart(list) {
      var tbody = document.getElementById('feature-tbody');
      if (!tbody) return;

      if (!list.length) {
        tbody.innerHTML =
          '<tr><td colspan="4" class="text-center text-disabled" style="padding:48px 0">暂无数据</td></tr>';
      } else {
        tbody.replaceChildren();
        for (const row of list) {
          const tr = tbody.insertRow();
          const reply = row.reply_rate == null ? '—' : row.reply_rate + '%';
          for (const field of [row.date, row.agent_sent, row.agent_opened, reply]) {
            tr.insertCell().textContent = fmtDash(field);
          }
        }
      }

      var dates = list.map(function (x) { return x.date; });
      var sent = list.map(function (x) { return x.agent_sent || 0; });
      var opened = list.map(function (x) { return x.agent_opened || 0; });

      var line = getChart('chart-feature-line');
      if (line) {
        line.setOption({
          tooltip: { trigger: 'axis' },
          legend: { bottom: 0, data: ['发送数', '打开数'] },
          grid: { left: 48, right: 24, top: 24, bottom: 48 },
          xAxis: { type: 'category', data: dates, boundaryGap: false },
          yAxis: { type: 'value', minInterval: 1 },
          series: [
            { name: '发送数', type: 'line', smooth: true, data: sent, itemStyle: { color: '#1890ff' }, lineStyle: { color: '#1890ff' } },
            { name: '打开数', type: 'line', smooth: true, data: opened, itemStyle: { color: '#52c41a' }, lineStyle: { color: '#52c41a' } }
          ]
        }, true);
      }
    }

    function renderAiChart(list) {
      var dates = list.map(function (x) { return x.date; });
      var rates = list.map(function (x) {
        var v = x.deviation_rate;
        return v === null || v === undefined ? 0 : v;
      });

      var line = getChart('chart-ai-line');
      if (line) {
        line.setOption({
          tooltip: {
            trigger: 'axis',
            formatter: function (p) {
              var x = p[0];
              return x.name + ': ' + x.value + '%';
            }
          },
          grid: { left: 48, right: 24, top: 24, bottom: 32 },
          xAxis: { type: 'category', data: dates, boundaryGap: false },
          yAxis: { type: 'value', min: 0 },
          series: [{
            type: 'line',
            smooth: true,
            data: rates,
            itemStyle: { color: '#fa8c16' },
            lineStyle: { color: '#fa8c16' }
          }]
        }, true);
      }
    }

    function render(result) {
      const list = result.list || [], extra = result.extra || {};
      switch (type) {
        case 'user': renderUserCharts(list, extra.level_distribution); break;
        case 'conversation': renderConvCharts(list, extra.emotion_distribution); break;
        case 'feature': renderFeatureTableAndChart(list); break;
        case 'ai_performance': renderAiChart(list); break;
      }
    }
    async function query() {
      const args = range();
      if (!args) return;
      const request = ++latestQuery;
      setDataReportFilters({start_date:startDate.value,end_date:endDate.value});
      args.set('page','1');
      args.set('page_size','100');
      message.textContent = '查询中…';
      const response = await adminRequest('GET','/api/admin/stats/report?'+args);
      if (request !== latestQuery) return;
      if (!response || response.code !== 0) {
        message.textContent = lastResult ? '查询失败，当前显示上次结果' : '查询失败，请重新查询';
        return;
      }
      message.textContent = '';
      lastResult = response.data || {};
      render(lastResult);
    }

    filters.addEventListener('submit', event => { event.preventDefault(); void query(); });
    const exportButton = filters.querySelector('[data-write-action]');
    if (isObserver()) exportButton.hidden = true;
    exportButton.addEventListener('click', () => {
      if (isObserver()) return;
      const args = range();
      if (args) adminRequest('POST','/api/admin/stats/report/export?'+args);
    });
    const library = document.createElement('script');
    library.src = 'https://cdnjs.cloudflare.com/ajax/libs/echarts/5.4.3/echarts.min.js';
    library.onload = () => { if (lastResult) render(lastResult); };
    library.onerror = () => {
      for (const chart of root.querySelectorAll('.chart-block')) chart.textContent = '图表组件暂时无法加载';
    };
    document.head.append(library);
    window.addEventListener('resize', () => charts.forEach(chart => chart.resize()));
    if (type !== 'feature') void loadDashboard();
    if (type === 'user') void loadTotalUsers();
    void query();
  }
  return {mount};
})();
