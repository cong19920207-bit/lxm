# Observability Admin

> 提交范围说明：生产快照继续使用 `new_lxm_memory_long_collection`；本文 `local_test_collection` 仅代指历史本地隔离目标，不是可直接复制的部署配置。本地验收结果不代表生产验收。


- 文档 ID：`contract-observability-admin`
- 权威状态：`canonical`
- 功能范围：`observability-third-party`
- 必读依赖：`contract-shared-conventions`, `contract-shared-auth-rbac`
- 相关技术债：`TD-008`, `TD-009`, `TD-010`, `TD-011`, `TD-012`, `TD-033`

### `admin/pages/system-monitor.html`（系统监控）

- **权限**：`super_admin` / `tech_ops` / `observer`；observer 仅可读取系统状态。
- **接口**：`GET /api/admin/system/status`（**10 秒缓存**，后端 Redis key `cache:system_status`，已处理）；请求使用 `admin-api.js` 的 **`adminRequest`**，无单独封装函数。
- **响应 `data` 结构**：`cpu:{ percent, cores }`；`memory:{ percent, total_gb, used_gb }`；`disk:{ percent, total_gb, used_gb }`；`redis:{ hit_rate, used_memory, connected_clients }`；`alerts:[{ level:'warning'|'critical', message }]`.
- **展示约定**：四张指标卡为 **纯 SVG 环形进度**（`stroke-dasharray` 控制弧长，周长按 \(2\pi\times34\)）；**Redis 命中率**色阶与 CPU/内存/磁盘相反（高为好）。Redis 卡副文案按产品与需求仅展示 **「已用内存：{used_memory}」**（`connected_clients` 由接口提供但本页不展示）。
- **CPU 趋势**：ECharts 折线，内存数组最多 **60** 点，与前端 **每 10 秒** 拉取一次对齐，覆盖约 **近 10 分钟**；标题为「近10分钟 CPU 趋势」，**不写「近1小时」**。
- **告警列表**：接口无单条时间字段时，各行左侧时间为 **本次刷新时刻**；若未来扩展字段见 **`docs/tech-debt.md` [TD-010]**。
- **生命周期**：`beforeunload` 时 `clearInterval` 释放定时器；`resize` 时 `cpuChart.resize()`。

### `admin/pages/system-logs.html`（系统日志）

- **权限**：`super_admin` / `tech_ops` / `observer`；observer 可读脱敏列表，不可导出。
- **Tab**：仅 2 个（`system` / `error`），无第三方服务日志 Tab；`activeKey='system-logs'`，顶栏标题「系统日志」。
- **调用**：`GET /api/admin/system/logs`
  - `log_type` 枚举：`system` \| `error`（对应后端 `_LOG_TYPE_FILE_MAP` → `system.log` / `error.log`）。
  - 日期参数：`YYYY-MM-DD`（`type="date"` 原生值，与后端 `datetime.date` 一致）。
  - 单次查询区间：后端拒绝 `(end_date - start_date).days > 30`；前端前置校验一致。
- **导出**：`POST /api/admin/system/logs/export`（仅 Query，无 Body）；`adminRequest('POST', url)` **不传 `data`** 以走 `admin-api.js` 的 blob/xlsx 下载分支。
  - 单次导出：后端拒绝区间 `days > 7`；前端前置校验与后端一致（避免前后端口径不一）。
- **状态**：`system` / `error` 各自维护 `pageState`（含 `hasQueried`：仅在该 Tab **从未成功请求过列表**时，切换 Tab 自动触发首次 `queryLogs`；**已加载但 0 条**不重复自动请求）；`page_size=50`；分页使用 `admin-api.js` 的 **`renderPagination`**，第四参须为全局回调名字符串 **`window.systemLogsGoPage_system`**（system Tab）或 **`window.systemLogsGoPage_error`**（error Tab），**禁止**传入匿名函数（`renderPagination` 将回调拼入 `onclick`，匿名函数经 `toString` 会丢失闭包，导致翻页无效）。
- **安全**：列表中 `row.message` 经 **`escapeHtml`** 再写入 `innerHTML`；错误详情弹窗用 **`textContent`** 写入正文，防 XSS；`ERROR` 行「详情」按钮传参使用 `JSON.stringify` + `</` → `\u003c/` 及属性内 `&quot;` 转义，避免引号截断属性。

### `admin/pages/third-party.html`（第三方服务监控）

