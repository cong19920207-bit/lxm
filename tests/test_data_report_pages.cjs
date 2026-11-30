// Open the served admin files. All API reads and Excel test responses stay in the fixture.
const {launch, tokens, assert} = require('./daily_star_browser.cjs');
const fixture = process.env.STAR_SHELL_URL;
const origin = process.env.REPORT_STATIC_ORIGIN || fixture;
const pages = [
  ['主站使用统计','usage','usage'], ['用户报表','user','user'],
  ['对话报表','conversation','conversation'], ['功能使用','feature','feature'], ['AI 性能','ai','ai_performance']
];
const root = '/admin/pages/';
const routePath = slug => root+'report-'+slug+'.html';
const counts = {date:'2026-11-23',new_users:4,active_users:6,conversation_rounds:11,agent_sent:5,agent_opened:3,reply_rate:20,deviation_rate:0.5};
const summary = {retention:{next_day_retention:50,day7_retention:25},conversation:{total_conversation_rounds:18},
  ai_performance:{llm_avg_response_ms:345,llm_success_rate:98}};

async function session(browser, role, mobile = false) {
  const page = await browser.newPage({viewport: mobile ? {width:390,height:844} : {width:1440,height:960}, hasTouch:mobile});
  page.setDefaultTimeout(7500);
  if (role) await page.addInitScript(value => {
    sessionStorage.setItem('admin_token','report-ui-fixture');
    sessionStorage.setItem('admin_role',value);
  },role);
  const calls = [], errors = [];
  page.on('pageerror', error => errors.push(error.message));
  if (process.env.REPORT_ECHARTS_ASSET) {
    await page.route('https://cdnjs.cloudflare.com/**/echarts.min.js',
      route => route.fulfill({path:process.env.REPORT_ECHARTS_ASSET,contentType:'application/javascript'}));
  }
  await page.route('**/api/**',async route => {
    const url = new URL(route.request().url()), path = url.pathname;
    calls.push({path, params:url.searchParams, method:route.request().method()});
    const ok = data => route.fulfill({json:{code:0,data}});
    switch (path) {
      case '/api/admin/stats/usage': {
        const result = await page.request.get(fixture+path+url.search,{headers:{Authorization:'Bearer '+tokens().observer}});
        return route.fulfill({response:result});
      }
      case '/api/admin/stats/dashboard': return ok(summary);
      case '/api/admin/users': return ok({total:42});
      case '/api/admin/stats/report': return ok({list:[counts],extra:{level_distribution:[{name:'朋友',level:2,count:8}],emotion_distribution:[{emotion:'高兴',count:3}]}});
      case '/api/admin/stats/report/export': return route.fulfill({contentType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',body:'download fixture'});
      case '/api/admin/stats/visitors': return ok({day:'2026-11-23',total:0,list:[],summary:{},page:1,page_size:20});
      default: return route.fulfill({status:404});
    }
  });
  return {page,calls,errors};
}

async function mainReport(browser) {
  const {page,calls,errors} = await session(browser,'observer',true);
  await page.goto(origin+root+'data-report.html?tab=usage&days=30&day=2026-11-29');
  await page.locator('#usage-features tbody tr').first().waitFor();
  assert.equal(new URL(page.url()).pathname,routePath('usage'));
  assert.deepEqual(calls.map(c=>c.path),['/api/admin/stats/usage']);
  assert.equal(await page.locator('.usage-kpis dt').count(),4);
  assert.equal(await page.locator('#usage-features tbody tr').count(),7);
  assert.equal(await page.locator('#usage-devices').evaluate(el=>el.open),false);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  assert.equal(await page.locator('#usage-features .usage-scroll').evaluate(el=>el.scrollWidth>el.clientWidth),true);
  const badge=page.getByRole('button',{name:/部分周期，查看实际采集时段/}).first();
  await badge.tap();
  const dialog=page.getByRole('dialog',{name:/的采集时段/});
  const interval=await dialog.locator('li').first().innerText();
  assert.match(interval,/\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} 至 \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}/);
  await page.keyboard.press('Escape');
  assert.equal(await badge.evaluate(el=>el===document.activeElement),true);
  await page.getByRole('link',{name:'设备明细'}).tap();
  const devices = page.locator('#usage-devices');
  const first = await devices.locator('.usage-device-link').first().innerText();
  await devices.getByRole('button',{name:'下一页'}).tap();
  await devices.getByRole('button',{name:'上一页'}).waitFor();
  await page.waitForFunction(id=>document.querySelector('.usage-device-link')?.textContent!==id,first);
  assert.equal(await devices.evaluate(el=>el.open),true);
  assert.equal(await page.getByLabel('统计截止日期').inputValue(),'2026-11-29');
  await page.reload();
  await devices.locator('.usage-device-link').first().waitFor();
  assert.equal(await devices.evaluate(el=>el.open),true);
  assert.equal(await page.locator('[data-days="30"]').getAttribute('aria-pressed'),'true');
  await page.locator('.report-site-nav > summary').tap();
  assert.deepEqual(await page.locator('.report-menu a').allTextContents(),pages.map(p=>p[0]));
  const icons = await page.locator('.report-menu a').evaluateAll(links=>links.map(link=>{
    const icon=link.firstElementChild;
    const rect=icon.getBoundingClientRect();
    return {symbol:icon.dataset.icon, hidden:icon.getAttribute('aria-hidden'),
      drawn:getComputedStyle(icon,'::before').content.includes(icon.dataset.icon) && rect.width>0 && rect.height>0};
  }));
  assert.equal(new Set(icons.map(icon=>icon.symbol)).size,5);
  assert(icons.every(icon=>icon.drawn && icon.hidden==='true'));
  const otherMenu=await page.locator('.sidebar').evaluate(sidebar=>Array.from(sidebar.querySelectorAll('.menu-item,.menu-group-title,[data-icon]'))
    .filter(el=>!el.closest('.report-menu')).map(el=>el.textContent+(el.dataset.icon || '')).join(' '));
  for(const icon of icons)assert(!otherMenu.includes(icon.symbol));
  await page.getByRole('link',{name:'用户报表',exact:true}).tap();
  await page.getByRole('heading',{name:'用户报表',exact:true}).waitFor();
  await page.locator('.report-site-nav > summary').tap();
  const resume = new URL(await page.getByRole('link',{name:'主站使用统计',exact:true}).getAttribute('href'),origin);
  assert.equal(resume.searchParams.get('days'),'30');
  assert.equal(resume.searchParams.get('day'),'2026-11-29');
  await page.goBack();
  await devices.locator('.usage-device-link').first().waitFor();
  assert.equal(await page.getByLabel('统计截止日期').inputValue(),'2026-11-29');
  assert.deepEqual(errors,[]);
  await page.context().close();
}

