# Chat Emotion Data

- 文档 ID：`contract-chat-emotion-data`
- 权威状态：`canonical`
- 功能范围：`chat-emotion`
- 必读依赖：`contract-shared-conventions`
- 相关技术债：`TD-015`, `TD-016`, `TD-018`, `TD-019`, `TD-020`, `TD-023`, `TD-030`

### 表名：conversation_log


| 字段名                | 类型         | 必填  | 默认值    | 说明               |
| ------------------ | ---------- | --- | ------ | ---------------- |
| id                 | Integer PK | 是   | 自增     |                  |
| user_id            | Integer FK(users.id, ON DELETE CASCADE) | 是   | -      | `index=True`     |
| role               | String(20) | 是   | -      | user / assistant |
| message_type | VARCHAR(8) | 是 | text | 旧行为 text，另允许 voice。一个气泡一行。 |
| content | Text | 是 | - | 唯一内部正文。文字存原文，用户语音存最终转写，小梦语音存实际合成稿。各端按权限投影。 |
| emotion_label      | String(50) | 否   | NULL   | 用户消息情绪           |
| emotion_confidence | Float      | 否   | NULL   |                  |
| memory_injected    | JSON       | 否   | NULL   | **仅历史字段，已停用**：列保留，新 user 行恒 `null`；新链召回、选入与使用保护由独立结构记录，不回写此历史字段 |
| persona_risk_flag  | Boolean    | 是   | False  | 人格风险标记           |
| persona_risk_type  | String(50) | 否   | NULL   |                  |
| sort_seq           | BigInteger | 是   | 0      | 时间线排序（`index=True`） |
| reply_is_read      | Boolean    | 否   | NULL   | H5 或 Open API 的每个新成功入库的 assistant 气泡写 false。同账号任一端提交该气泡的回执后写 true。历史 NULL 回复在两端均视为已读，user 行保持 NULL。 |
| delivery_status    | String(32) | 否   | NULL   | user 行：送达/等待/失败等（与 `constants` 一致）；assistant 为 NULL |
| skipped_in_prompt  | Boolean    | 是   | false  | Q14：未进入本轮 Prompt 的 user 行 |
| round_id           | String(36) | 否   | NULL   | TD-016 / STEP-011：一轮内全部 user 行与**全部** assistant 行共用同一 UUID 文本（多气泡时为多行 assistant，每行独立 `sort_seq`）；旧数据可为 NULL |
| created_at         | DateTime   | 是   | utcnow |                  |

迁移 `v10g_chat_unread_001` 增加该可空列及两个未读查询索引：`conversation_log(user_id, reply_is_read, sort_seq)` 和 `agent_message(user_id, is_read, sort_seq)`。迁移保留既有主动消息的已读状态。

<a id="h5-usage-chat"></a>
#### H5 发起来访与成功轮