- **权限**：`super_admin` / `tech_ops` / `observer`；observer 仅读状态与非敏感配置，凭据仅显示已/未配置，不可保存或测试连接。
- **调用**：`GET /api/admin/third-party/status`（**60 秒缓存**，后端 Redis key `cache:third_party_status`，已处理）；定时 **60s** 刷新；`beforeunload` 时 `clearInterval` 防泄漏。
- **BM25卡片**：与其他服务复用`tp-card/tp-card-head/tp-row`，独立展示本地组件/编码版本、本地编码器、索引初始化、当前索引与待处理数量、回填状态/阶段及扫描进度、检查时间；窄屏改为单列。判定消费[BM25真实状态接口](api.md#bm25-runtime-status)，编码器加载成功不推定初始化或回填完成；无回填记录、总量待确认、需人工处理及状态未知分别显示。读取失败清除旧卡片中的确定状态，缺失字段不默认未初始化/已完成，不能仅凭旧版ready标志亮绿灯。编码版本与所有动态值转义显示，保留完整版本但可换行；只读「查看索引维护」链接不执行修复或回填。BM25状态不复用统计缓存，页面刷新周期仍为60秒。
- **本地真实验收（2026-10-15）**：本次修复已部署local-docker:lxmfor；真实浏览器显示编码器已就绪、初始化已完成并开放、索引114/115与来源待核实1条、无回填记录，黄色汇总状态与HTTP/MySQL一致。验证期间未执行初始化/回填，7张相关状态表前后摘要不变；镜像、截图与证据见[API部署核验记录](api.md#bm25-runtime-status)。生产环境未操作。
- **卡片**：`#service-grid` 为 2×2 栅格；首屏 4 个 `.skeleton`（高 200px）；成功后渲染服务卡。**标题**使用接口返回的 `name`（不硬编码展示文案）；`svcKey` 由前端 `SERVICE_KEY_MAP` 与后端 `_VALID_SERVICES` 路径对齐（`doubao` / `embedding` / `dashvector` / `content_safety`）。
- **内容安全卡**：独立布局，仅 `today_blocked` + 状态灯；代码注释 **TD-003**（与全局 `tech-debt.md` 中 [TD-003] 编号不同指代）：无真实第三方 HTTP 后端，探测为 Redis `banned_keywords`；配置弹窗为说明 +「测试 Redis 连通性」+「关闭」，无保存。
- **配置弹窗（非 content_safety）**：Endpoint（`type=url`）、API Key（留空保留原值）；**保存**初始禁用；**测试连接** 发 `POST .../test-connection`，Body 含表单中**非空**的 `endpoint` / `api_key`（可与已发布配置合并探测）；`connected===true` 后启用保存。**保存**：`PUT .../config`，Body 仅传非空字段；`api_key` 空则不传；须本弹窗内测试通过后才提交（前端校验）；服务端仍会再次测试合并结果。
- **技术债记录**
  - **TD-003（本页注释口径）**：内容安全无独立第三方 API，探测走 Redis；若未来接入真实内容安全服务需后端字段与探测实现。
  - **TD-012作用域**：embedding/rerank/dashvector当前已实现同源resolver/canonical发布，生效仍受具体environment/fence与部署约束；旧业务容器未部署，doubao/content-safety等原流程保留。不能用全体“仍只读环境变量”描述这些工作区增量，见[当前Provider页面](#memory-provider-admin)。

### `admin/pages/dashboard.html`（数据看板）

- 看板顶部的「访客统计」通栏展示 H5 主站和公开朋友圈在北京时间当天的独立访客数、来访次数和打开次数，单位为「位」「次」「次」。超级管理员、运营管理员和观察者可见。桌面下方八项指标按四列两行排列。汇总随看板每五分钟刷新，查询失败可重试。「查看访客明细」打开「设备信息」当天的设备表。打开或刷新后台页面不会产生 H5 访问事件。
- **实现状态**：已实现。`activeKey='dashboard'`，顶栏标题「数据看板」。`observer` 仅读并与 `super_admin` / `ops_admin` 一样获得完整看板数据；`tech_ops` 仅提示文案无统计卡片；`ai_trainer` 仅展示 LLM 成功率、人格偏离率等 AI 性能卡片。
- **接口**：`GET /api/admin/stats/dashboard` 的 `data` 为**嵌套对象**（见上文「模块：数据统计」）；卡片脚本内 **`flattenDashboard`** 将 `user` / `retention` / `agent` / `ai_performance` 展平为卡片字段（如 `new_users_today`→`new_users`、`persona_deviation_rate`→`persona_risk_rate`）。
- **趋势图**：`GET /api/admin/stats/trend?metric=...&days=7` 的 `data` 为 **`[{ date, value }]`**；脚本 **`trendListToAxes`** 拆出 `dates`/`values` 再喂 ECharts。
- **告警**：人格偏离 / LLM 成功率 / 次日留存 等阈值判断使用 **`typeof === 'number'`**，避免将 `null` 当 0。

### `admin/pages/visitor-devices.html`（设备信息）

侧栏「📱 设备信息」、看板「查看访客明细」和旧版报表链接均进入 `visitor-devices.html`。页面只有一张设备表，默认选中北京今天。切换日期、来访次数排序或页码时更新同一张表。每个当日有记录的设备编号一行。「最近访问 IP」紧邻设备编号，地址下方显示归属地。表内另列最近身份、当日来访与打开、当日首次与最近来访，以及设备存续期内的累计次数。日总单列无编号打开。零访问显示「当日无访问」，仅有汇总时显示「逐次明细已过期」。查询失败可按当前条件重试。

点击一行或设备编号打开设备详情，首先展示所选日期的分组来访，也可查看近 30 天逐次打开记录。弹窗展示首次／最近访问、当前存续期累计和设备资料。打开记录和身份变化纵向排列，长编号与网络信息可换行。屏幕与视口分别显示 CSS 像素，保留浏览器报告的像素比。缺项显示「未提供」，补报标注「补报时 IP」。访问沿用服务端报表读权限。[接口与保留规则](api.md#h5-visitor-reports)

### `admin/pages/data-report.html`（数据报表）

侧栏「数据报表」展开后有五个独立页面，各入口在名称前显示不同图标。每页可直接访问、收藏和刷新，当前页在侧栏高亮。原 `data-report.html` 默认进入主站使用统计，带旧页签参数时转入对应报表。`?tab=visitors` 继续进入设备信息并保留日期。

| 二级页面 | 页面文件 | 主要内容 |
| --- | --- | --- |
| 主站使用统计 | `report-usage.html` | 主站设备与停留总览、七项功能排行、首访留存、最后观测页面、文字聊天、单帖阅读与互动、设备时长明细 |
| 用户报表 | `report-user.html` | 总注册账号、期间新增、注册账号登录留存、新增和发过消息的账号趋势、全量用户关系等级分布 |
| 对话报表 | `report-conversation.html` | 对话轮次、期间总量、每日趋势和情绪分布 |
| 功能使用 | `report-feature.html` | 每日主动消息发送数、打开数、回复率和趋势。打开率及回复数待 TD-009 |
| AI 性能 | `report-ai.html` | 当日 AI 指标、按日人格偏离率。LLM 响应时长按日趋势待 TD-008 |

- 超级管理员、运营管理员和观察者可查看五页。观察者可查询和查看明细，导出仅对超级管理员和运营管理员开放。AI 训练师、技术运维直达时进入 403 页，未登录时进入登录页。
- 看板、报表、设备和每日星语共用指标问号。问号在圆圈内居中，触屏点击区域大于可见圆圈。说明框在当前视口居中，关闭后焦点回到原问号。
- 主站使用统计默认近 7 天，支持今天、近 30 天和北京截止日。总览优先展示访问设备、业务访问设备、业务覆盖率及平均停留，其余分析共用所选周期。页内导航可定位到排行、留存与末页、聊天与阅读或设备明细。设备列表默认收起，展开后可分页并查看单设备时长。
- 主站页读取 `GET /api/admin/stats/usage`。部分周期指标可点开查看实际采集区间及北京时间。指标名称或共用表头旁的「？」说明单位、去重及分子分母，支持键盘和触屏。未采集、未到期、观察中分别展示，读取失败可重试。关闭说明或设备详情后保留原筛选。[主站报表接口](api.md#h5-usage-v1)
- 其余四页通过 `GET /api/admin/stats/report` 分别请求 `user`、`conversation`、`feature`、`ai_performance`。筛选写入地址栏，在五个报表间往返时分别保留主站的周期和截止日，以及常规报表共用的开始和结束日期。数据按页内的 ECharts 图表及明细呈现，用户和对话页的期间总量由当期明细求和。
- 用户、对话和 AI 性能页从 `GET /api/admin/stats/dashboard` 读取各自的聚合卡片，缺值显示「—」。用户页另从 `GET /api/admin/users?page=1&page_size=1` 读取总注册数。总注册数与关系等级分布覆盖全部用户。
- 四页各自按当前报表类型及日期发起 `POST /api/admin/stats/report/export`，参数放入查询串，由共用请求层下载 Excel。

---

<a id="memory-implementation-boundary"></a>
### 本轮实现与环境边界

本节记载工作区已实现、在自有隔离环境验证的增量。2026-10-13本地Docker业务环境`local-docker:lxmfor`已完成S15并开放epoch2，运行于新库`local_test_collection`；旧库和旧隔离分区已退役且不复用名称。实际验证及版本见唯一STEP §3.39。M8 的 cg=0.18/user=0.15 是隔离评测候选，共享默认仍为0.1；内置 System 修复不覆盖合法 active/draft/显式 override。AC19/AC20 原失败和未齐质量对照按最新用户决定作为本阶段非阻断风险保留，不能据功能通过宣称质量全通过。最终 M8/GATE-D 与实际部署状态见唯一 STEP §3。

<a id="memory-provider-admin"></a>
### 记忆Provider页面与未知保存

embedding/rerank/dashvector表单消费同源有效配置/version/source与credential_configured；dirty合并、原入口role、UTF8纯文本显示和测试/保存双反馈保持。dashvector固定新目标/维度/FLOAT/DotProduct，旧TopK只读。api_key未修改不提交；observer仅配置状态，写/测控件data-write-action及后端403。服务端保存仍重新探测，不信前端testPassed；dirty/Key变化重置测连结果与允许保存状态。

发布前校时+UUIDv7，unknown保原publish_id，GET本人原来源回执核实，不用active新版本或刷新成功冒充原保存成功。保存确认才显示成功，未知/失败/过期分别显示。运行resolver已接三类配置但生效依具体environment/fence/部署；旧业务容器未部署，不能延续“所有记忆消费者仍只读环境变量”的笼统说法，也不能宣称本轮热切换上线。doubao/content-safety旧流程保持，详见[API](api.md#memory-provider-config)。
