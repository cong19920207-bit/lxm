# Persona Admin

> 提交范围说明：生产快照继续使用 `new_lxm_memory_long_collection`；本文 `local_test_collection` 仅代指历史本地隔离目标，不是可直接复制的部署配置。本地验收结果不代表生产验收。


- 文档 ID：`contract-persona-admin`
- 权威状态：`canonical`
- 功能范围：`persona-prompt-world-state`
- 必读依赖：`contract-shared-conventions`
- 相关技术债：`TD-002`, `TD-003`, `TD-020`, `TD-021`

### `admin/pages/persona.html`（AI人格管理）

- **实现状态**：已实现。布局左 55% 编辑区、右 45% 版本历史；`activeKey='persona'`，标题「AI人格管理」。`super_admin` / `ai_trainer` 可编辑，`observer` 仅读人格、历史和版本内容。
- **接口对接**：
  - `GET /api/admin/persona/current`：状态栏「当前生效版本 / 暂无生效版本」、`has_draft` 驱动右侧「有未发布的草稿」+「丢弃草稿」（`DELETE /api/admin/persona/draft`，`showConfirm`）或「已发布」。
  - `GET /api/admin/persona/draft`：有草稿则用 `data.config_value` 五字段填充编辑区；无草稿则用 `current.content`；并行加载时编辑区骨架屏，三请求完成后渲染。**数据库**：若 `admin_config` 对 `config_key` 误设 UNIQUE，保存草稿会 500（MySQL 1062），见表结构「admin_config」与迁移脚本 `migrate_admin_config_config_key_nonunique.sql`。
  - **首屏容错（仅前端，非接口变更）**：若 `GET .../current` 失败（网络/非 0 等）而 `GET .../draft` 成功且 `data` 非空，使用内存占位对象仅设置 `has_draft: true`，使右侧仍显示「有未发布的草稿」与「丢弃草稿」；左侧内容仍以 `draft.config_value` 为准；生效版本文案仍以 `current` 成功后的响应为准。
  - **对称边界**：若 `current` 成功且 `data.has_draft===true`，但 `GET .../draft` 未成功取到草稿体，编辑区会回退为 `current.content`（生效版本），并 Toast 警告「草稿未能加载…请刷新」，避免与状态栏「有草稿」静默不一致。
  - **测试与发布**：每次点击「测试效果」时先将 `testPassed` 置 `false`；请求失败或非 0 时保持 `false`，避免上次「测试通过」在 422/网络错误后仍可点「发布生效」。
  - `PUT /api/admin/persona/draft`：「保存草稿」；成功后 `savedSnapshot` 对齐、Toast、调用 `GET .../current` 刷新状态栏（`adminRequest` 使用 `silentErrorToast: true` 避免与后续文案重复）；若刷新失败则再 `showToast(..., 'warning')` 提示手动刷新页面。
  - `POST /api/admin/persona/test`：「测试效果」弹窗内 loading → 渲染 `details` 列表（输入、回复、得分进度条、`passed` 对应通过/失败 Tag）、底部 `passed/total` 总结；`can_publish===true` 时 `.alert-success` 与 **`testPassed=true`**；否则 `.alert-error` 且 **`testPassed=false`**。
  - `POST /api/admin/persona/publish`：`testPassed=false` 时「发布生效」禁用；`showConfirmInput` 后 Body 含 `content`、`test_passed:true`、`confirm_text:'CONFIRM'`。
  - `GET /api/admin/persona/history` + `renderPagination`（`page_size=10`）：时间线列表「查看 / 回滚」。
  - `GET /api/admin/persona/history/{version}`：「查看」只读弹窗完整五段（历史列表仅 `summary` 截断，不足以展示全文）。
  - `POST /api/admin/persona/rollback`：`showConfirmInput` + `confirm_text:'CONFIRM'`。