async function dateRangeReports(browser) {
  const {page,calls,errors} = await session(browser,'ops_admin');
  const start='2026-11-21', end='2026-11-24';
  await page.goto(origin+root+'data-report.html?tab=user');
  await page.locator('#ur-total-reg').getByText('42').waitFor();
  await page.getByLabel('开始日期').fill(start);
  await page.getByLabel('结束日期').fill(end);
  const query = page.waitForResponse(r=>new URL(r.url()).pathname==='/api/admin/stats/report');
  await page.getByRole('button',{name:'查询'}).click();
  await query;
  for (const [title,slug,type] of pages.slice(1)) {
    calls.length = 0;
    if (type==='user') await page.reload();
    else await page.getByRole('link',{name:title,exact:true}).click();
    await page.getByRole('heading',{name:title,exact:true}).waitFor();
    await page.locator('.chart-block canvas').first().waitFor();
    const url = new URL(page.url());
    assert.equal(url.pathname,routePath(slug));
    assert.equal(url.searchParams.get('start_date'),start);
    assert.equal(url.searchParams.get('end_date'),end);
    assert.equal(await page.locator('.report-menu [aria-current=page]').innerText(),title);
    assert.equal(await page.getByLabel('开始日期').inputValue(),start);
    const read = calls.filter(c=>c.path==='/api/admin/stats/report');
    assert.equal(read.length,1);
    assert.equal(read[0].params.get('report_type'),type);
    const expected = ['/api/admin/stats/report'];
    if (type!=='feature') expected.push('/api/admin/stats/dashboard');
    if (type==='user') expected.push('/api/admin/users');
    assert.deepEqual(calls.map(c=>c.path).sort(),expected.sort());
    // Verify the actual ECharts instance, including the series fed by the new page.
    const series = await page.locator('.chart-block').first().evaluate(el=>window.echarts.getInstanceByDom(el).getOption().series[0].data);
    assert.deepEqual(series,[{user:4,conversation:11,feature:5,ai_performance:0.5}[type]]);
    if (type==='feature') assert.deepEqual(await page.locator('#feature-tbody td').allTextContents(),[counts.date,'5','3','20%']);
    const download = page.waitForEvent('download');
    await page.getByRole('button',{name:'导出 Excel'}).click();
    assert.equal((await download).suggestedFilename(),'export.xlsx');
    const exported=calls.at(-1);
    assert.equal(exported.path,'/api/admin/stats/report/export');
    assert.equal(exported.method,'POST');
    assert.deepEqual(Object.fromEntries(exported.params),{report_type:type,start_date:start,end_date:end});
  }
  await page.getByRole('link',{name:'主站使用统计',exact:true}).click();
  await page.locator('#usage-features').waitFor();
  const returnLink = page.getByRole('link',{name:'用户报表',exact:true});
  assert.equal(new URL(await returnLink.getAttribute('href'),origin).searchParams.get('start_date'),start);
  await returnLink.click();
  await page.getByRole('heading',{name:'用户报表',exact:true}).waitFor();
  await page.locator('#ur-period-new').getByText('4',{exact:true}).waitFor();
  assert.equal(await page.getByLabel('开始日期').inputValue(),start);
  assert.equal(await page.getByLabel('结束日期').inputValue(),end);
  assert.deepEqual(errors,[]);
  await page.context().close();
}

