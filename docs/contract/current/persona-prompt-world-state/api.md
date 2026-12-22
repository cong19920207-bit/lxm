# Persona Api

> 提交范围说明：生产快照继续使用 `new_lxm_memory_long_collection`；本文 `local_test_collection` 仅代指历史本地隔离目标，不是可直接复制的部署配置。本地验收结果不代表生产验收。


- 文档 ID：`contract-persona-api`
- 权威状态：`canonical`
- 功能范围：`persona-prompt-world-state`
- 必读依赖：`contract-shared-conventions`
- 相关技术债：`TD-002`, `TD-003`, `TD-020`, `TD-021`

### 模块：角色知识库（`/api/admin/character-knowledge`，STEP-027 / R-L1L3-20）

- **鉴权**：Bearer Admin JWT；GET 角色 **`super_admin` / `ai_trainer` / `observer`**，POST/PUT/DELETE 仍仅 **`super_admin` / `ai_trainer`**（其余 → **HTTP 403**）。
- **存储**：**仅 DashVector**（无正文 `admin_config`/MySQL镜像；另有SQL提交/身份/索引控制表，见[当前CRUD](#memory-character-crud)）；与 Step6 `upsert_step6_vectors` 共用 **`doc_id`** 与 **`fields.content`** 约定。
- **doc_id 格式**：`{memory_type}_{sha256(key)[:12]}_{user_suffix}`（DashVector 合法字符；`user_suffix` 角色级为 **`0`**，用户级为 **`user_id`**，如 `character_global_a3f8c2e91b04_0`）。**不再**使用冒号分隔的旧格式。
- **key 格式**：强制三层 **`XXX-XXX-XXX`**（恰好两段半角 `-`）；非法 key（含两层 `外貌-体态`、无连字符 `真实姓名`）在 Step6 写入与后台 POST 时**拒绝/丢弃**。
- **Embedding/fields/当前写入**：value-only和content=key＋全角冒号＋value、stable_key/key_l1/key_l2/type及原归属元数据保持；CandidateKeys结构化过滤限旧消费者。当前经MemoryBusinessWriter先登记意图/源确认再派生dense+BM25，源/索引失败与unknown分离，不以HTTP2xx或任意message子串推成功；严格tag/payload读回及当前性见[角色CRUD](#memory-character-crud)和[写回执](../memory-knowledge/api.md#memory-write-receipts)。
- **GET** `/character-knowledge` — Query：`type`（可选，`character_global` | `character_knowledge`）、`keyword`（可选，子串匹配 key 或 value）、`page`（默认 1）、`page_size`（1–100，默认 20）。成功 `data`：`{ total, page, page_size, list }`；`list[]`：`doc_id`, `type`, `key`, `value`, `content`。列表含 **Step6 自动写入** 的同 type 条目；每类 filter 查询 `topk=500` 后内存分页与 keyword 过滤（条目极多时最多展示约 500/类）。
- **POST** `/character-knowledge` — Body：`{ "type", "key", "value" }`（均必填）。`type` 仅两枚举；**`key` 须三层 `XXX-XXX-XXX`**，CJK 计数 ≤20，每段允许汉字/数字/英文/`-`/`_`，禁止全角 `：`；`value` CJK ≤100。同 `type+key`（hash 相同）已存在 → **`20050`**。Embedding 空或 upsert 失败 → **`20052`**。成功 `data` 为单条对象（字段同 `list[]`）。
- **PUT** `/character-knowledge/{doc_id}` — 路径参数须 **URL 编码**；**key 不可改**，Body 仅 `{ "value" }`。`doc_id` 须为可管理的角色级条目（`character_global` / `character_knowledge` 且 `_0` 后缀），禁止操作 `character_private` / `user`。不存在 → **`20051`**；校验/向量失败码同 POST。
- **DELETE** `/character-knowledge/{doc_id}` — 同上路径规则；成功 `data`：`{ "doc_id" }`。
- 上述原合法输入/Stable Key/value-only与成功对象保持；写入增加持久write_result与原身份核实，索引在途不冒源失败，详见[角色CRUD](#memory-character-crud)。20052等原明确失败路径不能覆盖20122未知状态。
- **审计**：POST/PUT/DELETE 写入 `admin_operation_log`（`module=character_knowledge`，`action` 为 `create` / `update` / `delete`）。
- **DashVector 客户端扩展**：`list_by_filter(filter, topk)`（仅 filter 查询）、`fetch_by_ids(ids)`（按 id 拉取）。
- **管理端页面**：`admin/pages/knowledge.html` — 顶栏「角色知识库」；`activeKey=knowledge`；内嵌 **demo 格式提示**；类型筛选 + 关键词；表格 CRUD；编辑态 **key/type 只读**；菜单 `admin-api.js` **`📚 角色知识库`**（`super_admin` / `ai_trainer`）。
- **不在范围**：`character_private` 维护、批量导入。
- **状态**：已实现

---

### 模块：人格 / 情绪 / 世界观 / Prompt / 安全 / 测试用例

- **人格**：`GET/PUT/DELETE /persona/draft`，`GET /persona/current`，`POST /persona/test|publish`，`GET /persona/history`，`GET /persona/history/{version}`，`POST /persona/rollback` — Body 见 `persona.py` 内联模型
- **GET /api/admin/persona/history/{version}**：鉴权与角色同其他人格接口（`super_admin` / `ai_trainer`）。成功 `data`：`version`, `is_active`, `updated_by`, `updated_at`, `content`（JSON 解析后的对象，解析失败时为原始字符串）。版本不存在 → `20023`（`ADMIN_ERR_CONFIG_ROLLBACK_VERSION_NOT_FOUND`），`message` 为「版本 V{n} 不存在」。
- **POST /api/admin/persona/test** 成功 `data`（`admin_config_service.run_standard_tests`）：`total`, `passed`, `failed`, `pass_rate`, `can_publish`, `details`（数组），可选 `message`（如无测试用例等）。`details[]` 含 `case_id`, `input`, `ai_reply`, `total_score`, `level`, `style_score`, `boundary_score`, `emotion_score`, `violations`, **`passed`**（布尔，与该条是否计入通过一致，供管理端展示 Tag）。
- **情绪**：`GET /emotion-config`；`PUT /emotion-config/{emotion_name}` — `EmotionUpdateRequest`
- **世界观**：`GET|PUT /world-state/config`；`GET /world-state/history`
- **Prompt**（实现见 `backend/routers/admin/prompt_mgmt.py`；读权限包括 `observer`，编辑、测试、发布和回滚要求 `super_admin` 或 `ai_trainer`）：
  - **废弃说明**：旧版 **`prompt_modules`**（七模块）相关接口 **`GET /prompt/modules`、`PUT /prompt/draft/{module_name}`、`DELETE /prompt/draft`（旧）、`POST /prompt/publish`（旧）、`GET /prompt/history`（旧）、`POST /prompt/rollback`（旧）** 已移除；库内若仍存在 `config_key=prompt_modules` 的历史行可运维手工删除，**运行时不再读取**。
  - **运行时配置键**：**`step5_system_prompt`** — Step 5 同版存储 `content`、`model_id`、`thinking_enabled`、`reasoning_effort` 和 `web_search_enabled`；**`step5_5_prompt_fragments`** — Step5.5 六段（JSON 对象，键：`system`、`style_rules`、`ctx_readonly`、`relation_brief`、`history_brief`、`messages_input`，占位符与发布校验见服务端）；**`step5_5_enabled`** 控制文字润色抽样。
  - **Step 5 主对话**。GET `/api/admin/prompt/step5` 返回生效配置、`version`、`models`、`baseline_is_builtin`、`has_draft` 和可空的 `draft`。可选型号为 `doubao-seed-2-1-lite-260915`、`doubao-seed-character-260628`、`doubao-seed-2-1-turbo-260628`。无配置或旧正文版取环境默认型号，缺失、留空时取新 Lite，思考默认关闭。
    旧思考开关继续有效。思考开启时 `reasoning_effort` 支持 default、low、medium、high，default 沿用供应方默认档。关闭思考时强度恢复 default。联网开关默认为 false。GET/PUT/DELETE `/prompt/step5/draft` 读取、保存和丢弃草稿。保存时除版本与修订外，可只修改一个业务字段。单独指定低、中、高档会同时开启思考。同时提交关闭思考与低、中、高档时返回 HTTP 422。未提交项优先继承草稿，其次继承生效版。
    - POST `/prompt/step5/publish` 需要 `confirm_text=CONFIRM`、`test_passed=true`、已保存草稿当前 `revision` 和同版服务端验证凭据。仍校验原六项关键词及协议、模型和环境依赖。GET `/prompt/step5/history` 分页并返回 `rollback_error`，GET `/prompt/step5/history/{version}` 返回该版配置。[历史恢复与回滚](#ordinary-prompts)分别改变草稿和生效版本。
  - **Step5.5 六段**：`GET /api/admin/prompt/step5-5/fragments`（`data.fragments`、`fragment_keys`、`version`、`has_draft`）；`GET /api/admin/prompt/step5-5/draft`；`PUT /api/admin/prompt/step5-5/draft/{fragment_key}` Body 含 `content, active_version, revision`（`fragment_key` 限于六键）；`DELETE /api/admin/prompt/step5-5/draft`；`POST /api/admin/prompt/step5-5/publish`（占位符与 system 段契约关键词校验）；`GET /api/admin/prompt/step5-5/history`、`GET .../history/{version}`、`POST .../rollback`。
  - **Step5.5 总开关**：`GET /api/admin/prompt/step5-5-switch`（`enabled`、`draft_enabled`、`version`、`has_draft`）；`GET /api/admin/prompt/step5-5-switch/draft`；`PUT /api/admin/prompt/step5-5-switch/draft` Body `{ "enabled": bool }`；`DELETE .../draft`；`POST .../publish` Body `confirm_text: CONFIRM`（**不要求**先跑主链 LLM 在线测试；可与 `test_passed` 一并提交）；`GET .../history`、`POST .../rollback`。
  - **原有在线测试**使用 POST `/api/admin/prompt/test` 接受 `test_input`、`relationship_level`、`emotion_label`、`mock_memories` 和 `use_draft`。按指定来源调用真实型号，按该版本的思考档位和联网策略请求，只解析最终正文。成功保留原有回复、人格、安全、完整 Prompt 和 token 估算。新增 `test_result`，含来源、版本或草稿 revision、请求及供应方型号、思考档位、联网策略、实际搜索次数、引用来源、可得推理用量、成功标志、发布资格和错误原因。
    开启联网的草稿须收到 `usage.tool_usage.web_search` 正整数且业务回复解析通过，方可发布。未返回计数时显示未返回。正文解析成功但搜索次数为零或缺失时，测试仍展示正文，`publish_ready=false` 并返回未获得搜索回执的原因。开启联网的测试请求在响应超时后只保留本次尝试。草稿有改动、丢弃或被更新测试替代后，旧结果失效。[模拟记忆边界](#memory-legacy-prompt-test)
- **对话流 Prompt 只读展示**（实现见 `backend/routers/admin/chat_prompt_view.py` + `backend/services/chat_prompt_view_service.py`；鉴权 **`super_admin` / `ai_trainer`**；**无**草稿/发布/写库）：
  - **GET** `/api/admin/chat-prompt-view/step15` — Step1.5 查询重写模板；`data`：`readonly`、`title`、`description`、`source_file`、`variants[]`（`key=main|step8`，`content` 为占位符拼装全文，与 `_build_step1_5_prompt` 同源）。
  - **GET** `/api/admin/chat-prompt-view/step3` — Step3 拼装规则；`data`：`module_order`、`trim_priority`、`empathy_rules`、`emotion_mapping`、`level_definitions`、`silence_corrections`（与 `prompt_builder` 常量同源）。
  - **GET** `/api/admin/chat-prompt-view/step8` — Step8【主动发起】模板；`data.proactive_input_template` = `STEP8_PROACTIVE_INPUT_TEMPLATE`（含 `{{future_action}}`）。
  - step3/step8另给selection_rules/budget_note，只读代码默认不冒当前有效配置；三个预览零个人装载/模型/业务写，见[只读预览](#memory-readonly-previews)。
  - **GET** `/api/admin/chat-prompt-view/agent` — Agent P0～P4 任务指令；`data.triggers[]`（`key`/`task_instruction`/`full_task_block`）与 `ACTIVE_TRIGGER_INSTRUCTIONS` + `AGENT_TASK_OUTPUT_SUFFIX` 一致。
  - **页面**：`chat-prompt-step15.html` / `chat-prompt-step3.html` / `chat-prompt-step8.html` / `chat-prompt-agent.html`；侧栏 `CHAT_PROMPT_MENU`（见管理端页面节）。
- **安全**（`backend/routers/admin/safety_rules.py`，前缀 `/api/admin`）：
  - **GET** `/safety-rules` — 成功 `data`：`banned_keywords`、`persona_boundary_keywords`、`style_violation_keywords`、`crisis_keywords`（均为 `string[]`，无对应有效配置时为空数组）；`crisis_keywords` 取已发布数据库配置。另返回只读 `crisis_keywords_status`：`publication_status`（`published` / `unpublished` / `invalid` / `unavailable`）、`active_version`（可空）、`keyword_count`、`cache_status`（`healthy` / `missing` / `invalid` / `unavailable` / `out_of_sync`）、`fallback_ready`。状态检查不写入缓存；`fallback_ready` 仅表示存在有效已发布危机词，不能代表语音通话的其他依赖均可用。
  - **PUT** `/safety-rules/banned-keywords` — Body：`{ "keywords": string[] }`（Pydantic `KeywordsUpdateRequest` 只校验为字符串数组；页面另阻止提交空列表）。
  - **PUT** `/safety-rules/persona-keywords` — 同上。
  - **PUT** `/safety-rules/style-keywords` — 同上。
  - **POST** `/safety-rules/banned-keywords/import` — `multipart/form-data`，字段名 **`file`**（`.xlsx` / `.xls`）；与现有违禁词合并去重后发布。成功 `data`：`imported_count`（本次从表格读取到的非空行数）、`total_count`（合并去重后的词库总数）。
  - **PUT** `/safety-rules/crisis-keywords` — Body `{ "keywords": string[] }`；危机词须通过规范化校验且发布结果非空，成功即生成生效版本。**GET** `/safety-rules/crisis-keywords/history` — `page`（默认 1）、`page_size`（默认 20，1–100）查看版本。**POST** `/safety-rules/crisis-keywords/rollback` — Body `{ "version": 正整数, "confirm_text": "CONFIRM" }`，将所选历史内容发布为新版本。三接口分别返回 `ApiResponse`；发布和回滚失败按服务端错误码返回。
  - **权限**：安全规则读取及危机词历史允许 `super_admin`、`ai_trainer`、`observer`；写入、发布与回滚只允许 `super_admin`、`ai_trainer`。语音通话对危机词的运行时读取及无有效配置时的新建门禁，见[语音当前契约](../realtime-voice/data.md#safety)。
- **测试用例**：`GET|POST /test-cases/{config_key}`；`DELETE /test-cases/{config_key}/{case_id}`。**POST Body**（`TestCaseCreateRequest`）：`input`（必填）、`expected_pass_criteria`（必填）、`emotion_label`（默认 `平静`）、`relationship_level`（默认 `1`，0–3）。成功 `data`：`case`、`total_count`，并与 `publish_config` 成功回执字段合并返回。
- **响应**：`ApiResponse`
- **关联表**：admin_config（及部分 Redis）
- **状态**：已实现

---

---

<a id="memory-implementation-boundary"></a>
### 本轮实现与环境边界

本节记载工作区已实现、在自有隔离环境验证的增量。2026-10-13本地Docker业务环境`local-docker:lxmfor`已完成S15并开放epoch2，运行于新库`local_test_collection`；旧库和旧隔离分区已退役且不复用名称。实际验证及版本见唯一STEP §3.39。M8 的 cg=0.18/user=0.15 是隔离评测候选，共享默认仍为0.1；内置 System 修复不覆盖合法 active/draft/显式 override。AC19/AC20 原失败和未齐质量对照按最新用户决定作为本阶段非阻断风险保留，不能据功能通过宣称质量全通过。最终 M8/GATE-D 与实际部署状态见唯一 STEP §3。

<a id="memory-legacy-prompt-test"></a>
### 旧Prompt Test的mock边界与默认System事实依据

`build_legacy_mock_prompt` 用已保存草稿或生效版的正文及模拟记忆拼装 Prompt。按同版本的型号和思考开关真实请求，沿用 `parse_step5_output` 解析最终正文。此入口只更新草稿测试状态，业务召回、索引、消息和异步提取各走自己的入口。

内置SYSTEM_PROMPT_TEXT只增事实依据：缺细节未知、不为陪伴补个人事实、不将知识冒充亲历。原人格、身份、陪伴与业务函数约束继续有效。active/current/draft/合法显式override优先级保持，内置默认不强制覆盖已发布或测试草稿。隔离副本无active覆盖时进入实际Prompt，不能写成所有业务Prompt已启用该默认。M8质量残余及未齐对照仍风险/FAIL，见[环境边界](../memory-knowledge/api.md#memory-implementation-boundary)。

<a id="dialogue-router-config"></a>
### Router 配置、草稿、版本与回执

`/api/admin/prompt/memory-router` 的 GET 返回生效配置、字符串 revision、有效模型、固定规则及结构约束。GET/PUT/DELETE `/draft` 读取、保存或丢弃草稿，写入核 expected_revision 和 draft_digest。GET `/history`、`/history/{version}` 查看版本。POST `/publish` 发布指定草稿，`/disable` 基于生效版本只改 enabled，`/rollback` 以历史版本内容发布新版本。发布动作绑定 actor、UUIDv7 publish_id 与 expected_revision，未确认时按原本人回执复查。[通用发布协议](../memory-knowledge/api.md#memory-config-publication)

可编辑 prompt 最多 20,000 个字符，完整配置按关闭状态序列化上限为 65,535 个 UTF-8 字节，草稿与发布均校验。timeout_ms 为 1000～10000，model_profile_id 可选 `inherit_reply`（环境默认型号，GET 的 `environment_model` 给出实际值）或 `deepseek-flash`。thinking_enabled 为布尔值，缺省关闭。两个模型都显式发送思考模式，开启时使用低强度。模型与思考模式随路由版本一起冻结，仅用于判定。保存草稿后可单独诊断，启用配置发布时校验所选服务的密钥；超时或无有效布尔结果时走记忆查询。behavior_profile_id=router_boolean_v1、max_retries=0。默认说明把已有原文的改写、缩短或翻译判为无需查询，仍依赖未提供事实时进入查询。关闭与版本恢复独立于模型可用性。

版本历史分页返回 `list/total/page/page_size`；条目 `id` 为配置记录主键的十进制字符串，`version` 保留版本号，兼容字段 `items` 与 `list` 相同。读取已存坏值或存储不可用返回 20129。首次发布 ID 过窗且未登记回执时，20123 附 `admission_state=not_admitted`、原 `publish_id` 和 `server_time`。页面据此结束本次操作、重新校时；提交结果未知时继续查询原 ID。单独查询得到 20125 不能证明原操作未受理。

<a id="memory-readonly-previews"></a>
### 三个只读装载预览

Step1.5 与 Step3 标明主文字使用冻结的完整历史及适用路由，Step8 沿原窗口、共用有效预算。预览展示代码模板与代码默认数值；运行中预算及版本从配置读取。[本轮冻结与裁剪](data.md#dialogue-shared-context)

GET `/api/admin/chat-prompt-view/step15`沿实际Step1.5生成函数展示13字段/四路Question、Keywords和CandidateKeys协议；默认模板已含有据实体/主体/时间/否定/经历/共同计划规则，实际模型质量须另验，不用规则文字替代AC20。GET step3保原module_order/trim_priority/empathy/emotion/level/silence字段，另selection_rules/budget_note；GET step8保proactive_input_template并另selection_rules/budget_note。只读代码默认/结构不冒充当前EffectiveMemoryConfig值。

三个GET不装载个人上下文、不调用改写/reply/embedding/rerank、不做真实召回/索引或chat/Step6业务写；普通Agent旧helper、Step6原六块11字段/提取/情绪confidence/安全职责保持，不升级延期读取算法。最终生产组装与官方计数唯一见[选入契约](../memory-knowledge/api.md#memory-prompt-selection)。

<a id="memory-character-crud"></a>
### 角色知识CRUD的当前源/索引回执

character_global/character_knowledge仍无正文MySQL镜像、Stable Key与原value-only和合法三层Key规则保留。已实现writer控制表/身份/代次/索引任务是提交与恢复权威，不是正文历史。新增或改value按当前业务writer先登记完整意图和源确认，再派生索引；key_l1/key_l2/stable_key/type/归属合法元数据保持，CandidateKeys过滤只限旧保留消费者，不绕新链当前源校验。原POST/PUT/DELETE成功对象附write_result、未知核原operation、索引在途不冒source失败，见[写入回执](../memory-knowledge/api.md#memory-write-receipts)。旧语音/正文使用相同当前身份和value语义，无新增个人事实。

<a id="ordinary-prompts"></a>
### 普通聊天模板、样例和版本治理

路径相对 `/api/admin/prompt`。`ordinary/{module}` 的 `step5, text, voice, memory` 对应 `step5_system_prompt, step5_5_prompt_fragments, chat_step55_voice, chat_step6_supplement`。原共享正文保留，普通聊天的[语音协议](../chat-emotion/api.md#voice-decision)由服务器绑定。文字润色开关只控制普通聊天文字抽样，语音加工独立选择。

| 操作 | 参数及结果 |
|---|---|
| `GET /ordinary/{module}` | 返回生效版本、环境及依赖、专用场景和 `can_write`。写入角色另见草稿、修订、测试记录及历史。`GET /ordinary/{module}/preview?case=…` 用生效版与专用样例，只看变量来源、实际入包、保护区间、预算裁剪、分支、预计气泡和适用的核验结果。 |
| `PUT /step5/draft` | 带 `active_version`、已有草稿的 `revision`、`include_voice_rules` 和适用的 `guidance`，语音规则由服务器附加。原 Step5 与文字模板丢弃草稿的 DELETE 均核对版本和修订。 |
| `PUT /ordinary/{module}/draft` | 仅关联模块。传 `active_version, revision, edits`。文字保留六段和变量，语音、记忆只编辑 `guide, example`，受保护字段、权限和分支不可改。 |
| `POST /test` | 除原 `test_input` 格式外，样例请求传 `module, case, mode, use_draft, active_version, revision`。`simulate` 本地估算，可给 `mock`。`model` 确认 `confirm_cost=CONFIRM`，按目标环境真实计数及请求模型。返回 `active, selected, dependencies, verified, publish_ready` 和模型、用量及计费提示。 |
| `POST /step5/restore`、`POST /step5/rollback` | 传 `version, active_version, revision, confirm_text=CONFIRM`。恢复只覆盖草稿并作废测试。仅历史协议、环境与验证依赖仍有效时可直接回滚，生成新的生效版本。有 `rollback_error` 的版本只能先恢复再补齐规则与验证。 |
| `POST /ordinary/{module}/{action}` | 关联模块的 `restore, publish, rollback` 传 `active_version, revision, confirm_text=CONFIRM`。恢复和回滚另传历史 `version`。发布与回滚核对目标模板、环境、型号、解析器和依赖版本，回滚生成新版本。 |

未配置 `CHAT_VOICE_ENV` 时仅可模拟。自定义模拟结果不能签发验证。主对话必须通过真实型号及适用的联网回执验证，关联模块可在配置环境通过受控样例套件验证。真实语音加工测试关闭思考，单次最多 30 秒，主答按所选修订执行。预览与普通聊天共用适用的事实和承诺检查，原稿被拦时显示原因且最终气泡为空。测试不写用户消息、未读、关系、预约、记忆、通话或正式用量。

普通聊天首次领取同时冻结主答、文字、语音和记忆模板版本。执行器换手和历史裁剪保护在途引用，运行时仍复核发送与合成权限。共享记忆、预约、通话与外部 v1 协议保持独立。
