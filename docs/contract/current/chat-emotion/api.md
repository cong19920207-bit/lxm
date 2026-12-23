# Chat Emotion Api

- 文档 ID：`contract-chat-emotion-api`
- 权威状态：`canonical`
- 功能范围：`chat-emotion`
- 必读依赖：`contract-shared-conventions`
- 相关技术债：`TD-015`, `TD-016`, `TD-018`, `TD-019`, `TD-020`, `TD-023`, `TD-030`, `TD-045`

<a id="chat-voice"></a>
### 聊天语音消息 v1.7

[H5 操作](../h5-app/chat.md) · [消息与媒体](data.md#voice-model) · [后台与计量](admin-ui.md) · [记忆写入](../memory-knowledge/api.md#ordinary-step6-extraction)

普通聊天的文字、语音使用同一用户、会话顺序、提交身份和成功轮。录音与小梦语音回复分别开放，关闭某个方向不删除历史。只对已登录的本人 H5 提供录音、播放和文稿接口。以下 HTTP 路径相对 `/api/chat`，用本人 Bearer 鉴权，私有响应禁止缓存。通话、主动消息和 [OpenAPI v1](../openapi/api.md#chat-voice-v1) 各沿用自己的协议。

<a id="voice-drafts"></a>
#### 查询能力与录音草稿

生产环境按请求的 User-Agent 核实终端。微信内置浏览器（`MicroMessenger/`）优先识别为 `wechat`。iOS Chrome（`CriOS/`）单列为 `ios_chrome`，独立于 iPhone Safari、安卓 Chrome 和桌面 Chrome。录音草稿的 `terminal` 不一致时拒绝创建，旧版 `voice_client.terminal` 不一致时不授予语音播放能力。正式开放前仅[生产单账号限时验收](admin-ui.md#voice-config)可供指定账号在支持的三端试用，不扩展正式账号范围。

生产[分端人工许可](admin-ui.md#voice-config)只覆盖已发布的终端、方向和账号范围，服务基线、私有回放、账号与设备要求继续执行。生产每个后端进程同时最多运行一个聊天语音 FFmpeg 任务，录音转码、音频解码和后台试听共用配额，排队计入每次处理原有的 5 秒上限。

| 方法与路径 | 输入、响应及约束 |
|---|---|
| `GET /voice/capabilities` | 返回 `version=1, config_version, terminal, can_record, can_reply` 和 `protocol=chat.voice.v1, format=pcm_s16le, rate=16000, channels=1, min_seconds=1, max_seconds=60`。按 User-Agent 识别终端，结合[实际配置、账号和验收凭据](admin-ui.md#voice-config)核对播放服务。未知终端两项均关闭。设备能力、知情和授权在录音时再查。 |
| `POST /voice/drafts` | 传 `client_message_id`（1～64 字符）、`terminal` 及严格布尔 `can_record, mic_authorized, notice_accepted, pressed`，四项均须为真。每账号每分钟最多 12 次，超限 `10103`。成功返回下列状态和 `ticket, ticket_expires_at, max_seconds`。 |
| `GET /voice/drafts/{draft_id}` | 返回 `draft_id, state, received_samples, expires_at, can_submit`。只读，不延长有效期。仅 `ready` 可提交。无权读取返回 404。 |
| `POST /voice/drafts/{draft_id}/retry` | 仅完整录音超时且为 `retryable` 时，由本人手动重传同一份录音，签发新票，复核原 PCM 摘要。无法核实或不能重传返回 `10110`。 |
| `DELETE /voice/drafts/{draft_id}` | 取消本人未绑定录音。退出或空闲 10 分钟同样回收。取消、重录和过期都不形成正式消息。 |

`WSS /api/chat/voice/drafts/{draft_id}/stream` 校验 Origin 及按顺序提交的两个子协议 `chat.voice.v1`、`ticket.<返回的 ticket>`。票据绑定账号和草稿，一次使用，有效 30 秒。握手拒绝关闭码 1008。凭据不得放在 URL。

1. 首帧为 `{"type":"start","format":"pcm_s16le","rate":16000,"channels":1}`。二进制帧前四字节为从 0 起连续递增的大端序号，其余为 1～3200 个小端有符号 16 位样本，最多 6000 帧。拒绝容器、断帧和超长录音。
2. `zone` 帧仅更新布尔 `inside`。`cancel`、在取消区结束均作废。正常尾帧为 `{type:"end",seq,samples,sha256,inside:false}`，核对总帧数、总样本数、原始 PCM 的 SHA-256 和 1～60 秒有效音频。断线不推定成功。
3. 识别服务按 200 ms 送音频并明确结束，尾包使用负序号。松手或录满后最多等 10 秒，同时要求客户端完整结束和供应方最终标记。只接收完整、非空且最多 2000 字符的转写，分句线索按时间去重并与正文分开。部分结果不能提交。识别尝试独立[计量](admin-ui.md#voice-usage)。

<a id="voice-admission"></a>
#### 首发准备、放弃和并发

- `POST /submissions/send/{request_id}/prepare` 使用[状态查询的编码](#submission-status)。文字传 `{}`，语音只传 `voice_draft_id`。返回 `operation, request_id, prepared_at, window_until, expires_at`。重复准备复用首次服务器时间。准备不写正式消息，不占回复额度。
- 首发与 `POST /submissions/send/{request_id}/abandon` 互斥。只在已准备、核实窗结束且身份仍有效时允许确认放弃。`abandon_state=accepted` 附原受理代及已有消息引用，`abandoned` 排除迟到提交并撤销未绑定草稿，`unverified` 保留待核实。`GET` 同路径只查结果。查无记录、录音超时、客户端倒计时都不能证明已放弃。
- 提交前验证本人完整私有音频、最终转写、内容安全和人格风险，账号锁内再核查并原子绑定。`GET /submissions/send/{request_id}` 可在生成期间确认 `accepted`。同一账号按当前有效代的不同待处理正式输入 ID 计数，最多 5 条。第六条 `10104`，不替换有效代。
- 补充输入仅能接替尚可打断的一代。锁内复核全部输入 ID 及顺序，重试中补充沿用原组要求，旧代不得结算。旧代若已过数据库截止、处于 `admitted/running` 且无提交标识，按超时终结后另建新组。正在提交或结果未知时先核实。已终结后新发另起组。

<a id="voice-projection"></a>
#### H5 正式气泡、历史与重放

`history.messages` 和 `timeline.items` 保留原角色或来源与排序。普通聊天行增加 `message_type` 和 `voice`。文字保留 `content`，历史中的 `voice=null`。语音删除 `content`，在 SSE 和状态结果中使用 `type=voice`。播放状态只从本人正式媒体读取，禁止附带转写、合成台词、对象键、外部地址或票据。

| 字段 | 含义 |
|---|---|
| `voice.audio_id, voice.duration_ms` | 播放标识和毫秒时长。媒体缺失或已撤销时标识为空，缺少时长时返回 null。 |
| `voice.playable, voice.transcript_available` | 媒体有效才可播放，另有非空正文才可转文字。 |
| `voice.is_listened` | 本人录音为 null，小梦语音根据首次已听回执返回布尔值。与 `is_read` 独立。 |
| `voice_fallback=true` | 标明技术原因导致的文字回退。普通文字不标记。 |
| `listening_notice=unconfirmed` | 收听要求未确认，随成功轮 `round_id` 返回。历史仅在包含该轮末条结果时附页级 `listening_notices:[{round_id,message_id,listening_notice}]`。 |

`GET /timeline` 可重复传最多 50 个 `heard_id`，取正式回复消息 ID。只在传参时增加 `listened_ids`。即使没有新消息，也按请求顺序去重返回所查范围内本人仍有效且已听的小梦语音。不命中不推断已听，不写回执。

<a id="voice-media"></a>
#### 播放、文稿与使用回执

下表路径相对 `/api/chat/voice/{audio_id}`。逐次核对本人账号、正式消息和有效媒体。所有响应为 `private, no-store`。

| 接口 | 行为 |
|---|---|
| `GET /play` | 返回同源相对 `url`、`ticket` 和 `expires_in=300`。独立签名密钥 `CHAT_VOICE_PLAYBACK_SECRET` 至少 32 字节，未配置时拒绝播放。 |
| `GET /audio` | 携带同账号 JWT 和 `X-Chat-Voice-Ticket`，支持单段 `Range`，交付字节前复验。200 全部或 206 部分音频。403 票据过期可刷新一次，404 越权或标识不符，410 本人媒体撤销，416 范围无效，503 服务暂不可用。 |
| `GET /transcript` | 读取现有 `{id,content,label}`，本人原声标「语音识别结果」，角色台词标签为 null。不重新识别。 |
| `POST /listened` | 只在小梦语音实际出声后确认，返回 `{id,is_listened:true}`。 |
| `POST /transcript-viewed` | 只在本人主动成功展开文稿后确认，返回 `{id,viewed:true}`。两类回执分别幂等，效果统计仅计正式小梦语音。 |

<a id="voice-timing"></a>
#### 回复与播放计时

`POST /api/chat/voice/timing` 按 `kind` 接收三类事件。`clock` 返回数据库 UTC 的 `sampled_at`。`reply` 以 `operation, request_id, generation_id, clock_id, page, outcome`、动作与阶段时刻核对受理代、成功轮及气泡形式。`play` 以 `audio_id, elapsed_ms` 核对正式音频归属。记录成功返回 `observed=true`，无匹配返回 404。计时不改变受理指纹、重试资格、已读、已听或计费。[阶段与缺值](data.md#voice-attempts)

### 模块：H5 对话（`/api/chat`）

#### POST /api/chat/send

- **所属端**：H5
- **鉴权**：Bearer
- `ChatSendRequest` 只传一种输入，文字用 `content`（1～2000 字符），录音用 `voice_draft_id`（小写 UUID）。`client_message_id` 最多 64 字符，文字可省，语音必须使用创建草稿时的非空原 ID。
- 发送和重试都可传 `voice_capability={version:1,can_play:boolean}`。旧字段 `voice_client={terminal,can_play}` 与它互斥。播放能力只对本代有效，不能取代授权、开放范围或验收凭据，不记录为用户偏好。
- **响应**：**非 JSON 信封**；成功为 `StreamingResponse`（`text/event-stream`）。SSE 事件（JSON 行）包括但不限于：
  - **`meta`**：`{"type":"meta","generation_id":"<uuid>","message_count":<N>}` — 首包（CP2）；客户端应丢弃与当前有效代不一致的流片段（与 TD-015 一致）；`message_count` 表示本轮回复包含 N 条独立消息气泡（§2.9.4）
  - **H5 实现说明（`frontend/pages/chat.html`）**：**表现层（2026-07-11，在 2026-05-23 沉浸底上改版）**：**`body.h5-skin.chat-immersive`**；全屏背景 **`#chat-bg-image`** 由 **`updateChatBackgroundEmotion`** 按 **`done.emotion.label`** / timeline **`emotion_label`** 切换（**`AVATAR_MAP`**，与 **`api.js`** 头像资源同路径）。顶栏三块胶囊（无整条毛玻璃底）：返回 → **`/pages/index.html`**；
    - **`.bar-profile`**（**`#chat-header-avatar`** 固定默认图 + 绿点 +「林小梦」+「在线」）；**`.bar-actions`**（朋友圈 **`icon-feed.png`** / 记忆星云 **`icon-memory-nebula.png`**，透明底、无文案）；**无** **`.more-btn`**。朋友圈：**`loadChatFeedBadge`** → **`GET /api/feed/badge`**，角标 = **`unread_reply_count + new_post_count`**；**`goChatFeed`** 跳转规则同首页（有未读回复带 **`?focus=unread_reply`**）。
    - 气泡：用户半透明紫白字、AI 白玻璃 + 左下紫菱形光点。底栏浮起玻璃 + handle（仅视觉）；**`#msg-input`** placeholder **`想和我吐槽什么…`**；**`#send-btn`** 启用 **`#7C5CFF`**（纸飞机图标），禁用 **`#D8D8DC`/`#8E8E93`**（**`h5-theme.css`** 对 **`.chat-immersive`** 不覆盖发送钮启用态）。**时间展示**：引入 **`/static/js/chat-time.js`**；**`parseMessageTimestamp`** 对无时区 ISO 按 UTC（补 **`Z`**）；
    - **`formatChatTime` / `shouldShowTimeStamp`** 自然日与文案按 **`Asia/Shanghai`**（当天 **`HH:mm`**、昨天/前天/周几/更早 **`YYYY/M/D HH:mm`**；**>5 分钟或跨北京自然日** 或首条显示；周一起算）。实时追加、历史分页及回复替换均按相邻消息分组，跳过“正在回复”占位，页与页交界沿用同一规则。消息行 **`data-created-at`**（timeline 用 **`created_at`**，发送用客户端时间）；**气泡内不显示时间**；流式槽位仅 **`.msg-content`**。**失败叹号** **`.msg-bang`** 在用户气泡左侧，flex 垂直居中（送达态业务不变）。
    - 文字与录音按用户操作顺序进入[共用队列](../h5-app/chat.md#voice-queue)。文字入队前防连点 300 ms。输入框保留 `enterkeyhint="send"`，输入法完成、键盘抬起及输入时同步按钮可用状态。
    - **发送键与键盘**：`#send-btn` 声明 **`type="button"`**；**`updateSendBtn()`** 按 **`trim`** 同步 **`disabled` 属性** 与 **`.disabled`** 类，禁用态样式背景 **`#D8D8DC`**、前景 **`#8E8E93`**，有内容时可点；**`setupSendBtnKeepKeyboard()`** 在 **`initChat`** 中注册 **`mousedown`** 与 **`touchstart`（`{ passive: false }`）** 监听，内 **`preventDefault`**，避免点击发送时焦点从 **`#msg-input`** 移到按钮导致移动端键盘自动收起；
    - 只消费匹配当前账号、页面及提交身份的状态。用正式消息 ID、有效代和修订核实送达，不批量标记整个窗口。`done.messages` 决定最终顺序、气泡和情绪背景。
  - `delta` 仅纯文字成功轮按 `message_index` 分段发送。含任一语音的整轮只发 `meta → done`，混排文字也不走增量。
  - `done` 返回 `round_id, messages, emotion` 和提交身份，按实际保存顺序返回[文字或语音气泡](#voice-projection)。
  - **`failed`**：`{"type":"failed","code":<int>,"message":"..."}` — 超时/LLM 失败、**Step5 对外 `messages[].content` 任一条内容安全拦截**（`code`**10101**，见 **STEP-012** / §9.1）等，**不**写入 assistant 行
  - **`obsolete`**：本连接对应代已被新输入作废
- **失败（未进入 SSE）**：`ApiResponse` JSON，包括原内容安全、队列、重发额度等拒绝。合法请求先持久准入、SQL 提交确认后消费原 dispatch；startup/周期扫描承担有限恢复。10104、重复请求及只读 GET 不重新派发、不续原 D，核实使用[原提交身份](#submission-status)。
- **语义摘要**：用户输入内容安全通过后 **立即** 写入 user 行（`delivery_status=pending_llm`）；打包调度 **防抖**（默认 500ms，配置 `CHAT_DEBOUNCE_MS`）；新主链回复调用按冻结运行 profile 及原 D 限制（见[召回消费](#m8-retrieval-consumption)），不改变通用/普通 Agent 超时配置；Step5 解析成功后 **先** 对 **`inner_monologue`** 与 **`messages[].content`** 逐条跑与入队前同款的 `check_content`（§9.1 / §9.3，见 **STEP-012**）：`inner_monologue` 违规仅日志并替换为空串；
  - 主答任一条内容安全违规，整轮失败，用户行标 `failed_blocked`，不加工、不写回复。通过后按[交付许可](#voice-delivery)处理。
  - 每个成功气泡一行 `assistant`，连续 `sort_seq`，共享 `round_id`。提交成功才异步派发成长、记忆和情绪任务。Step6 取 Step5 原稿，详见[普通聊天提取](../memory-knowledge/api.md#ordinary-step6-extraction)。
- **SSE 与后台 bundle 时限**：工作区新链以 SQL 准入时刻为起点固定 **180 秒**，Step1.5/检索各 **45 秒**并取原 D 较早者；真实改写单调用 **20 秒**、失败最多一次重试，回复、安全/5.5和提交均受原 D 限制，见[召回消费](#m8-retrieval-consumption)。服务端等待余量与客户端 transport margin 仅用于观察，不能延长业务 D。既有未切换部署的 120 秒等待属于旧环境事实，不能用于推定新链生效。
- **关联与权威**：conversation_log、emotion_log 与 [SQL lifecycle](data.md#chat-lifecycle)；generation owner/epoch/dispatch/终态由 SQL 决定，Redis 仅保留实际防抖、情绪等辅助用途。Step6 在确认成功后后台异步写四类记忆及原关系标量/Future；失败或作废不派发 Step6，后置收尾不能反转已确认成功。
- **状态**：已实现

H5 调用 `POST /api/chat/send` 可附 `visitor_reference={event_id, visitor_id}`，两项均为 UUID，指向本次登录发言的统计收件。缺少引用时仍按原业务契约受理。发言引用支持收件先于或晚于业务成功，最终可统计性取决于受理事实与当前来访身份一致。[统计绑定](data.md#h5-usage-chat)

#### POST /api/chat/resend

- **所属端**：H5
- **鉴权**：Bearer（**与 send 同域**；**禁止**管理端或 `/api/admin/` 代用户重发，L1）
- `ChatResendRequest` 带点击时的 `group_id, group_version` 以及 `client_resend_id`（最多 128 字符）。原 ID 重放先核对已有结果。新重试必须匹配[当前资格](#resend-eligibility)。
- 成功沿用 send 的 SSE。只重试原组，不插入新用户消息。失效或不匹配返回 `10107`，每组 60 秒最多受理两次，超额 `10105`。
- **状态**：已实现

#### GET /api/chat/history

- **所属端**：H5
- **鉴权**：Bearer
- **Query**：`page` int ≥1 默认 1；`page_size` int 1–50 默认 20
- `ApiResponse.data` 返回 `messages, total, page, page_size`。保留 `id, role, emotion_label, created_at`，正文与媒体按[气泡投影](#voice-projection)返回。
- **说明（H1）**：`messages[]` **不保证**包含 `delivery_status`、`sort_seq` 等送达字段；叹号恢复、与 Admin 列表对齐的送达态以 **`GET /api/chat/timeline`** 的 **`items[]`** 为准；history 与 timeline **能力可不一致**
- **关联表**：conversation_log
- **状态**：已实现

<a id="chat-unread"></a>
#### 聊天未读与逐条回执

登录后，`GET /api/chat/unread` 返回本人聊天的 `{count, first_unread, latest_unread}`。每个锚点为 `{source, id, sort_seq}`，其中 `source` 取 `assistant` 或 `agent`，序号使用十进制字符串。总数为零时两个锚点均为 `null`。每条主动消息计一条。H5 与 Open API 共用同一账号的未读状态。两端发送或重发后，每个新成功入库的普通回复气泡各计一条。接收发送结果、重放请求、查询状态和拉取历史都保留未读，只有显式单条回执更新该气泡。用户发言、通话卡片及失败回复均不计入。

聊天页通过 `GET /api/chat/unread/status` 核对已加载气泡。查询参数 `assistant_id` 和 `agent_id` 可重复，合计 1 至 100 个正整数。返回 `{unread:[{source,id}]}`，只列出请求中当前用户仍未读的消息。查询不改变阅读状态。

`POST /api/chat/messages/{source}/{id}/read` 仅确认当前用户的指定气泡，事务提交后返回 `{source, id, is_read:true}`。重复回执幂等。ID 不存在、角色不符或属于他人时返回业务码 `10111`。两张表可以有相同的数字 ID，因此所有定位、回执与去重都使用来源和 ID。主动消息与旧 `/api/agent` 接口共用同一个已读字段。[客户端阅读判定](../h5-app/api.md#chat-unread)

#### GET /api/chat/timeline

- **所属端**：H5
- **鉴权**：Bearer
- **Query**：`cursor` 向前加载更早的消息，`after` 向后加载严格大于该序号的消息，两者互斥。`limit` 取 1–50，默认 20。`pending_reload` 默认 false。两种方向都按序号升序展示，序号超出 JavaScript 安全整数范围时，客户端使用额外的 `sort_seq_text`。
- **响应**：`ApiResponse`；`data`: `{ items: [...], next_cursor, has_more }`
- **`items[]`（消息来源）**：`source`, `sort_seq`, `id`, [正文或语音](#voice-projection), `created_at`, `emotion_label`, **`delivery_status`**, **`skipped_in_prompt`**, `is_read`, `trigger_type`（H5 的 assistant 与 agent 行返回布尔 `is_read`，user 与 call 返回 null。仅 agent 有 `trigger_type`）。
- **`delivery_status` 取值**与 **`backend/constants/__init__.py`** 中单点常量一致（示例：`delivered`、`pending_llm`、`failed_timeout`、`failed_error`、`failed_blocked`），**不在**契约全文复制枚举表（J2）；**多气泡**：同一 `round_id` 下可有 **多条** `source=assistant` 行，按 `sort_seq` **升序**即为气泡展示顺序（与 SSE `done.messages` 下标一致，STEP-011）
- **只读恢复投影**：timeline GET 不仲裁、恢复或修改聊天业务状态。持久 dispatch 的 startup/周期有限扫描见 [SQL lifecycle](data.md#chat-lifecycle)；原请求状态核实见 [SubmissionStatus](#submission-status)。
- **assistant / agent 行**：`delivery_status`、`skipped_in_prompt` **键存在且值为 `null`**（A1）
- **关联表**：conversation_log, agent_message
- **状态**：已实现

<a id="voice-timeline"></a>
#### H5 通话卡片时间线扩展

H5调用内部get_timeline时固定`include_calls=True`；**include_calls不是公开Query参数**。增加source=call，复用同一sort_seq排序，item增加`call_id,duration_seconds,call_status,summary_status,call_summary`；其他来源这五字段为null。call_summary仅在ready、未过期、未删除时可读；摘要稍后完成只更新原卡片，不新增sort_seq。危机资源以`crisis_resource`安全投影加入，不泄露隔离原文；其他项目为null。

响应no-store。首次拉取含pending摘要时前端3秒后只补拉一次，使用pending_reload标记；用户后续滚动按正常cursor分页，不无限轮询。Open v1 聊天时间线保持[原十字段协议](../openapi/api.md#voice-compatibility)，通话卡片和资源卡通过[语音记录接口](../openapi/api.md#voice-openapi)单独读取。语音接口与状态见[语音契约](../realtime-voice/api.md#h5-ui)。

#### 部署与网关（对话 SSE）

- **Nginx**：仓库 `nginx/nginx.conf` 的 **300 秒**为代理 idle timeout，不是整轮业务 D。新链整轮固定180秒，服务端等待余量与 H5 transport margin 见[计时参数](data.md#chat-timing)及[客户端配置](../h5-app/chat.md#chat-client-timing)。此前基于旧120秒等待的130秒建议不作为新链有效上界；这些源码/配置事实不代表本轮部署或业务开放。

##### 环境与通用 LLM HTTP 超时

- **配置**：环境变量 **`LLM_TIMEOUT`**（秒），由 **`backend/config.py`** 的 **`get_llm_timeout_seconds()`** 读取；**代码默认值 45**（与 **`LLM_TIMEOUT_CHAT`** 默认对齐）。本地/部署时在项目根目录 **`.env`** 中设置（模板见 **`.env.example`**）；**`backend/config.py`** 在 import 时对 **`项目根目录/.env`** 执行 **`load_dotenv`**。
- **语义**：单次 HTTP 上限作用于 **`httpx` 请求**；同一调用仍可能经 **`llm_client.chat_sync` 内最多 3 次 POST**（`LLM_MAX_RETRIES=2`）+ **1s / 2s** 退避。
- AI 日记、管理后台配置发布前人格测试集和 `llm_client.chat_stream` 使用通用超时。
- **Step6 记忆提取**独立读取 `STEP6_THINKING_MODE`（默认 `disabled`，可选 `low`）和 `STEP6_TIMEOUT_SECONDS`（默认 60 秒，范围 1～80 秒）。普通聊天、OpenAPI 和预约主动消息在提取前一次读取，配置无效时直接记录失败。每次模型调用同时限制 HTTP 等待和请求总耗时，关闭客户端内部重试。编排器首次失败后等待 0.5 秒再试一次，每轮至多发出两次提取请求。Step5 回复设置独立生效。[任务状态与原因](../memory-knowledge/api.md#step6-effect-status)
- **P0–P4 主动消息（与上条区分）**：**`agent_service._call_llm_for_agent_prompt`** → **`chat_with_step5_parse`**，显式传入 **`get_llm_timeout_chat_seconds()`**（默认 **45s**）；**不**走 **`generate_with_fallback`**。本轮未改其回复模型、超时或兜底行为。
- **新链的有界调用**：H5/OpenAPI/Step8 的真实 Step1.5 改写按冻结 profile 限单调用20秒及最多一次失败重试；新主链回复按原冻结 profile 和 D。该局部例外不修改本节通用 `LLM_MAX_RETRIES`、普通 Agent 或其它模型调用配置，见[召回消费](#m8-retrieval-consumption)。

---

<a id="voice-decision"></a>
### 普通聊天回复与收听许可

普通聊天 H5 和 v1 从本次领取的 Step5 生效正文派生 `chat-voice-1.7.1`，保留版本、原版与派生版摘要、兼容判据。共享正文和其他业务入口不改。兼容旧版不产生发布资格。[模板版本与测试](../persona-prompt-world-state/api.md#ordinary-prompts) · [输入预算与裁剪](../persona-prompt-world-state/data.md#dialogue-shared-context)

- 本轮按正式输入顺序组装，历史轮只读，按已完成轮及关联媒体计算近十轮频率。保留完整入包历史、正文及必需 ID，辅助坐标仅来自实际入包消息。预算紧张先舍弃辅助坐标、代拟和事实提示，记录裁剪原因。缺少必要定位说明时关闭合成，必需输入放不下仍按预算失败。辅助提示不进入召回和历史。
- 识别线索只在执行上下文中使用。本人末句明确否定尾段识别情绪，或明确开心、悲伤与末段相反时，整条丢弃线索，其他消息独立处理。保留原转写，不猜测新标签、不重识别、不改变记忆。处理结束清除临时分句。
- 本组本人明确指令按顺序核对最后改口，可分在多条消息。评价文字效果、录音输入、朗读内容里的「只」均不能决定回复形式。混发指定台词和可复制文字分列，书面材料保留可用文字。申诉材料分别核对提交与截止、否定与更正，不能从提交记录推定附件、来源、截图或处罚。拦截范围受[两项独立开关](#chat-reply-checks)约束。

| Step5 输出 | 约定 |
|---|---|
| 原业务字段 | `inner_monologue, messages, relation_change, future, emotion, knowledge_expand` 保留。全部正文放在 1～5 条 `{type:"text",content}` 原稿，坐标不能代写正文。 |
| 意愿与选择 | `voice_request` 为 `auto/prefer_voice/voice_only/text_only/unknown/conflict`，冲突可附 `conflict_voice_request`。`reply_mode=text/voice`，语音分支要求布尔 `need_voice_processing`，可带 `speech_style`，默认自然。 |
| 收听动作 | `listening_state_action=keep/disable/restore`。持续禁听或恢复提供 `trigger_message_id, trigger_span`。禁听另有 `time_kind=default/duration/until`，后两种另给 `time_message_id, time_span`。单次文字要求不改变长期状态。 |
| 指定目标 | `voice_targets[]` 包含 `message_id, span, kind=verbatim/requested, draft_positions`。历史引文另给 `source_message_id, source_role, source_span` 或标 `source_status=unresolved`。区间按单条 Unicode 码点从 0 起左闭右开，稿位从 1 起。ID 原则上为正整数，校验也接受等值、无前导零的 ASCII 十进制字符串，最大为有符号 64 位正值，保留类型异常。 |

服务端保留受限原值，另以本人来源、完整引文、目标位置和本轮实际能力核实意愿。只继承同组要求。账号与有效代加锁后分别核对动作和时间的来源、顺序、正文、指代及区间，先提交[收听结论](data.md#voice-listening)，交付失败不回滚。解除未经确认时仍限制语音。重复依据不再执行，不得承诺未经核准的状态或时长。

<a id="voice-delivery"></a>
#### 加工、合成与提交

1. **选择分支**　`direct` 直读、`process` 语音加工、`text` 文字、`d3` 技术回退、`status` 仅提示和 `failed` 失败互斥。服务端不代选语音。文字按原开关与双路抽样，语音只按主答判断，不用文字开关。出站前短事务领取本代一次加工机会。语音加工关闭思考，最多 `min(30 秒, 剩余时间 − 17 秒)`，不足不调用。Step8 不变。
2. **校验整稿**　文字沿用六段模板和消息数组，语音返回含 `messages` 数组的对象，至少一条语音，文字项仅含 `type,content`，语音可加 `speech_style`。有已核实目标时必须附 `target_map`，键与目标逐一对应，无目标时省略。原始结构、内容安全、语义、收听承诺和位置均要核对。指定只读部分时通过 `only_target_audio` 约束目标，分条、合读及混排逐项核准。不得朗读其余文字、书面材料或链接。错拆合或任一加工项无效都整份作废，重新核对整份原稿。原稿不能安全拆开时不得整段照读，只有已许可文字才可保留。
3. **核对原句**　逐项按指定位置比对，允许首尾空白与不影响读法的停顿。整张目标表缺失只允许从单条可信指令和唯一原文、完整稿位独立核验。历史须由当前本人指令指向实际可读的唯一发言人、消息和出现位置，合成前及提交时均复查。引用的旧承诺或旧禁令不影响其他位置和当前状态。原稿逐字不符报 `verbatim_mismatch`，禁止借文字或技术回退交付。来源不明或失权为 `history_unresolved`，只提示「请重新发一下要逐字朗读的原句」。
4. **逐条合成**　`final_script` 仅返回核准台词。每代一次领取，按位置及尝试号核对资格、剩余时间、资源与锁定音色。自然、未指定、冲突或未验证的语气用 `seed-tts-2.0-standard`。每次只提交一句已核准台词和当前快照。仅开启且验证匹配的语气用 `seed-tts-2.0-expressive`，通过固定 `additions.context_texts` 设置，禁止传情绪标签或对话上下文。增强已明确结束且符合可降级条件才可再试一次 Standard，未知结果不重播。
5. **整轮提交**　仅完整、经 FFmpeg 解码核准、非静音且已私有保存的成功项可交付。单条最多 30 秒，按顺序累计最多 60 秒，超限项剔除，封闭后迟到结果不补发。`commit_success` 在同一事务复查有效代、许可、来源、目标、限制、时长、音色及资源，按顺序绑定消息。仅明确的能力、超时、合成或存储等技术原因可按 D3 回退文字。有效禁听按文字许可处理，只收语音且冲突时仅返回状态。提交未知先核实，未引用的资源待清理。
6. **失败与提示**　被拦的原稿不合成、不发原稿、不派发成功后置任务。开启事实校验时，`unsupported_fact, reminder_claim, extra_commitment` 分别指无依据断言、提醒和额外代办，整轮失败沿用 `llm_failed`，客户端为 `model_invalid`。原稿与预览使用同一检查。H5 返回 `failure_reason, failure_message, can_resend, retry_denied_reason`，必要时附 `failure_note`。内容拦截、冲突、历史或来源缺失、执行丢失及被替代的代不允许原组重试。其他情形仍按[当前资格](#resend-eligibility)裁决。

H5 与 OpenAPI 的发送及合格重发在执行领取时冻结已发布 Step 5 的正文、回复模型、思考开关及强度、联网策略和版本。同一轮在首次模型请求之前遇到执行器换手时，通过领取记录恢复原版本。历史清理保留尚可由新执行器接手的版本。之后新发起的轮次读取新的生效配置。生成前按该型号官方计数并复核预算，实际请求显式传 `thinking.type=enabled|disabled`。指定强度时发送 `reasoning_effort`，允许联网时发送 `web_search_options={}`，搜索由供应方按需决定。关闭联网时省略该参数。同一模型适用于生成和对应的官方分词。Turbo 上下文上限为 256K token，并受业务预算和输出预留约束。路由跟随项独立取环境型号。需要查询时用新 Lite 关闭思考改写，落库后异步 Step 6 使用新 Lite 和润色前的原始 Step 5 消息。客户端按各自入口接收气泡及重试资格。

<a id="chat-reply-checks"></a>
##### 普通聊天回复校验开关

后台「聊天语音消息 → 开放与发布」通过 `GET /api/admin/chat-voice/config` 读取两个独立开关。未配置时两项均为 `enabled=false`、`version=0`。H5 和 OpenAPI 普通聊天在首次领取时冻结各自的值。执行器换手沿用本轮记录，后续新轮次读取最新配置。

| 校验 | 读取字段 | 写入接口 | 配置键 |
|---|---|---|---|
| 普通聊天事实校验 | `data.fact_check` | `POST /api/admin/chat-voice/config/fact-check` | `chat_fact_check_enabled` |
| 语音加工一致性校验 | `data.voice_consistency` | `POST /api/admin/chat-voice/config/voice-consistency` | `chat_voice_consistency_enabled` |

`super_admin` 和 `tech_ops` 可提交布尔值 `enabled` 和该项当前整数 `version`。旧版本拒绝更新。实际变更时写入 `admin_config`，该项版本递增并记录操作。其他有查看权限的角色只读。两项开关均独立于语音草稿、验收和发布。

- 事实校验开启时检查文字及语音原稿、加工结果和回退内容，拦截缺乏依据的事实、虚假提醒及额外承诺。关闭时跳过这三类回复拦截。
- 语音加工一致性校验开启时比较 Step5 原稿与 Step5.5 语音加工稿。触发 `changed_content` 时丢弃加工稿。用户明确要求听整轮普通闲聊，未指定局部、分条或文字，且每条原稿都安全、可朗读并且不含需复制的信息或书面材料时，可按原顺序逐条合成原稿。其余场景沿用原回退规则。
- 关闭语音加工一致性校验后，语音加工仍由 Step5 按轮选择。跳过上述原稿比对，措辞、时间及数字可能变化。文字润色的抽样开关 `step5_5_enabled` 和文字稿的一致性校验不受影响。
- 内容安全、收听权限、真实预约写入、指定逐字朗读、链接原样交付和气泡结构检查始终保留。两项校验的准确性改进见 [TD-045](../../../tech-debt/active/chat-emotion.md#td-045)。

<a id="m8-retrieval-consumption"></a>
### 新文字链的同源召回与 Prompt 消费

本节登记已实现契约；2026-10-13本地Docker环境`local-docker:lxmfor`已完成S15清理/保留核验并开放epoch2，旧库及旧隔离分区已退役。实际版本、验证和保留风险见唯一STEP §3.39。

H5 与 OpenAPI 在同一 generation/lease 冻结本轮包、配置与可见上下文，依路由决定跳过或进入检索。Step8 沿原窗口直接检索。需查询时按原身份和总截止完成改写、召回、重排及选入。`run_pipeline/execute_memory_retrieval` 消费单次冻结配置；`RetrievalResult` 保留 `config_snapshot_id/queries/routes/rewrite_deadline/retrieval_deadline`。改写及检索各45秒，截止取阶段起点+45与原D较早者；四路Step2共享截止并预留候选收口时间。单改写调用20秒、临时失败最多一次重试，250ms退避包含在预算内；鉴权、永久故障和非法输出不重试，迟到结果拒绝。正常、改写降级、单通道失败及 rerank 故障分别呈现，成功重排路保持有效门槛，有可信候选但重排未完成的路融合，无可信候选的路为空。

内部入口须匹配有效 environment/epoch/target fence；`allow_isolated` 仅允许明确 isolated 环境。M4 单独实施时尚未接业务入口的历史边界，已由 M6 实际 `chat_memory_pipeline/step8_memory_pipeline` 接线取代；这不等于业务部署激活。声明运行 environment 时 HTTP/WS/scheduler 冻结同一上下文，SQL flush（含隐式 autoflush）与DML在同事务核 fence；旧 epoch、maintenance 或缺上下文拒写。未配置 environment 不自动开启部署级维护协议，新 writer 仍须显式 activation，具体来源/维护围栏见[记忆接口](../memory-knowledge/api.md)。

每路按自身 final_top_k；角色三路按 character_global→character_private→character_knowledge 逐名次轮转，user 独立预算。计数覆盖整条正文、标题、标签和分隔符，首条放不下即停该路；总超限沿原裁剪优先级，角色逆成功选入序删尾，保留前缀且不补位。最终身份/代/当前正文核验失效时，同路后缀一并淘汰，重新渲染及计数。候选正文是数据，控制字符及模块分隔符转义；标签与 key:value 由可信 metadata 得出，ID/归属保留结构化 DTO，不将正文/Prompt 放入 repr 或日志。[Prompt 结果与身份结构](../memory-knowledge/data.md)不以候选命中替代最终选入。

`reserve_prompt` 在SQL最终核验、持久 claim 和原 D 下重计数，返回 `use_claim_id/use_deadline_at`。`GuardedModelClient.send` 核原 claim、模型及预算，使用原 datetime D 与 monotonic D 较早者；body.complete 后持久确认 handoff，无合法原预留结果不得发送。普通聊天 H5 和 OpenAPI 的 Step5 主模型单次调用最多 90 秒，Step8 预约消息生成最多 60 秒。两者都受原 D 扣除 5 秒提交预留的时限约束。对同一持久使用凭据只做一次模型发送，响应超时沿原生成失败或核实流程处理。上下文、检索、回复、安全/5.5及提交均受原D约束；回复模型及人格保持原冻结 profile。诊断只消费同源读取/改写/召回/重排/选入，不调用回复模型、不触发Step6、不写聊天业务状态，诊断操作与历史规则见[记忆后台契约](../memory-knowledge/api.md)。

`PromptBuilder.build_memory_prompt` 返回结构化结果。后台旧 Prompt Test 固定走 `build_legacy_mock_prompt -> str`，保留当前/草稿/override、原角色、原回复模型及 len 文本语义，不调用真实索引；三个只读预览不启用外部调用或业务写，不能由客户端借 mock 开关豁免真实候选身份。普通 Agent 保留原 helper/读取算法。

Step6 在提取模型调用前冻结 writer；`upsert_step6_vectors` 返回 `{counts,items}`，源确认即计源成功，索引 pending 由独立 IndexWorker 恢复；BM25故障不能导致重新提取或重复关系副作用。原11字段、Step5原回复输入、成功后异步边界、标量写回和同 Key 覆盖保持，回执唯一结构见[记忆写入接口](../memory-knowledge/api.md)。

成功历史轮含该 generation 实际入包的用户消息与本轮全部回复。旧记录按完整 round_id 或已闭合的连续段归轮，按 sort_seq/id 确定顺序，排除失败、未闭合及当前包。文字润色沿用原上下文，Step6 按[当前窗口与候选边界](../memory-knowledge/api.md#ordinary-step6-extraction)执行；公开入参、幂等、取消和成功后处理沿用各入口协议。[冻结上下文](../persona-prompt-world-state/data.md#dialogue-shared-context)

<a id="chat-idempotency"></a>
### 准入身份与重复请求

`chat_service.submit` 经 `chat_lifecycle.admit` 原子保存可信 user、operation、原 request ID、源消息/序号、额度、承接代及 dispatch；锁内归属/窗口使用 current read 并刷新 ORM，避免锁前 RR 旧快照。SQL 提交确认后派发。身份以同用户+operation+原Unicode字节确定，不按 H5/OpenAPI/API key 拆域，不 trim ID。H5 `client_message_id`≤64、`client_resend_id`≤128；OpenAPI 可选 Idempotency-Key 同限。普通文字的空串 ID 合法，缺失或 null 时生成内部 UUID。文字首发指纹 v1 取已受理的去首尾空白正文，语音 v2 绑定草稿 ID 和已验证音频摘要。同ID同输入只读复用原次，异输入10109；不新增 user、扣额度、换代、重复LLM或续 D。resend 冻结原消息集合且不新增user；原2次/60秒额度不因重复请求刷新。

SQL 准入 accepted_at 冻结180秒及计时版本；最终成功决定、提交未知、lease/dispatch 与有限恢复唯一依据见[持久状态](data.md#chat-lifecycle)。10110/未核实期间不可盲重发，不按正文或时间猜请求身份。

<a id="submission-status"></a>
### GET /api/chat/submissions/{operation}/{request_id}

鉴权为原 Bearer 用户，只读 `ApiResponse.data`。operation 为 send/resend；路径 request_id 为 `b64.`+原 UTF8 的规范无填充 base64url（空ID为 `b64.`），非法身份422。OpenAPI 同源定义见[其路由](../openapi/api.md#submission-status)，仅可信 user 自身可读。

| 字段 | 类型/含义 |
|---|---|
| operation / request_id | 原操作与未编码原ID字符串 |
| admission_state | accepted / not_found / expired / unverified |
| processing_state | pending / success / failed / superseded / unverified；not_found/expired 为null |
| status_reason | 有效原因或null；枚举以[SQL状态](data.md#chat-lifecycle)为准 |
| state_origin | lifecycle / unavailable，未找到为null；消息历史投影另可 legacy |
| state_revision | 十进制字符串或null，不能转换为 JS 浮点数比较 |
| status_observed_at | 观察 UTC 时间 |
| accepted_generation_id / effective_generation_id | 原接受代与当前承接有效代，未知为null |
| accepted_at / original_deadline_at / effective_deadline_at | 原接受时间、原代D、当前有效代D，未知为null |
| reconcile_until / dedupe_expires_at | 原核实截止与身份保留截止，未知为null |
| source_messages | 原请求按 ordinal 排列的 `{source:'user',id,sort_seq:<十进制字符串>}`，语音附受限媒体字段。 |
| carried_messages | 有效代实际承接的输入，有序返回，不覆盖原请求来源。 |
| pending_message_ids / capacity_revision | 当前待处理正式输入 ID 与十进制容量修订，旧版不得覆盖新版。 |
| result | 成功为 `{round_id,messages,emotion}` 及适用的收听提示，其他为 null。气泡含 `id,sort_seq,type,is_read` 及[对应内容](#voice-projection)。 |
| can_resend | 后端原窗口/额度/活动代判断；未知一律false |

读存储失败输出 unverified/storage_unavailable/unavailable，空源/结果且不可重发；过D或lease未知也不伪造成功/失败终态。GET不仲裁、不恢复、不写业务状态。原记录墓碑为expired，与not_found及读取未知分开。

<a id="chat-sse-state"></a>
### SSE 与历史状态投影

H5 纯文字回复轮中，每个已保存气泡的最后一个 `delta` 带 `completed_message:{id,sort_seq}`，其中序号为十进制字符串。已取得提交状态时同时携带 `is_read`，即使重放同一个请求，已经确认的气泡也保持已读。H5 和 Open 提交状态查询的 `result.messages[]` 同时返回当前 `is_read`。原 meta.message_count、delta.message_index、done.messages/emotion 及 failed/obsolete 保留。

meta/done 增 `operation/request_id/source_messages/accepted_generation_id/effective_generation_id/effective_deadline_at/reconcile_until/state_revision/can_resend`；身份已核实时另带 carried_messages、pending_message_ids 和 capacity_revision。delta 增 generation_id/state_revision；done 增 round_id 与已保存 assistant id/sort_seq。成功 messages 仍以最终入库气泡为真相，不预铺空气泡；旧代/低修订不能覆盖新代。H5 的消息身份与有界等待消费见[客户端同步](../h5-app/chat.md#chat-submission-sync)，Open 成功仍为 messages/emotion/round_id，原 timeline 十字段不扩展。

Admin既有历史先按原规则计数/分页，再按(conversation或agent,id)批量投影；仅user行增加 processing_state/status_reason/state_origin/state_revision/status_observed_at。origin 可 lifecycle/legacy/unavailable，assistant/普通agent不造user状态；原角色、日期、分页、sort_seq不变，GET只读。后台页面、权限及手动刷新唯一见[后台契约](../admin-security-accounts/api.md#memory-admin-history-state)。

<a id="resend-eligibility"></a>
### GET /api/chat/resend-eligibility

Bearer 用户只读。返回 `can_resend, message_ids, state_origin` 及可核实的 `pending_message_ids, capacity_revision`。有候选时给出 `group_id, group_version`。仅当前未关闭失败组、输入均为 `failed_timeout/failed_error`、终态可重试且未耗尽额度才允许重试。存储未知返回 false、空集合及 unavailable。POST 在账号锁内复查。禁止后台代理重发。

<a id="client-timing-operation"></a>
### GET /api/chat/client-timing

Bearer用户只读 `ApiResponse.data` 为 `chat_client_timing.CLIENT_TIMING` 的配置投影，不写 SQL/Redis、不调用模型。字段、范围及客户端消费唯一见[H5计时](../h5-app/chat.md#chat-client-timing)；返回 timing_config_version/server_timing_config_version。非法参数在 chat router/真实main装载时拒绝，不延长原业务D。

## AppShell 源码增量（2026-10-23）

仅同步客户端生命周期与原提交恢复；以下不增加端点、请求字段、数据库字段或新的重试资格。服务端持久权威和绝对截止仍按[数据契约](data.md#文字准入提交与有限恢复的持久权威)。

<a id="appshell-delta-32"></a>
### SSE与历史状态投影/原提交恢复

原文字提交完整身份/时间/代次/revision/exhausted在旧→新→旧保留；headers等待或流中离页不重发POST，不延期、不重置已耗尽核实。隔离后端重启进一步验证实际客户端保留原提交，服务结果受控。