async function access(browser) {
  for (const role of ['observer','super_admin','tech_ops','ai_trainer',null]) {
    const {page,calls} = await session(browser,role);
    for (const [name,slug] of pages) {
      await page.goto(origin+routePath(slug));
      if (!role || role==='tech_ops' || role==='ai_trainer') {
        await page.waitForURL(role?'**/error.html?type=403':'**/login.html');
        assert.equal(calls.length,0);
      } else {
        await page.getByRole('heading',{name,exact:true}).waitFor();
        const visible = role==='super_admin' && slug!=='usage';
        assert.equal(await page.getByRole('button',{name:'导出 Excel'}).count(),visible?1:0);
      }
    }
    if (role==='observer') {
      const read = page.waitForRequest(r=>new URL(r.url()).pathname==='/api/admin/stats/visitors');
      await page.goto(origin+root+'data-report.html?tab=visitors&day=2026-11-23');
      await page.waitForURL('**/visitor-devices.html?day=2026-11-23');
      assert.equal(new URL((await read).url()).searchParams.get('day'),'2026-11-23');
      assert.equal(await page.locator('.report-menu').evaluate(el=>el.open),false);
      await page.locator('.report-menu summary').click();
      await page.getByRole('link',{name:'主站使用统计',exact:true}).click();
      await page.getByRole('heading',{name:'主站使用统计',exact:true}).waitFor();
    }
    await page.context().close();
  }
}

(async()=>{
  const browser=await launch();
  try {
    await mainReport(browser);
    await dateRangeReports(browser);
    await access(browser);
    console.log('5 independent report pages, native charts, range sharing, exports, five roles and anonymous, mobile details and old links passed');
  } finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exitCode=1;});