- **testPassed 联动**：初始 `false`，发布钮禁用。仅当最近一次「测试效果」请求成功且响应 `can_publish===true` 时置 `true`。各 textarea `input` 时置 `false`（内容变更须重测）。关闭测试弹窗仅重置 loading/结果区 DOM，**不**重置 `testPassed`。
- **未保存提示**：`savedSnapshot` 为 JSON 序列化的五字段（与加载源：草稿优先于生效内容一致）；`oninput` 与快照比较，差异则显示 `.alert.alert-warning`「有未保存的修改」。

### `admin/pages/prompt.html`（Prompt 管理 · Step5 / Step5.5）

- **实现状态**：已实现（STEP-026；2026-07-13 侧栏收入「对话流 Prompt」）。Query **`?tab=step5`**（默认）| **`?tab=step55`** 控制首屏主 Tab 与侧栏高亮（`cp-step5` / `cp-step55`）。顶栏标题随 Tab：「Step5 主对话」/「Step5.5 润色」。`super_admin` / `ai_trainer` 可编辑，`observer` 可读但不可草稿、测试、发布、回滚或删除。
- **主 Tab**：**Step5 System**（整段 `textarea`，对应 `GET|PUT /api/admin/prompt/step5/draft`，配置键 **`step5_system_prompt`**）| **Step5.5 片段**（六个子 Tab：`system`、`style_rules`、`ctx_readonly`、`relation_brief`、`history_brief`、`messages_input`，对应 `PUT /api/admin/prompt/step5-5/draft/{fragment_key}`）。
- **首屏加载**：`GET /api/admin/prompt/step5`、`GET /api/admin/prompt/step5-5/fragments`；草稿优先：`GET .../step5/draft`、`GET .../step5-5/draft` 与生效内容合并后填入编辑区。
- **保存草稿**：Step5 — `PUT /api/admin/prompt/step5/draft`；Step5.5 — `PUT /api/admin/prompt/step5-5/draft/{fragment_key}`（仅当前子 Tab）。
- **丢弃草稿**：`DELETE /api/admin/prompt/step5/draft`、`DELETE /api/admin/prompt/step5-5/draft`。
- **在线测试**：Modal；`POST /api/admin/prompt/test`，Body 含 `use_draft`（为 `true` 时使用 **`step5_system_prompt`** 草稿覆盖模块1）。服务端 **`build_legacy_mock_prompt`** 保留旧mock用途，不接真实召回（见[当前测试边界](#memory-persona-test-and-preview)）；成功展示 `ai_reply`（messages 合并）、人格匹配条、内容安全、`full_prompt` 折叠区。
- **发布资格**。Step 5 编辑区显示 Lite、Character、Turbo 的完整模型 ID，思考可选关闭、开启·模型默认、低、中、高，联网可选关闭或允许按需搜索。旁边展示生效配置，说明文字和预约生成共同使用。弹窗标明测试来源、实际返回型号、档位、联网策略、供应方返回的搜索次数、引用来源、可得思考用量及失败原因。启用联网的草稿需要至少一条实际搜索回执。只有服务端确认当前已保存草稿通过测试时，页面才允许发布。未保存的编辑须先保存并重测。Step 5.5 保留独立的发布按钮状态。
- **发布**：`POST /api/admin/prompt/step5/publish` / `POST /api/admin/prompt/step5-5/publish`，Body `confirm_text:'CONFIRM'`、`test_passed:true`（须先在线测试通过）。
- **版本历史**：两块独立列表 — **`GET /api/admin/prompt/step5/history`** 与 **`GET /api/admin/prompt/step5-5/history`**；查看 `GET .../history/{version}`；回滚 `POST .../rollback` + `CONFIRM`。

### `admin/pages/step5-5-switch.html`（Step5.5 总开关）

- **实现状态**：已实现（STEP-026）。侧栏 **`activeKey='cp-step55-switch'`**（归入「对话流 Prompt」分组；旧 key `step55switch` 仍可兼容高亮）。`super_admin` / `ai_trainer` 可发布，`observer` 仅读当前状态。
- **接口**：`GET /api/admin/prompt/step5-5-switch`；`PUT /api/admin/prompt/step5-5-switch/draft` Body `{ enabled }`；`DELETE .../draft`；`POST .../publish`（**不要求**先跑主链 LLM 测试，仅需确认 **`CONFIRM`**）；`GET .../history`、`POST .../rollback`。配置键 **`step5_5_enabled`**（与 STEP-009 运行时读取一致）。

### 对话流 Prompt 只读页（`admin/pages/chat-prompt-*.html`）

- **实现状态**：已实现（2026-07-13）。侧栏分组 **`CHAT_PROMPT_MENU`**（`super_admin` / `ai_trainer`）；一级菜单**不再**单独列出「Prompt管理 / Step5.5开关 / 记忆规则」。
- **子项与落页**：

| 菜单 key | 展示名 | 页面 / 行为 |
|----------|--------|-------------|
| cp-step15 | Step1.5 查询重写 | `chat-prompt-step15.html`（只读，`GET .../chat-prompt-view/step15`） |
| cp-step3 | Step3 Prompt 拼装 | `chat-prompt-step3.html`（只读，`GET .../step3`） |
| cp-step5 | Step5 主对话 | `prompt.html?tab=step5`（可编辑） |
| cp-step55 | Step5.5 润色 | `prompt.html?tab=step55`（可编辑） |
| cp-step55-switch | Step5.5 开关 | `step5-5-switch.html`（可配置） |
| cp-step6 | Step6 记忆拆解 | `memory-rules.html?nav=cp-step6`（可编辑；`activeKey=cp-step6`） |
| cp-step8 | Step8 Future 主动 | `chat-prompt-step8.html`（只读） |
| cp-agent | Agent 主动 P0～P4 | `chat-prompt-agent.html`（只读；与 Step8 独立） |

- **样式**：分组标题与一级 `.menu-item` 同为 **14px**；二级 `.menu-sub` **14px**、`padding-left: 56px`。

### `admin/pages/test-tool.html`（AI测试工具）

- **实现状态**：已实现。主布局 **grid 40% : 60%**（`gap:16px`）；左侧自上而下：`测试参数配置` 卡片、`最近测试记录` 卡片（`margin-top:16px`）；右侧 `测试结果` 卡片。`activeKey='test'`，顶栏标题「AI测试工具」。`super_admin` / `ai_trainer` 可测试与保存，`observer` 仅可读配置和历史结果。样式入口：`admin-common.css` + 页内 `<style>`。
- **测试参数**：`使用配置` 单选——当前生效（`use_draft:false`）/ 草稿（`use_draft:true`）；关系等级、用户情绪；模拟记忆 `textarea`（按换行计非空行数，展示「已输入 n/5 条」，n>5 时 `.alert-warning`）；测试输入必填。
- **开始测试**：校验测试输入非空；`POST /api/admin/prompt/test`，Body 与 `PromptTestRequest` 一致（`mock_memories` 取前 5 条非空行）。服务端拼装保留旧mock用途：**`build_legacy_mock_prompt`**（不接真实召回，见[当前测试边界](#memory-persona-test-and-preview)）；`use_draft:true` 时使用 **`step5_system_prompt`** 草稿作为模块1。成功：右侧淡入展示 AI 气泡（头像「梦」）、人格匹配总分+等级 Tag、三维进度条（40%/40%/20%）、内容安全区块、`full_prompt` 折叠区（Token 数 `Math.ceil(full_prompt.length * 1.5)`）；底部「保存为测试用例」可用。
- **测试历史**：`localStorage` key=`admin_test_history`，最多 10 条，项含 `time`（ISO）、`test_input`、`use_draft`、`relationship_level`、`emotion_label`、`mock_memories`。点击行回填左侧表单；「清空」经 `showConfirm` 后清除并重绘。
- **保存测试用例**：Modal（宽约 480px）填写 `expected_pass_criteria`；`POST /api/admin/test-cases/persona`，Body 使用最近一次**成功**测试快照中的 `test_input`→`input`、`emotion_label`、`relationship_level` 及弹窗中的期望标准。成功 Toast「已保存为测试用例」并关闭 Modal。

### `admin/pages/safety-rules.html`（内容安全规则）

- **实现状态**：已实现。`activeKey='safety'`，顶栏标题「内容安全规则」。`super_admin` / `ai_trainer` 可修改，`observer` 仅读规则。
- **首屏**：`GET /api/admin/safety-rules`，将 `banned_keywords`、`persona_boundary_keywords`、`style_violation_keywords`、`crisis_keywords` 分别写入**四个保持引用不变的可变数组**（加载时原地 `replaceInPlace`，避免 Enter 添加与刷新后闭包指向旧数组），并展示 `crisis_keywords_status`。
- **Tab**：`initTabs('safety-tabs')` — 违规关键词 | 人格禁区关键词 | 语言风格禁忌词 | 危机干预关键词；`#crisis` 可直接定位第四个 Tab。
- **标签云**：`min-height:120px` + `border:1px solid var(--border)` 容器；词条为 `span.safety-kw-tag`，`×` 仅从本地数组 `splice` 并重新渲染，**不立即请求**。
- **输入**：各 Tab `input` 宽 240px，`Enter` → `trim` 后非空且不重复则 `push` 并清空输入框。
- **保存更新**（违规关键词、人格禁区关键词、语言风格禁忌词）
  - 点击「保存更新」时，页面先去除当前输入框文本的首尾空白。若所得词非空且尚未收录，则追加到当前页签的词表。空表中的首词也可直接保存。
  - 合并后词表仍为空时，页面提示「关键词列表不能为空，请至少保留一个词后再保存」并停止提交。最少词数由页面校验，三个接口的请求模型均允许空数组。
  - 合并后词表非空时，以 `{ keywords }` 提交当前页签的完整词表。三个页签依次使用 **PUT** `/api/admin/safety-rules/banned-keywords`、`.../persona-keywords`、`.../style-keywords`。接口返回 `code=0` 后提示「保存成功」。
- **违禁词 Tab**：「批量导入 Excel」触发隐藏 `file`，`accept=".xlsx,.xls"`；`FormData` 字段名 **`file`** + `adminRequest('POST','/api/admin/safety-rules/banned-keywords/import', formData, true)`；成功 Toast「成功导入{imported_count}个关键词，当前共{total_count}个」并 **GET 刷新**。
- **首屏竞态**：首次 `GET /api/admin/safety-rules` 请求期间禁用四个输入框、四个发布或保存按钮与「批量导入 Excel」；成功加载并渲染四组词后启用，首次加载失败则锁定编辑并显示重试入口，避免不完整词表覆盖生效配置。
- **导入与未保存**：维护 `lastSyncedSnapshot`（成功 GET 或任意一次保存成功后对四数组的 `JSON.stringify`）；`isDirty()` 为真时点「批量导入 Excel」先 `showConfirm`（文案：将重新加载全部关键词，未保存的修改会丢失…），确认后再打开文件选择；取消则不发起导入。
- **危机词 Tab**：独立的「发布危机词」将非空列表提交 `PUT /api/admin/safety-rules/crisis-keywords`，成功后刷新规则和版本历史；历史由 `GET .../crisis-keywords/history?page=1&page_size=20` 读取，回滚提交 `POST .../crisis-keywords/rollback` 并精确填写 `CONFIRM`。写操作仅 `super_admin` / `ai_trainer` 可用，`observer` 仅读；失败在页内展示错误码与说明。
- **危机词状态**：显示发布状态、生效版本、词数及缓存健康状态。无有效已发布配置时提示新通话会被阻止；缓存缺失、无效或不可用且存在有效已发布版本时，说明危机检测可回退读取数据库，但不承诺其他通话依赖可用；缓存与数据库不一致时提示检查发布或回滚结果。

### `admin/pages/knowledge.html`（角色知识库）

- **实现状态**：已实现。`activeKey='knowledge'`，顶栏标题「角色知识库」。`super_admin` / `ai_trainer` 可 CRUD，`observer` 仅可查询、筛选和分页。
- **Demo 区**：`.ck-demo-card` 固定展示 type / **三层 key** / value 示例与全角冒号格式说明；注明 `character_private` 不在此页维护。
- **列表**：`GET /api/admin/character-knowledge`；筛选 `type` + `keyword`（Enter 或点查询）；分页上一页/下一页；表格列 type（标签）、key（来自 `stable_key` 或 content）、value（截断 + `title` 全文）、编辑/删除。
- **新增**：Modal — type 下拉、**三层 key**（前端 `validateKeyFormat` 预检）、`value`；`POST` Body `{ type, key, value }`。
- **编辑**：`key` 与 type **只读**（`#ck-modal-key[readonly]`，隐藏 type 行）；仅改 `value`；`PUT /api/admin/character-knowledge/{encodeURIComponent(doc_id)}`。
- **删除**：`showConfirm(..., { danger: true })` 后 `DELETE` 同上路径。

---

<a id="memory-implementation-boundary"></a>
### 本轮实现与环境边界

本节记载工作区已实现、在自有隔离环境验证的增量。2026-10-13本地Docker业务环境`local-docker:lxmfor`已完成S15并开放epoch2，运行于新库`local_test_collection`；旧库和旧隔离分区已退役且不复用名称。实际验证及版本见唯一STEP §3.39。M8 的 cg=0.18/user=0.15 是隔离评测候选，共享默认仍为0.1；内置 System 修复不覆盖合法 active/draft/显式 override。AC19/AC20 原失败和未齐质量对照按最新用户决定作为本阶段非阻断风险保留，不能据功能通过宣称质量全通过。最终 M8/GATE-D 与实际部署状态见唯一 STEP §3。

<a id="memory-persona-test-and-preview"></a>
### 旧在线测试、只读预览与知识反馈

Prompt 管理的记忆查询 Router 页签分别显示生效值、草稿、固定规则和版本历史。保存草稿与发布各有反馈，冲突保留本地输入，未知发布按同一回执查询。关闭只对生效版本操作，未保存的文本继续保留；恢复历史创建新版本。只读角色可以查看版本。Step1.5/3 页面标明主链冻结规则、窗口和代码默认预算，原模拟测试沿既有构建器。[配置接口](api.md#dialogue-router-config)

路由页按生效概览、配置编辑、诊断测试和版本历史分区。概览展示生效模型、思考模式、启用状态、历史轮数和超时。在概览卡片可选择跟随环境默认模型或 DeepSeek Flash；概览和版本详情显示解析后的完整型号，思考开关默认关闭。编辑后标明未保存或已保存草稿，发布后更新生效值。配置摘要、revision 与固定参数默认折叠。编辑区标注生效值／已保存草稿／未保存修改，并显示字符数；保存、发布和关闭生效路由分别布置。诊断区仅可选当前有效版本或已保存草稿，无草稿时禁选草稿。三个主页签统一为可键盘切换的按钮，切换同步页面标题、侧栏、URL 与对应历史；同页切回路由保留未保存编辑，显式刷新仍重新读取。窄屏下编辑和辅助卡片自动重排。版本详情展示该版本选定的模型策略和思考模式。继承项按当前环境解析；已执行轮次的型号见该轮调用记录。

在线测试使用当前或已保存草稿三项和模拟记忆，展示最终解析的消息、人格评分、安全结果、完整 Prompt 和估算。历史详情可查正文、完整型号和思考值，回滚后左侧生效信息与重新加载的编辑区显示新版本。

Step1.5/3/8三个GET只读预览沿实际模板/装载规则，标清代码默认与有效版本区别；不提供启动真实召回或业务写的按钮。角色知识原CRUD保持key不可改、value-only；显示source/index分态、未知查询原回执，maintenance_task_id跳原维护页GET当前任务，原observer只读总闸保持。唯一API定义见[旧测试](api.md#memory-legacy-prompt-test)、[预览](api.md#memory-readonly-previews)、[知识CRUD](api.md#memory-character-crud)。
