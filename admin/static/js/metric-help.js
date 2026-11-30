/* One accessible help dialog for read-only metrics across the existing admin reports. */
(() => {
  const help = {
    'main.devices':'所选北京周期内实际到达主站可见页面的不同浏览器访客编号，每个编号计一台。',
    'main.business_devices':'把到过七项主站业务功能的访客编号合并去重，每台设备在周期内计一次。',
    'main.business_rate':'分子为到过任一业务功能的设备并集，分母为同一覆盖时段实际到达主站的设备数。',
    'main.unidentified':'主站打开成功收件但缺少浏览器访客编号时，每个原始打开计一次。设备和设备来访依赖可识别编号。',
    'public.opens':'独立公开朋友圈入口在所选周期内成功收件的原始打开次数，按打开事件去重。',
    'feature.devices':'所选周期实际到达该主站功能的浏览器设备数，功能内各子页共用一个设备集合。',
    'feature.visits':'到过该功能的不同来访会话数。刷新、子页切换和重复事件使用最终来访归属去重。',
    'feature.rate':'功能访问率为该功能去重设备数除以同期主站去重设备数。两者取共同覆盖时段，完整并可比的功能按此值排序。',
    'feature.frequency':'平均访问次数为到过该功能的去重来访会话数除以该功能的去重设备数，单位为次／台。',
    'feature.average_seconds':'该功能已确认的前台有效秒数合计除以到过该功能的设备数。到过而累计零秒的设备也在分母内。',
    'feature.duration':'该功能在前台活动窗口累计的有效秒数。静态阅读可计，失焦、后台和切页结束当前区间；同号重叠时间只计一次。',
    'main.duration':'汇总主站各设备已确认的前台可见且活动窗口秒数，静态阅读可计。失焦或后台暂停，切页结算，同号重叠区间去重。',
    'main.average_seconds':'主站前台有效秒数除以同期主站访问设备数，单位为秒／台。分子分母使用同一覆盖时段。',
    'device.duration':'这台设备在所选北京周期的主站及各功能前台活动秒数。失焦、后台暂停，切页结算。有效零秒保留。',
    'main.ends':'按最终来访归属查最后观测页面。首页、登录、设置与未知单列，每个来访在分布中至多计一次。',
    'feature.exit_rate':'最后观测页面属于该功能的来访数除以到过该功能的来访数，两个集合均按最终来访去重。',
    'main.cohort_origin':'本次设备档案首次实际到达主站的北京日为 D0。首次仅访问独立公开朋友圈不入组，连续 90 天无访问后重新建档。',
    'chat.starts':'所选周期主动发起文字聊天且服务端接受发言的主站 H5 去重来访数。来访间各自判断，跨来访合并时两个发言来访都进入发起分母。',
    'chat.first':'一个发起来访至少完成一轮计一次。成功回复的多个气泡、未读或重放属于同一轮，合并轮只归触发最终成功回复的发言来访。',
    'chat.three':'同一发起来访至少完成三轮才计一次。按成功轮去重，合并轮只归触发最终成功回复的发言来访。两次来访各两轮显示发起 2、首轮 2、三轮 0。',
    'feed.likes':'按原帖统计所选北京周期内创建且查询时仍有效的真实点赞记录。撤赞后排除，展示基数和放大倍率不参与。',
    'feed.comments':'按原帖统计北京周期内创建且查询时可见的真实评论。隐藏后排除，恢复后重查原周期会增加。展示基数和倍率不参与。',
    'star.today_rate':'分母为到达带今日摘要区域的首页或今日详情的去重设备，含失败和空态。分子为其中实际看到至少一行正式或可用备用正文的设备，两个位置合并去重。',
    'star.public_message':'真实公共星座寄语至少一行进入前台可见区域的去重设备数。公共展示与个人寄语展示分别计量。',
    'star.personal_message':'“小梦写给你”的真实私人寄语正文至少一行进入前台可见区域的设备数，按浏览器编号去重。生成任务和屏幕下方内容另有口径。',
    'star.select_page':'真正到达前台选座页面的去重设备数。',
    'star.guest_pick':'游客明确选中并成功写入本次浏览选座状态的操作次数，按原始事件去重。',
    'star.saved_sign':'登录账号成功保存星座的业务回执次数，含登录后沿用游客选择；同一回执重投去重。',
    'star.skip':'明确点击跳过或暂不采用的原始操作次数。返回和直接离开不产生跳过事件。',
    'star.public_history':'实际看到公共星语历史列表的去重设备数，含有效空列表。',
    'star.public_record':'公共历史具体记录的有效正文至少一行进入前台的去重设备数。',
    'star.tarot_history':'实际看到自己塔罗历史列表的去重设备数，含有效空列表。',
    'star.tarot_record':'具体塔罗历史记录的一行有效解读正文进入前台的去重设备数。',
    'star.first_draw':'按北京业务日统计服务端首次成功抽牌的回执次数，每个账号当日最多一次。参与率另要求有合格到访。',
    'star.interpretation':'首抽后实际看到一行解读正文的去重设备数，须有收件及可见内容。',
    'star.reopen':'有当日结果后主动再次打开并看到解读的原始操作次数。首页自动查询和刷新不计入主动回看。',
    'star.draw_rate':'各北京日只取总开关、塔罗开关和可用牌组均开放时到访星语的登录账号。分子为其中当日首次成功抽牌的账号；多日累计分子除以累计分母，单位为账号日。全段已证关闭才显示已暂停。开放无人为 —，有人无人成功为 0%，证据缺段标实际覆盖。',
    'star.wishes':'实际进入心愿簿列表的去重设备数。',
    'star.wish':'成功打开一条心愿详情的去重设备数。失败、列表预取和固定祝福不产生详情展示。',
    'star.device_return':'起始北京日实际到过任一星语页面的所有可识别设备，包括游客。以同一浏览器访客编号匹配目标 D1 或 D7 的到访，回访数除以起始设备数。',
    'star.account_return':'起始北京日以受信登录身份实际到访星语的去重账号为分母。D1 或 D7 换设备而使用同一账号也可匹配；无号登录仍可计账号。',
    'star.content':'选定一个北京业务日，逐一核对 12 星座。正式、可用备用、不可用三类互斥，撤回内容按不可用处理。',
    'star.generation':'该北京业务日生产成功的个人寄语任务数除以已触发的个人生产任务数，显式运营试跑单列。任务成功与用户看到正文分别统计。',
    'star.generation.failed':'所选业务日终态为失败的个人生产任务数，按任务编号统计。',
    'star.generation.fallback':'所选业务日记录采用降级路径的个人生产任务数，按任务编号统计。',
    'star.model_usage':'按实际模型请求逐次汇总。公共生产、个人生产和显式试跑分开，同一任务重试会增加请求数。',
    'star.model_input':'汇总此用途各次实际请求的输入 Token。任一必要用量缺失则标缺失。',
    'star.model_output':'汇总此用途各次实际请求的输出 Token。任一必要用量缺失则标缺失。',
    'star.model_missing':'输入或输出用量缺失的实际请求次数。',
    'star.model_cost':'按各次实际请求的计价回执累加，包括命中缓存、未命中和输出。缺少可靠计价显示 —。',
    'star.wish_stock':'按查询时点读取真实心愿状态。期待中、已实现、归档分别统计，删除后从存量排除，历史创建量保留。',
    'old.active_users':'原看板按当日发过消息的不同账号去重，单位为账号。',
    'old.retention_1d':'以对应北京注册日的账号为分母，注册后第 1 个自然日有登录记录的同一账号为分子。',
    'old.retention_7d':'以对应北京注册日的账号为分母，注册后第 7 个自然日有登录记录的同一账号为分子。',
    'old.visitors':'旧看板按所选北京日合计主站与独立公开朋友圈，按可识别浏览器编号去重。',
    'old.visits':'旧看板当日两入口的最终来访次数。可识别设备跨入口沿用来访规则，达到 30 分钟空闲后再次打开或返回另起一次。',
    'old.opens':'旧看板当日两入口的原始打开次数，含无号打开，重投按原事件编号去重。',
    'old.star_login':'旧单日口径为到访星语的登录账号数除以当日两入口可识别的全部登录账号数。',
    'old.star_guests':'旧单日口径为星语游客设备数除以主站及独立公开朋友圈的全部游客设备数。',
    'old.guest_d1':'起始日星语游客设备中次日仍以游客到访星语的同号设备数，除以该日起始游客设备数。',
    'old.guest_d7':'起始日星语游客设备中第 7 日仍以游客到访星语的同号设备数，除以该日起始游客设备数。'
  };
  for(const d of [1,7,14,30])help['main.retention.d'+d]='本次档案首次访问主站的北京日为 D0。起始批次中第 '+d+' 个自然日再次到访主站的设备数除以该批次首访设备数。目标日前为未到期，当日为观察中。';
  for(const [k,origin] of Object.entries({main_login:'主站登录',main_guest:'主站游客',public:'独立公开朋友圈',total:'跨三个来源的全帖合计'})){
    help['feed.read.'+k]=origin+'按原帖统计，原帖卡片在前台至少 50% 连续满 3 秒才构成阅读。按发生时入口和身份归类，分别对设备编号和最终来访去重。'+
      (k==='total'?'三列在共同覆盖时段重新求并集，同号设备只计一台，隔离编号分别计入。':'同一原帖的列表和详情重复阅读沿用同一套去重规则。');
  }
  for(const [k,name] of Object.entries({create:'创建',edit:'编辑心愿',realize:'标记实现',reflect:'修改感想',undo:'撤销实现',archive:'归档',restore:'恢复',delete:'删除'})){
    help['wish.'+k+'.accounts']='所选北京周期成功'+name+'的登录账号数。同账号跨日、跨清理代次只计一人。仅有每日人数时无法还原全周期人数。';
    help['wish.'+k+'.count']='按成功发生的北京日累计'+name+'的业务操作次数，每个成功回执一次。失败、回滚、重放不增加。';
  }
  const stateText={'未采集':'当前缺少可确认的来源或可比数据。','部分周期':'仅显示实际覆盖时段，分子分母取相同区间。',
    '未到期':'目标北京日尚未开始。','观察中':'目标北京日尚未结束，数值会继续变化。','已暂停':'整个选定时段已证无法抽牌。'};
  function open(button,key) {
    const dialog=document.createElement('dialog');
    dialog.className='metric-help-dialog';dialog.setAttribute('aria-label','指标口径');
    const h=document.createElement('h3');h.textContent=button.getAttribute('aria-label').replace('的口径','');
    const p=document.createElement('p');p.textContent=help[key];
    const state=document.createElement('p');
    const header=button.closest('th');
    const owner=button.closest('[data-help-state]') || (key.startsWith('wish.') && button.closest('td')) || button.closest('tr,.stat-card,section');
    const snapshot=header?Array.from(header.closest('table').tBodies[0]?.rows || []).map(row=>row.cells[header.cellIndex]?.innerText).join(' '):
      owner?.dataset.helpState || owner?.innerText || '';
    const notes=Object.entries(stateText).filter(([k])=>snapshot.includes(k)).map(([k,v])=>k+'。'+v);
    state.textContent=(notes.length?notes.join(' '):'采集正常且无符合条件的记录时，数量显示 0。')+' 分母为零显示 —，分母大于零且分子为零显示 0%。';
    const close=document.createElement('button');close.type='button';close.textContent='关闭';close.className='btn btn-default';close.onclick=()=>dialog.close();
    dialog.append(h,p,state,close);document.body.append(dialog);
    dialog.addEventListener('close',()=>{dialog.remove();button.focus({preventScroll:true});},{once:true});
    dialog.showModal();close.focus({preventScroll:true});
  }
  function attach(node) {
    const key=node.dataset.metric;
    if(!help[key]||node.querySelector(':scope > .metric-help'))return;
    const b=document.createElement('button');b.type='button';b.className='metric-help';
    const mark=document.createElement('span');mark.setAttribute('aria-hidden','true');mark.textContent='?';
    b.append(mark);b.setAttribute('aria-haspopup','dialog');
    b.setAttribute('aria-label',node.textContent.trim()+'的口径');b.dataset.helpFor=key;
    b.onclick=event=>{event.stopPropagation();open(b,key);}; node.append(b);
  }
  function scan(root) {
    if(root.nodeType!==1)return;
    if(root.matches('[data-metric]'))attach(root);
    root.querySelectorAll('[data-metric]').forEach(attach);
  }
  const observer=new MutationObserver(records=>{for(const record of records)for(const n of record.addedNodes)scan(n);});
  function start(){scan(document.body);observer.observe(document.body,{childList:true,subtree:true});}
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',start,{once:true});else start();
})();
