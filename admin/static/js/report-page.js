function setDataReportFilters(values) {
  const current = new URL(location.href);
  for (const [key,value] of Object.entries(values)) {
    if (value) current.searchParams.set(key,value);
    else current.searchParams.delete(key);
  }
  history.replaceState(null,'',current);
  const filters = new URLSearchParams();
  for (const key of ['days','day','start_date','end_date']) {
    if (current.searchParams.has(key)) filters.set(key,current.searchParams.get(key));
  }
  for (const link of document.querySelectorAll('.report-menu a')) {
    const target = new URL(link.href);
    target.search = filters.toString();
    link.href = target.href;
  }
}

(() => {
  if (!checkAdminLogin()) return;
  const role = getAdminRole();
  if (role !== 'super_admin' && role !== 'ops_admin' && role !== 'observer') {
    location.replace('/admin/pages/error.html?type=403');
    return;
  }
  const type = document.body.dataset.report;
  const root = document.getElementById('report-content');
  const sidebar = document.createElement('details');
  sidebar.className = 'report-site-nav';
  sidebar.innerHTML = '<summary>后台导航</summary>' + renderSidebar('report-' + type);
  const compact = matchMedia('(max-width: 800px)');
  sidebar.open = !compact.matches;
  compact.addEventListener('change', event => { sidebar.open = !event.matches; });
  root.before(sidebar);
  root.insertAdjacentHTML('beforebegin', renderHeader(DATA_REPORT_PAGES[type].label, 'report-title'));
  const title = document.getElementById('report-title');
  const group = document.createElement('span');
  group.className = 'report-breadcrumb';
  group.setAttribute('aria-hidden','true');
  group.textContent = '数据报表';
  title.prepend(group);
  root.hidden = false;
  if (type === 'usage') UsageReport.mount(root);
  else LegacyReport.mount(root, type);
})();