`h5_visitor_chat_fact` 在 H5 主动发言被业务受理时保存业务消息键、可信账号、设备、原事件及受理时刻。完成生成时只把成功轮号记到最终触发发言。统计通过原事件解析当前来访，对该来访不同成功轮去重。三条气泡仍为一轮，未读状态不影响成功。失败或无可靠来访的旧轮不计。分析事实保留 30 天，与待处理提交的七日清理分别执行。[主站报表](../observability-third-party/api.md#h5-usage-v1)

### 表名：emotion_log


| 字段名             | 类型                              | 必填  | 默认值    | 说明  |
| --------------- | ------------------------------- | --- | ------ | --- |
| id              | Integer PK                      | 是   | 自增     |     |
| user_id         | Integer FK(users.id, ON DELETE CASCADE) | 是   | -      | `index=True` |
| emotion_label   | String(50)                      | 是   | -      |     |
| confidence      | Float                           | 是   | -      |     |
| conversation_id | Integer FK(conversation_log.id, ON DELETE CASCADE) | 是   | -      | `index=True` |
| round_id        | String(36)                      | 否   | NULL   | 与本轮 conversation 对齐；旧数据可为 NULL |
| created_at      | DateTime                        | 是   | utcnow |     |

### 表名：user_short_term_emotion


| 字段名          | 类型         | 必填  | 默认值    | 说明                               |
| ------------ | ---------- | --- | ------ | -------------------------------- |
| id           | Integer PK | 是   | 自增     |                                  |
| user_id       | Integer FK(users.id, ON DELETE CASCADE) | 是   | -      | 每用户一行（`unique=True`）              |
| emotion_label | String(50) | 是   | -      | 短期情绪标签                           |
| confidence    | Float      | 是   | -      |                                  |
| payload       | Text       | 否   | NULL   | 可选 JSON 文本（ORM `nullable=True`）    |
| updated_at    | DateTime   | 是   | utcnow | `onupdate=utcnow`                |

<a id="chat-lifecycle"></a>
### 文字准入、提交与有限恢复的持久权威

本节登记已实现契约；2026-10-13本地Docker环境`local-docker:lxmfor`已完成S15清理/保留核验并开放epoch2，旧库及旧隔离分区已退役。实际版本、验证和保留风险见唯一STEP §3.39。

迁移 `v9e_chat_lifecycle_001` 接 `v9d`，新增下列八表，并增加 conversation_log `UNIQUE(user_id,id)`（`uq_conversation_user_id`）；启动不 create_all 迁移管理表。SQL user_state 锁、修订号、generation owner+epoch、dispatch 和原提交身份为权威。

generation/message 状态为 pending/success/failed/superseded；phase 为 admitted/running/commit_prepared/commit_unknown/reconcile_exhausted/terminal，dispatch 为 pending/claimed/done。原因允许 llm_failed、content_blocked、prompt_budget_exceeded、prompt_budget_unverified、deadline_exceeded、generation_superseded、execution_lost、commit_unknown、deadline_unverified、storage_unavailable、legacy_record、legacy_pending、id_conflict、expired。对外可观察的 unverified 是[只读状态投影](api.md#submission-status)，不能将未知强制写为终态。

准入新鲜 DB UTC 冻结 accepted_at、D=accepted_at+180秒与 timing_config_version。最终事务以新鲜DB时间及原owner/epoch/marker作CAS，在原D前决定success，assistant/emotion/消息关联/成功effect同事务保存；成功须有 round_id、commit_marker、decision_at<D 和 atomic_decision 证据。D前权威成功不因迟到ACK降级。正常ACK后、异步会话退出前同步通知原worker注册效果；未知ACK仅由原marker独立主库锁读确认合法成功后，在观测写及退出await前通知。不能因未知重新生成或盲重发。

SQL lease默认15秒、每5秒续租且不越D；observer仅观察，取消只释放自身等待。失败/作废不得落成功assistant、派Step6或改新代。startup/周期 scan_once 消费持久dispatch，1～4 pending亦可恢复；远端已开始而owner丢失不自动重播流。核实有限、一次告警；依赖耗尽后只有确证新准入可重开扫描，GET、重复请求或回滚不重置原 exhausted/D。

`ChatLifecycleEffect`按 owner_kind/owner_id/effect_kind 去重，owner_kind 为chat/future，state为pending/running/done/failed/unverified；锚定成功后Step6/post_success派发，效果状态与业务终态分开。辅助观察/收尾失败不能反转成功，不承诺新增完整异步历史重放平台。

H5 AppShell新增的是客户端装配与恢复：页面草稿/滚动快照与原提交索引分离，按当前身份隔离；headers等待或SSE读取中离页不重发POST，不改变原until、generation、revision或exhausted。旧→新→旧以及隔离后端重启仅核实原提交。没有本次新增表/字段/迁移；持久业务权威仍为本节既有SQL规则。客户端唯一行为说明见[H5提交同步](../h5-app/chat.md#chat-submission-sync)和[API源码增量](api.md#appshell-delta-32)。

<a id="chat-timing"></a>
### 服务端计时与保留参数

`chat_timing.TIMING` 固定 deadline_seconds=180，版本为 `chat-lifecycle-v1:` 加参数摘要；非法值拒加载。各环境变量用下列 uppercase 名称，不开放调大业务D。

| 环境变量 | 默认 | 有效范围 |
|---|---:|---|
| TEXT_STATUS_RECONCILE_MARGIN_MS | 60000 | 10000～120000 |
| TEXT_LIFECYCLE_SCAN_INTERVAL_MS | 5000 | 1000～10000 |
| TEXT_LIFECYCLE_SCAN_BATCH_SIZE | 100 | 1～500 |
| TEXT_SUBMISSION_RETENTION_SECONDS | 604800 | 180+reconcile_margin_ms/1000～2592000 |
| TEXT_SUBMISSION_TOMBSTONE_SECONDS | 2592000 | retention_seconds～315360000 |
| TEXT_COMMIT_PREPARE_RESERVE_MS | 5000 | 1000～10000 |
| TEXT_SERVER_WAIT_MARGIN_MS | 10000 | 1000～30000 |
| TEXT_LOCK_LEASE_MS | 15000 | 1～30000 |
| TEXT_LOCK_RENEW_MS | 5000 | 1～lease_ms-1 |
| TEXT_STATUS_PROBE_TIMEOUT_MS | 3000 | 500～10000 |

客户端轮询/transport参数由[H5计时](../h5-app/chat.md#chat-client-timing)定义，只增加观察余量。物理表 below 不改变 H5/OpenAPI 原timeline结构。

<a id="chat-user-state"></a>
### 表名：chat_user_state

MySQL实际类型及ORM默认；`created_at/updated_at`若列出即继承自Dates，不能漏列。

| 字段 | 类型 | 可空 | 默认 | 约束/更新 |
|---|---|---|---|---|
| `created_at` | DATETIME(6) | 否 | ORM datetime.utcnow | — |
| `updated_at` | DATETIME(6) | 否 | ORM datetime.utcnow | onupdate=datetime.utcnow |
| `user_id` | INTEGER | 否 | — | PK; ForeignKey('users.id',ondelete='CASCADE') |
| `current_generation_id` | CHAR(36), ASCII/ascii_bin | 是 | — | — |
| `state_revision` | BIGINT UNSIGNED | 否 | ORM 0 / SQL '0' | — |

| 约束/索引 | 条件 |
|---|---|
| `fk_chat_current_generation` | FOREIGN KEY (user_id, current_generation_id) → (chat_generation.user_id, chat_generation.generation_id) |

<a id="chat-generation"></a>
### 表名：chat_generation

MySQL实际类型及ORM默认；`created_at/updated_at`若列出即继承自Dates，不能漏列。

| 字段 | 类型 | 可空 | 默认 | 约束/更新 |
|---|---|---|---|---|
| `created_at` | DATETIME(6) | 否 | ORM datetime.utcnow | — |
| `updated_at` | DATETIME(6) | 否 | ORM datetime.utcnow | onupdate=datetime.utcnow |
| `generation_id` | CHAR(36), ASCII/ascii_bin | 否 | — | PK |
| `user_id` | INTEGER | 否 | — | ForeignKey('users.id',ondelete='CASCADE') |
| `memory_router_trace` | JSON | 是 | NULL | 当前 generation 对应的可选路由观测 |
| `timing_config_version` | VARCHAR(64) ASCII/ascii_bin | 否 | — | — |
| `accepted_at` | DATETIME(6) | 否 | — | — |
| `deadline_at` | DATETIME(6) | 否 | — | — |
| `state` | VARCHAR(16) ASCII/ascii_bin | 否 | ORM 'pending' | — |
| `phase` | VARCHAR(24) ASCII/ascii_bin | 否 | ORM 'admitted' | — |
| `state_revision` | BIGINT UNSIGNED | 否 | — | — |
| `reason` | VARCHAR(64) ASCII/ascii_bin | 是 | — | — |
| `round_id` | CHAR(36), ASCII/ascii_bin | 是 | — | UNIQUE |
| `commit_marker` | CHAR(36), ASCII/ascii_bin | 是 | — | UNIQUE |
| `decision_at` | DATETIME(6) | 是 | — | — |
| `commit_observed_at` | DATETIME(6) | 是 | — | — |
| `commit_evidence_kind` | VARCHAR(24) ASCII/ascii_bin | 是 | — | — |
| `lease_owner` | CHAR(36), ASCII/ascii_bin | 是 | — | — |
| `lease_epoch` | BIGINT UNSIGNED | 否 | ORM 0 / SQL '0' | — |
| `lease_until` | DATETIME(6) | 是 | — | — |
| `dispatch_state` | VARCHAR(16) ASCII/ascii_bin | 否 | ORM 'pending' | — |
| `next_dispatch_at` | DATETIME(6) | 否 | — | — |
| `remote_started_at` | DATETIME(6) | 是 | — | — |
| `reconcile_until` | DATETIME(6) | 否 | — | — |
| `terminal_at` | DATETIME(6) | 是 | — | — |

| 约束/索引 | 条件 |
|---|---|
| `uq_chat_generation_user` | UNIQUE (user_id, generation_id) |
| `ck_chat_generation_state` | CHECK state IN ('pending','success','failed','superseded') |
| `ck_chat_generation_phase` | CHECK phase IN ('admitted','running','commit_prepared','commit_unknown','reconcile_exhausted','terminal') |
| `ck_chat_dispatch_state` | CHECK dispatch_state IN ('pending','claimed','done') |
| `ck_chat_evidence` | CHECK commit_evidence_kind IS NULL OR commit_evidence_kind = 'atomic_decision' |
| `ck_chat_success` | CHECK state != 'success' OR (round_id IS NOT NULL AND commit_marker IS NOT NULL AND decision_at IS NOT NULL AND decision_at < deadline_at AND commit_evidence_kind = 'atomic_decision') |
| `ck_chat_generation_reason` | CHECK reason IS NULL OR reason IN ('llm_failed','content_blocked','prompt_budget_exceeded','prompt_budget_unverified','deadline_exceeded','generation_superseded','execution_lost','commit_unknown','deadline_unverified','storage_unavailable','legacy_record','legacy_pending','id_conflict','expired') |
| `ix_chat_deadline` | INDEX (state, deadline_at) |
| `ix_chat_dispatch` | INDEX (dispatch_state, next_dispatch_at) |
| `ix_chat_reconcile` | INDEX (phase, reconcile_until) |

v9y_dialogue_router_001 添加组合索引 (accepted_at, generation_id) 及 (user_id, accepted_at, generation_id)。trace 按当前用户 generation、owner、lease_epoch、状态和有效期核验写入。记录路由、组装或中断阶段的配置版本、输入及历史的有序引用与摘要、受控原因、调用数、局部耗时及可得 usage。当前包成员标志反映入包时的选择。共享输入版本按拼接原文的 Unicode 字符偏移记录两端相同的半开区间，并记录回复模块是否带说明。查询历史 trace 时按其原渲染版本核验摘要。固定模块单独超限时，budget_measurement 记录该模块名、实计 token、模块上限及本轮总上限。部分记录只证明当时已发生的调用，未知最终值保留 null；合法跳过的查询次数可证为零。旧记录可为 SQL NULL，采集失败不影响聊天提交，最终状态取 generation。

<a id="chat-submission"></a>
### 表名：chat_submission

MySQL实际类型及ORM默认；`created_at/updated_at`若列出即继承自Dates，不能漏列。

| 字段 | 类型 | 可空 | 默认 | 约束/更新 |
|---|---|---|---|---|
| `created_at` | DATETIME(6) | 否 | ORM datetime.utcnow | — |
| `updated_at` | DATETIME(6) | 否 | ORM datetime.utcnow | onupdate=datetime.utcnow |
| `id` | BIGINT UNSIGNED | 否 | — | PK |
| `user_id` | INTEGER | 否 | — | ForeignKey('users.id',ondelete='CASCADE') |
| `operation` | VARCHAR(8) ASCII/ascii_bin | 否 | — | — |
| `request_id` | LargeBinary(512).with_variant(VARBINARY(512),'mysql') | 否 | — | — |
| `client_key_present` | BOOLEAN | 否 | — | — |
| `fingerprint` | BINARY(32) | 是 | — | — |
| `fingerprint_version` | INTEGER | 是 | — | — |
| `channel` | VARCHAR(16) ASCII/ascii_bin | 否 | — | — |
| `accepted_generation_id` | CHAR(36), ASCII/ascii_bin | 是 | — | — |
| `accepted_at` | DATETIME(6) | 否 | — | — |
| `expires_at` | DATETIME(6) | 否 | — | — |
| `tombstone_until` | DATETIME(6) | 否 | — | — |
| `record_state` | VARCHAR(12) ASCII/ascii_bin | 否 | ORM 'active' | — |

| 约束/索引 | 条件 |
|---|---|
| `uq_chat_submission_key` | UNIQUE (user_id, operation, request_id) |
| `uq_chat_submission_user` | UNIQUE (user_id, id) |
| `fk_chat_submission_generation` | FOREIGN KEY (user_id, accepted_generation_id) → (chat_generation.user_id, chat_generation.generation_id) |
| `ck_chat_operation` | CHECK operation IN ('send','resend') |
| `ck_chat_channel` | CHECK channel IN ('h5','open','internal') |
| `ck_chat_record_state` | CHECK record_state IN ('active','tombstone') |
| `ck_chat_active_submission` | CHECK record_state != 'active' OR (fingerprint IS NOT NULL AND fingerprint_version IS NOT NULL AND accepted_generation_id IS NOT NULL) |
| `ix_chat_retention` | INDEX (record_state, expires_at) |

<a id="chat-submission-message"></a>
### 表名：chat_submission_message

MySQL实际类型及ORM默认；`created_at/updated_at`若列出即继承自Dates，不能漏列。

| 字段 | 类型 | 可空 | 默认 | 约束/更新 |
|---|---|---|---|---|
| `created_at` | DATETIME(6) | 否 | ORM datetime.utcnow | — |
| `updated_at` | DATETIME(6) | 否 | ORM datetime.utcnow | onupdate=datetime.utcnow |
| `submission_id` | BIGINT UNSIGNED | 否 | — | PK |
| `conversation_id` | INTEGER | 否 | — | PK |
| `user_id` | INTEGER | 否 | — | — |
| `ordinal` | INTEGER | 否 | — | — |

| 约束/索引 | 条件 |
|---|---|
| `uq_chat_submission_ordinal` | UNIQUE (submission_id, ordinal) |
| `fk_chat_sm_submission` | FOREIGN KEY (user_id, submission_id) → (chat_submission.user_id, chat_submission.id) |
| `fk_chat_sm_conversation` | FOREIGN KEY (user_id, conversation_id) → (conversation_log.user_id, conversation_log.id) |
| `ix_chat_sm_message` | INDEX (user_id, conversation_id) |

<a id="chat-message-state"></a>
### 表名：chat_message_state

MySQL实际类型及ORM默认；`created_at/updated_at`若列出即继承自Dates，不能漏列。

| 字段 | 类型 | 可空 | 默认 | 约束/更新 |
|---|---|---|---|---|
| `created_at` | DATETIME(6) | 否 | ORM datetime.utcnow | — |
| `updated_at` | DATETIME(6) | 否 | ORM datetime.utcnow | onupdate=datetime.utcnow |
| `conversation_id` | INTEGER | 否 | — | PK |
| `user_id` | INTEGER | 否 | — | — |
| `effective_generation_id` | CHAR(36), ASCII/ascii_bin | 否 | — | — |
| `state_revision` | BIGINT UNSIGNED | 否 | — | — |
| `processing_state` | VARCHAR(16) ASCII/ascii_bin | 否 | — | — |
| `reason` | VARCHAR(64) ASCII/ascii_bin | 是 | — | — |
| `status_changed_at` | DATETIME(6) | 否 | — | — |

| 约束/索引 | 条件 |
|---|---|
| `fk_chat_ms_conversation` | FOREIGN KEY (user_id, conversation_id) → (conversation_log.user_id, conversation_log.id) |
| `fk_chat_ms_generation` | FOREIGN KEY (user_id, effective_generation_id) → (chat_generation.user_id, chat_generation.generation_id) |
| `ck_chat_message_state` | CHECK processing_state IN ('pending','success','failed','superseded') |
| `ix_chat_ms_generation` | INDEX (user_id, effective_generation_id) |

<a id="chat-generation-message"></a>
### 表名：chat_generation_message

MySQL实际类型及ORM默认；`created_at/updated_at`若列出即继承自Dates，不能漏列。

| 字段 | 类型 | 可空 | 默认 | 约束/更新 |
|---|---|---|---|---|
| `created_at` | DATETIME(6) | 否 | ORM datetime.utcnow | — |
| `updated_at` | DATETIME(6) | 否 | ORM datetime.utcnow | onupdate=datetime.utcnow |
| `generation_id` | CHAR(36), ASCII/ascii_bin | 否 | — | PK |
| `conversation_id` | INTEGER | 否 | — | PK |
| `user_id` | INTEGER | 否 | — | — |
| `ordinal` | INTEGER | 否 | — | — |
| `in_prompt` | BOOLEAN | 否 | — | — |

| 约束/索引 | 条件 |
|---|---|
| `uq_chat_generation_ordinal` | UNIQUE (generation_id, ordinal) |
| `fk_chat_gm_generation` | FOREIGN KEY (user_id, generation_id) → (chat_generation.user_id, chat_generation.generation_id) |
| `fk_chat_gm_conversation` | FOREIGN KEY (user_id, conversation_id) → (conversation_log.user_id, conversation_log.id) |

<a id="chat-resend-quota"></a>
### 表名：chat_resend_quota

MySQL实际类型及ORM默认；`created_at/updated_at`若列出即继承自Dates，不能漏列。

| 字段 | 类型 | 可空 | 默认 | 约束/更新 |
|---|---|---|---|---|
| `created_at` | DATETIME(6) | 否 | ORM datetime.utcnow | — |
| `updated_at` | DATETIME(6) | 否 | ORM datetime.utcnow | onupdate=datetime.utcnow |
| `user_id` | INTEGER | 否 | — | PK; ForeignKey('users.id',ondelete='CASCADE') |
| `batch_sort_seq` | BIGINT UNSIGNED | 否 | — | PK |
| `window_started_at` | DATETIME(6) | 否 | — | — |
| `expires_at` | DATETIME(6) | 否 | — | — |
| `accepted_count` | INTEGER | 否 | ORM 0 | — |

| 约束/索引 | 条件 |
|---|---|
| `ck_chat_resend_count` | CHECK accepted_count BETWEEN 0 AND 2 |
| `ix_chat_resend_expiry` | INDEX (expires_at) |

<a id="chat-lifecycle-effect"></a>
### 表名：chat_lifecycle_effect

MySQL实际类型及ORM默认；`created_at/updated_at`若列出即继承自Dates，不能漏列。

| 字段 | 类型 | 可空 | 默认 | 约束/更新 |
|---|---|---|---|---|
| `created_at` | DATETIME(6) | 否 | ORM datetime.utcnow | — |
| `updated_at` | DATETIME(6) | 否 | ORM datetime.utcnow | onupdate=datetime.utcnow |
| `id` | BIGINT UNSIGNED | 否 | — | PK |
| `user_id` | INTEGER | 否 | — | ForeignKey('users.id',ondelete='CASCADE') |
| `owner_kind` | VARCHAR(8) ASCII/ascii_bin | 否 | — | — |
| `owner_id` | CHAR(36), ASCII/ascii_bin | 否 | — | — |
| `effect_kind` | VARCHAR(32) ASCII/ascii_bin | 否 | — | — |
| `state` | VARCHAR(16) ASCII/ascii_bin | 否 | — | — |
| `attempts` | INTEGER | 否 | ORM 0 | — |
| `next_attempt_at` | DATETIME(6) | 是 | — | — |
| `lease_owner` | CHAR(36), ASCII/ascii_bin | 是 | — | — |
| `lease_until` | DATETIME(6) | 是 | — | — |
| `last_reason` | VARCHAR(64) ASCII/ascii_bin | 是 | — | — |
| `effect_date` | DATE | 是 | — | — |
| `completed_at` | DATETIME(6) | 是 | — | — |

| 约束/索引 | 条件 |
|---|---|
| `uq_chat_effect` | UNIQUE (owner_kind, owner_id, effect_kind) |
| `ck_chat_effect_state` | CHECK state IN ('pending','running','done','failed','unverified') |
| `ck_chat_effect_owner` | CHECK owner_kind IN ('chat','future') |
| `ix_chat_effect_pending` | INDEX (state, next_attempt_at) |

<a id="voice-model"></a>
### 聊天语音消息的数据与迁移

Alembic 在 `v11a_entry_seed_001` 之后顺序升级。启动时核对迁移，不用自动建表替代。旧消息保留排序、轮次和已读语义。仍有语音、对象引用、收听依据或计时记录等受保护数据时，不得通过降级丢弃。

| 修订 | 对象与写入边界 |
|---|---|
| `v11b_chat_voice_001` | `conversation_log.message_type`、唯一键 `(user_id,id,role,message_type)` 与 `chat_voice_message`。 |
| `v11c_chat_listening_001` | `chat_voice_listening` 存[本人收听依据](#voice-listening)。 |
| `v11d_chat_draft_001` | `chat_voice_draft` 以 `draft_id` 标识单次录音。 |
| `v11e_chat_intent_001` | `chat_send_intent` 按 `(user_id,request_id)` 保存首发意图。 |
| `v11f_chat_group_001` | `chat_group_attempt` 按 `generation_id` 保存原组与当代尝试。 |
| `v11g_chat_origin_001`、`v11h_chat_playback_001`、`v11i_chat_delivery_001` | 依次增加尝试的 `origin, playback, delivery`。 |
| `v11j_chat_view_001` | `chat_voice_message.transcript_viewed_at`，首次主动展开时间。 |
| `v11k_chat_timing_001` | `chat_group_attempt.timing` 可空 JSON，旧行为空，随尝试清理。 |
| `v11l_chat_admin_001` | `chat_voice_admin_grant` 保存环境、管理员、授予与撤销事由、版本及待补审计。`chat_voice_admin_audit` 留操作者、动作、对象引用、结果、时间、授权版本、票据与登录摘要和到期时间，不保留原文、可用票据或音频。 |
| `v11m_chat_meter_001` | `chat_voice_usage` 按 `(environment,kind,call_id,testing)` 去重。保存调用时间、对象引用、模型、结果、用量、有效性、耗时、地域、等级。 |
| `v11n_chat_alert_001` | `chat_voice_alert` 按环境、类型和受控引用去重，留复核人、时间与结论。`chat_send_intent.abandon_requested_at` 记录放弃请求，不能代替最终状态。 |
| `v11o_chat_cleanup_001` | `chat_voice_cleanup` 保留环境、归属、目标、位置、音频引用、触发及原授权、失效标识、维护批次、到期、状态、失败原因、尝试数和校验。撤权后仅按原授权重试。 |

<a id="voice-storage"></a>
#### 正式媒体与私有存储

`chat_voice_message.audio_id` 为 UUID 主键，`conversation_id`、`object_key` 各自唯一。复合外键 `(user_id,conversation_id,role,message_type)` 指向同一账号、同角色的正式语音，不级联丢失对象定位。`read_message_media` 按账号和消息读取，文字无音频。`format=mp3`，`byte_size, duration_ms` 为正数，`sha256` 为 64 位十六进制摘要。保存 `source, created_at`。用户录音为 16 kHz，小梦合成为 24 kHz。

用户的 `heard_at, voice_version` 必为空，小梦必须有音色版本，首次实际出声才写 `heard_at`。主动转文字写 `transcript_viewed_at`。两者都不更新 `reply_is_read`。[播放与回执](api.md#voice-media)

`VoiceStorage` 复用后端 OSS。随机生成标识，私有且不可覆盖上传至 `chat-voice/{env}/{user或assistant}/YYYY/MM/DD/{audio_id}.mp3`。核大小、元数据、私有性并完整回读核摘要，失败保留待核引用。访问仅代理读取。`availability/cleanup_status` 有效组合为 `available/none` 或 `revoked/pending`、`revoked/failed`、`revoked/deleted`。先提交撤销，再删存储。只有 HEAD 404 才确认删除，失败保留对象键，不恢复权限。[业务清理](admin-ui.md#voice-cleanup)与 [S15 维护](../memory-knowledge/api.md#voice-reset)分别执行。

<a id="voice-attempts"></a>
#### 草稿、受理与原组

- `chat_voice_draft` 绑定用户和原请求字节，记录终端、环境、识别引用与版本、配置版本、票据摘要与截止、样本数、PCM 摘要、转写、临时线索、私有对象、用量及清理时间。`receiving → recognizing → ready → bound` 为正常路径。完整超时可转 `retryable`，同一录音再上传。`rerecord/cancelled/expired` 均不受理。绑定后以 `bound_message_id` 定位正式消息。
- `chat_send_intent` 保存 `draft_id, audio_digest, prepared_at, window_until, expires_at`，无聊天正文。`accepted_generation_id` 和 `conversation_id` 同有同无，与 `abandoned_at` 互斥。受理语音必须有摘要。首次核实窗、草稿有效期和业务 D 分别判定。[输入协议](api.md#voice-admission)
- `chat_group_attempt` 记录 `user_id, group_id, anchor_sort_seq, operation, channel, trigger_message_id, previous_generation_id, closed_by_generation_id, requirement`。原组首序号沿用 `chat_resend_quota.batch_sort_seq`。`effective_trigger` 提供 T0 的有效操作、原请求和最后新输入依据。`origin` 由服务端受理时写入，`playback` 只记本代能力声明。
- `delivery` 将受限模型值、实际意愿、许可、收听依据和事件、可恢复性分开留存。`processing` 记路径、原因和调用数，`arrangement` 记来源、类型、语气和目标位置，`synthesis` 按位置与尝试记录结论和计量。`assets` 仅供内部待绑定资源使用。`final` 记气泡 ID、形式、目标满足情况、回退和提示，`terminal` 记失败细因与重试依据。原模型包只在本代暂存，非法大对象仅记类别。禁止将独白、原话、工具参数、临时文稿或音频地址写进审计或公开响应。
- `timing` 以 `chat_generation` 的受理和提交为准。T0 记录实际触发，T1 仅在有数据库时钟映射时估算发送到受理并记录误差。T2～T4 补充服务端阶段、每次合成、保存、回退、首次下发。T5～T7 分别核对首条、首语音、全部可用。只在同一页面单调时钟内做差，首次发送、有效点击、失败、暂停及重试分开。跨时钟、无语音等缺值不填零。不存正文、推理、凭据或音频。

<a id="voice-listening"></a>
#### 临时收听限制与来源

`group_origins` 只取本组实际入包的新发来源，复核账号、渠道、消息、首次受理时间与顺序。重试复用来源，自动输入、转述、显式引文、历史及重放不能作为新依据。仅凭 API Key 为 `open_key_only`，不得变更本人收听决定。

`chat_voice_listening` 的 `action_id, time_id` 分别外键关联同账号消息，按 `(user_id,basis)` 去重。记录 `group_ref, sources`、码点区间、可信渠道、动作和时间两组受理时刻及顺序、`action, time_kind, timezone_name, timezone_source, starts_at, expires_at, applied, outcome, checked_at`，不复制正文。未采纳的事件不覆盖已生效结论。

`apply_listening` 在账号锁内独立提交。`keep` 不改，`restore` 经核实才解除。`disable` 默认 30 分钟，普通续期取较晚截止。同组补时从原动作算，明确「从现在起」才从更正消息算。指定钟点取时间消息受理日，按本人指定、账号时区、北京时间依次选择，当前 User 无时区字段。过期不顺延。UTC 存储，`read_listening` 每次按起点包含、截止不包含判定。

<a id="voice-settings"></a>
#### 语音配置与凭据来源

生产分端人工放行沿用 `admin_config` 的 `chat_voice_manual_release_v2`。每次发布在同一事务更新生效版本和各终端方向的绑定摘要。全量兼容 V2 旧摘要，指定账号另绑定名单。回复绑定模型和模板依赖。人工许可与 `chat_voice_terminal_*` 验收凭据分离，关停后不能沿用旧许可。[放行与撤回](admin-ui.md#voice-config)

复用 `admin_config`，`chat_voice_config` 仅采信匹配环境的唯一生效非草稿版本。`schema_version=1`，`environment` 必填。`terminals` 按 `iphone_safari, ios_chrome, android_chrome, wechat, desktop_chrome` 分别设置 `recording, reply`。旧配置缺少的终端默认关闭。`mode` 为 `off`（默认）、`accounts`（非空、不重复的正整数账号）或 `all`。`enhancements` 默认空，可选 `gentle, comforting, happy, playful, cute, shy, sleepy`。拒绝自定义地址、明文密钥和验证状态。

`asr_resource=volc.seedasr.sauc.duration`，`tts_resource=seed-icl-2.0`。`asr_ref/tts_ref` 默认 `chat_asr/chat_tts`，仅显式选 `doubao_s2s` 才复用应用。后端从 `DOUBAO_CHAT_ASR_*`、`DOUBAO_CHAT_TTS_*` 或 `DOUBAO_S2S_*` 读取 `APP_ID` 和 `ACCESS_KEY`，不写入业务表和日志。只读已发布 `voice_call_config` 及所绑定的 `persona_ref`，核对配置版本、人格版本与摘要、音色 ID 和版本、语速、响度及增强能力，不补猜默认音色。凭据轮换后重验。[开放与证据](admin-ui.md#voice-config)
