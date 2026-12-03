# Life Feed Api

- 文档 ID：`contract-life-feed-api`
- 权威状态：`canonical`
- 功能范围：`life-feed`
- 必读依赖：`contract-shared-conventions`
- 相关技术债：`TD-032`, `TD-033`, `TD-034`, `TD-035`, `TD-036`, `TD-037`
- 最近同步：2026-12-02，三入口配图、追溯、试跑、用量及角色。

> 当前鉴权与响应以本文「Feed 可选鉴权与访客只读态」为准。列表、置顶、单帖详情和页头可匿名读取，互动和已读上报须登录。

### 模块：H5 朋友圈 / 生活流（`/api/feed`）

> 鉴权见下方逐接口约定。响应 `{"code":0,"data":{},"message":"success"}`。路由：`backend/routers/feed.py`。
> **与对话主链**：v1 **无** Feed/世界观注入 Prompt；感知 IM 与 P0–P4/Future **业务零耦合**，仅共用 `agent_message` + `sort_seq` + 未读角标 API。

#### GET /api/feed/list

- **Query**：`cursor`（可选，上一页返回的 `next_cursor`）、`size`（默认 20，上限 50）、`stable_cursor`（默认 false）。新版 H5 从首轮起传 true，按北京发布时间、ID 双倒序翻页。双字段游标为 `ISO时间~ID`，非法值返回业务码 10001，仅有下一条时返回续页游标。旧调用省略参数时继续使用纯时间游标，满页仍返回末帖时间。
- **过滤**：`scheduled_publish_time<=feed_now()` · `is_visible=1` · `generation_status='ready'` · 历史窗 `feed_history_visible_range`（相对 `feed_now()`）。视频还须有明确提交的公开版本、就绪任务及已核验的四项媒体。详情、可见置顶、角标及新帖广播复用公开可见条件，置顶或替换不会重新计作新帖。
- 响应为 `{posts, next_cursor}`。逐帖字段及访问身份见下方「公开帖子字段」。
- **约定**：评论**仅当前用户**私有；`scheduled_publish_time` 为北京墙钟 ISO（无 `Z`）；`city` 来自 `feed_post.city`（可空串）；`display_comments` 为计算字段；命中且 `actual_publish_time IS NULL` 懒惰写回
- **状态**：已实现

#### POST /api/feed/enter

- **写** `users.last_feed_entered_at=feed_now()`；`data` 含 `anchor_comment_id`、`anchor_post_id`（最近一条本人可见的未读回复及其帖子，无则均为 null）。
- **状态**：已实现

#### GET /api/feed/badge

- **`data`**：`{ has_new, new_post_count, unread_reply_count }`
- **`has_new`**：存在已到点可见帖且（`scheduled_publish_time > last_feed_entered_at` 或从未进入）
- **`new_post_count`**：同上口径条数；**从未 enter** 时固定 `0`（此时若有可见帖仍可 `has_new=true`）
- **`unread_reply_count`**：仅计当前用户未隐藏评论上的未读 LXM 回复，且该帖仍符合列表的公开可见条件。
- **H5**：首页未读胶囊 / 底栏新动态；聊天角标 = `unread_reply_count + new_post_count`；有未读回复跳转 `?focus=unread_reply`
- **状态**：已实现

#### GET /api/feed/config/header

- **`data`**：`{ header_bg_url, header_avatar_url, signature, display_nickname }`（缺省回落 `life_feed_config`）
- **状态**：已实现

#### POST /api/feed/{post_id}/like

- 幂等点赞；真实新增时 `real_likes+1`；**先 commit 点赞事务再** `await like_aware_service.on_like_hook`（TB-LF-009）
- **响应**：`{ user_liked: true, display_likes }`
- **状态**：已实现

#### DELETE /api/feed/{post_id}/like

- 幂等取消；`real_likes-1`（`AND real_likes>0`）；**不撤回**已触发感知 IM
- **状态**：已实现

#### POST /api/feed/{post_id}/comments

- **Body**：`{ content, reply_to_lxm? }`（content 1~200；同帖 30s 频控；内容安全）
- **响应**：`{ comment_id, created_at, gen_status, reply_to_lxm }`
- **首次评论**：原子抢占 `has_ever_commented_feed` → `due_at=utcnow()+30s`；否则按关系档延迟（`comment_reply_delay_{stage}_{min|max}`，stage∈stranger/friend/intimate/**soulmate**）
- **`reply_to_lxm`**：仅展示标记；LLM-05 仍单条必回、无历史评论注入
- **状态**：已实现

#### GET /api/feed/events（SSE）

- **鉴权**：Query **`token`**（EventSource 无法带 Header）；`text/event-stream`；15s heartbeat 注释行
- **事件**：`{"type":"feed_new","delta":<本轮新帖数>}`；断线不补历史
- **状态**：已实现

#### POST /api/feed/comments/{comment_id}/read

- 写 `lxm_reply_read_at`（幂等）；越权 **`code=10506`** `ERR_FEED_COMMENT_FORBIDDEN`
- **状态**：已实现

#### POST /api/feed/{post_id}/read

- 校验可见+到点（`feed_now()`）后 `read_aware_service.on_feed_read`
- **状态**：已实现

#### 错误码（10500 段）

| code | 常量 | 说明 |
|------|------|------|
| 10500 | `ERR_FEED_POST_NOT_FOUND` | 不存在、未到点、未就绪、隐藏或已超出历史窗口。点赞、撤赞、发评、帖子阅读和 Open 详情使用列表的可见条件。 |
| 10501 | `ERR_FEED_POST_HIDDEN` | 管理员隐藏（预留） |
| 10502 | `ERR_COMMENT_EMPTY` | 评论为空 |
| 10503 | `ERR_COMMENT_TOO_LONG` | 超过 200 字 |
| 10504 | `ERR_COMMENT_RATE_LIMIT` | 30s 内重复评论 |
| 10506 | `ERR_FEED_COMMENT_FORBIDDEN` | 无权操作该评论 |
| 10507 | `ERR_COMMENT_IDEMPOTENCY_CONFLICT` | Open 评论使用相同请求键提交了不同请求。接入见[日记和朋友圈 Open API](../openapi/api.md#feed-diary-openapi)。 |
| — | `ERR_CONTENT_SAFETY_VIOLATION` | 内容安全（全局码） |

#### 感知 IM 服务约定（非独立 HTTP）

| 服务 | 要点 |
|------|------|
| `agent_aware_service` | 独立表排队；60s 轮询；落 `agent_message`（`action_score=0`）+ `allocate_sort_seq`；**不**走日上限 8 次 / 30min / 黑名单 / action_score |
| `like_aware_service.on_like_hook` | 同帖去重 → 特殊档（CAS 占位，入队失败回滚计数）→ 常规 30%；Prompt `prompt_p07`；节点 `llm_06` |
| `read_aware_service` | 多帖取最近一条；点赞后抑制；**用户级冷却**（`read_aware_user_cooldown_hours`，默认 6h，按入队 `created_at` 滚动，窗口内最多 1 条 `READ_AWARE`）；特殊档 `prompt_p14` / 常规 `prompt_p08~p11`；节点 `llm_07`；特殊档计数同 CAS+回滚 |
| `feed_sse_service` | 单进程内存注册表（v1 单实例） |

#### 定时任务（APScheduler · Asia/Shanghai）

| 触发 | 任务 | 说明 |
|------|------|------|
| 周日 23:00 / 23:30 | `weekly_outline_task` / `_retry` | LLM-01 |
| 每日 00:20 / 00:30 | `daily_scenes_task` / `_retry` | LLM-02 当日场景 |
| 每日 00:45 | `daily_her_universe_task` | LLM-03 |
| 每日 01:00 | `daily_feed_publish_task` | LIFE001 |
| 每 15s | `feed_image_recovery` | 扫描未收尾的正式配图批次及已受理的文本试跑；沿用各自的冻结输入 |
| 每 30s | `comment_reply_poll_task` | LLM-05（`due_at` UTC） |
| 每 60s | `agent_aware_poll_task` | 感知队列消费（`due_at` UTC） |
| 每 30s | `feed_new_broadcast_task` | SSE：`ready+visible+scheduled<=feed_now()+sse_broadcasted=0` |

手动：`python -m backend.tasks.life_feed_task <task_name>`

#### DeepSeek、方舟、历史 WebUI 与存储（生活流）

| 项 | 约定 |
|----|------|
| DeepSeek 超时 | 全局默认 **90s**（`DEEPSEEK_DEFAULT_TIMEOUT`，仅 llm_01/02/04 未传 timeout 时走此值）；retry=2，退避 2s/4s；llm_03/05/06/07 业务层显式仍为 **45s**；thinking 保持开启；与豆包超时互不影响 |
| 正式配图 | 方舟同步直连与批次 WebP 路径见[配图批次与逐图结果](data.md#feed-image-batch-v15)。 |
| 旧 Liblib WebUI | `templateUuid` + `generateParams`；selfie 含 `sourceImage/strength/resizedWidth/resizedHeight`，配置键为 `liblib_*`。历史每次 `imgCount=1`，多图逐张生成，旧对象键为 `lxm/posts/{post_id}/{seq:02d}.webp`。 |
| Redis | `liblib_stats:{YYYYMMDD}`；`active_config:{key}`；DeepSeek 复用 `llm_stats` / `llm_response_times` |

#### 关系档映射（代码常量）

`RELATIONSHIP_STAGE_MAP`：`0→stranger` · `1→friend` · `2→intimate` · `3→soulmate`（知己）。唯一来源：`backend/constants/life_feed_config.py`。

#### H5 `feed.html` 展示口径（摘要）

独立 HTML 回退页沿用下表布局。AppShell 的日期、城市、正文和图片布局见 [AppShell Feed 挂载与服务器真值](../h5-app/api.md#appshell-delta-13)。

| 项 | 约定 |
|----|------|
| 路由 | `/pages/feed.html`；`?focus=unread_reply`；与 index/chat/memory 互通 |
| 时间 | `scheduled_publish_time` 按北京墙钟字符串解析 |
| 城市 | 左列弱化定位 + 城市名（无天气） |
| 评论角标 | `display_comments`；发评本地 +1 |
| 落款 | `reply_to_lxm=false`→「我：」；`true`→「我回复 林小梦：」；LXM「林小梦回复 我：」 |
| 话题 | 正文单 `#` 着色（兼容 `#话题#`）；不单独渲染 `hashtags[]` 行 |
| 进页 boot | `#feed-boot-loading`；渐进 alpha/blur；8s 硬超时；哨兵延后挂载（TB-LF-010） |
| SSE 提示条 | 「林小梦更新了 N 条动态」= **新帖** delta，**不是**评论回复未读 |
| 已读 | 回复曝光 0.6 上报；卡片停留 3s；观察器须 observe **自身** `.feed-item` |
| 列表 UI | 同日左列合并、meta 行左时间右展开。竖向单图和竖视频共用 4:5 画框，横向内容沿用横向布局。置顶、预览与首页取图见[H5 展示契约](../h5-app/api.md#feed-pin-video-v8)。 |

---

### 当前口径：Feed 可选鉴权与访客只读态

> 本节取代上方迁移原文中的 H5 Feed 鉴权、list/header 响应和访客页面行为；其他 Life Feed 业务规则保持不变。

#### H5 用户端鉴权边界

| 方法与路径 | 鉴权 | 说明 |
|------|------|------|
| `GET /api/feed/list` | 可选 Bearer 用户 JWT | 完全缺少 `Authorization` 时返回公共 Feed；有效 token 保留登录用户语义 |
| `GET /api/feed/pins` | 可选 Bearer 用户 JWT | 按运营保存顺序过滤可见帖，返回 `{posts, total}`，空集合为 `[]` 和 0。独立于时间流分页。 |
| `GET /api/feed/posts/{post_id}` | 可选 Bearer 用户 JWT | 返回同形单帖，可直读后页原帖。隐藏、未到点、超窗或未提交的版本不可读。 |
| `GET /api/feed/config/header` | 可选 Bearer 用户 JWT | 完全缺少 `Authorization` 时返回公共 Header；有效 token 返回同一公共配置 |
| `/api/feed` 其余端点 | 必填用户 JWT | 常规端点使用 Bearer，`events` 使用 Query `token`；包括 enter、badge、events、点赞、评论与已读接口，未登录不开放 |

- 可选鉴权只把“完全没有 `Authorization` 请求头”视为匿名。
- 只要 `Authorization` 请求头存在，空值、非 Bearer scheme、空 Bearer、伪造/过期 token 或封禁用户均返回 HTTP `401`，不降级为匿名。
- 该例外不改变共享鉴权约定，也不代表存在游客身份或游客会话。

<a id="feed-public-post-v8"></a>

#### 公开帖子字段

列表、置顶与详情共用一种帖子结构。三种响应均为 `Cache-Control: private, no-store`，并带 `Vary: Authorization`。

- **列表响应 `data`**：`{ posts:[{ id, media_kind, is_pinned, content_text, hashtags, image_urls, scheduled_publish_time, emotion, city, display_likes, display_comments }], next_cursor }`
- `media_kind` 为 `image_text` 或 `video`。视频帖另有 `video` 对象，含 `media_version, video_url, preview_url, cover_small_url, cover_large_url, duration_ms, width, height, frame_mode, frame_position`。已知音轨信息时另含 `has_audio`。这四个 URL 指向当前已提交版本的独立资源。
- **登录用户条件字段**：每条 post 另含 `user_liked` 与 `comments:[{ id, content, reply_to_lxm, lxm_reply, lxm_reply_at, lxm_reply_read_at }]`。
- **匿名条件字段**：post 必须完全省略 `user_liked` 和 `comments`，不得以 `false` 或空数组占位；服务层不查询按当前用户绑定的 `FeedLike` / `FeedComment`。
- **约定**：`display_comments` 为基础展示数加当前登录用户可见评论数，匿名时只含基础展示数；公共可见性、分页、时间/城市口径和 `actual_publish_time IS NULL` 懒惰写回保持不变。

#### GET /api/feed/config/header

- **`data`**：`{ header_bg_url, header_avatar_url, signature, display_nickname, home_city }`（缺省回落 `life_feed_config`）。

<a id="feed-passive-read"></a>
#### 原帖有效阅读

列表和详情使用原帖编号。原帖至少 50% 连续可见满 3 秒才确认一次有效阅读。失焦、转入后台或可见比例下降会中断计时。主站登录、主站游客及独立公开入口通过访客收件异步提交。登录业务已读仍只在已鉴权的原流程触发，公开网关只放行既有匿名公开读和受控统计写。统计按原帖、所选周期、设备及最终来访合并多次达标记录。[访问统计](../observability-third-party/api.md#h5-usage-v1)

#### H5 `feed.html` 访客行为

| 项 | 约定 |
|----|------|
| 访客初始化 | 读取公共页头、列表及置顶，点摘要时读取公开详情；不请求 enter/badge，不连接 SSE，不启动登录用户的业务已读观察器，不处理私有 `focus` 定位 |
| 访客交互 | 点赞和评论必须在任何临时 UI 变更或写请求前触发共享登录弹窗 |
| 登录恢复 | 在当前页恢复 enter、badge、私有列表、SSE 与观察器各一次；不自动重放登录前的写操作 |
| `401` 降级 | 背景读取清 token 并恢复访客态；主动写操作回滚本次临时 UI 后弹登录窗；不得在 DOM 保留私有评论 |

---

### 模块：管理后台 · 生活流（`/api/admin`）

> 前缀 `/api/admin`；Admin JWT；写操作落 `operation_log`；配置类写操作走草稿三卡点。路由：`life_plan_mgmt` / `worldview_mgmt` / `feed_mgmt` / `feed_comment_mgmt` / `agent_aware_mgmt` / `life_config_mgmt`。写失败业务码 **20053–20070** 见 `contract-shared-conventions`。

#### 朋友圈配图与正文来源（v1.5）

自动任务取当日就绪计划，按原时间窗及数量规则生成最终正文。自动任务、后台文字和后台 AI 分别记为 `scheduled/admin_text/admin_ai`，复用同一建帖、建批、配图和收尾逻辑。自动任务抽中零张或后台未勾配图时，以 ready 写帖子及来源事实。有图时在同一事务创建 generating 帖与正式批次。公开列表、置顶、详情沿用本文「公开帖子字段」及同一公开条件，正文编辑和配置发布保留原批次的输入。

**后台创建。** `POST /api/admin/feed/posts` 保留 `data.id`。`mode=upload` 接收最终正文 `content_text`；`ai_generate` 接收 `description`，先生成最终正文。可选 `image_enabled`、`selection=auto|manual`、`image_type`、`target_count`（整数 1～4）及 UUID `request_id`。勾选配图默认自动选型。人工模式须提供合法类型，已有图片和自动配图互斥。同账号同编号和同内容重放返回原帖，内容冲突 HTTP 409。旧 upload 请求按原来源处理，旧 AI 请求带合法类型时按人工模式走。响应另含 `created/batch_id/generation_status/image_status/current_stage/public/publication_state`。公开状态包括 public、scheduled、hidden、processing、unpublished。收到 ID 后可轮询追溯接口。

| 方法及路径（均在 /api/admin 下） | 输入、响应与权限 |
|---|---|
| GET `/feed/posts` | 在原分页上支持 `entry/branch/stage/has_record`，按当前正式记录先筛后分页。展示批次优先，解除图片关联后可回读最近正式记录。 |
| GET `/feed/posts/{post_id}/image-trace` | 可选 UUID `batch_id`。返回当前正文、公开状态、`formal/trials/image_debugs`、`origin/current/selected_summary/record` 和关联依据。记录含冻结输入、实际配置与尝试、提炼和选型、实际图像请求、用量、返回次序及逐图转存结果。`formal_totals` 按本帖全部正式批次返回 `manual_retries/failed_batches`，分别计已受理的手动重试批次和已关闭且结果为 images_failed 的批次。无可追溯来源或正式批次的旧帖此值为 null。仅重试生图的 `reused_text` 指向同帖来源链中最近一次执行文本阶段的正式批次（首次或全流程重试），提供已保存路由和提炼的状态、模型及结果。所选批次自身的阶段与调用仍保存在 `record`。`can_retry_image/image_retry_reason` 和 `can_retry_pipeline/pipeline_retry_reason` 分别说明所选批次两种重试的可用状态及原因。旧帖无历史时 record 为 null。只返回本帖批次，越帖 404。 |
| POST `/feed/posts/{post_id}/image-trials/preview`、POST `/feed/posts/{post_id}/image-trials` | `purpose` 必填，`source_batch_id/target/image_type` 可选。预览读取冻结正文、张数、类型、场景与草稿；受理返回独立试跑标识，在后台执行选定的文本阶段。使用同帖追溯接口查结果。原 N=0 只可试跑路由，分支须匹配类型及张数。旧 AI 须有既有创建日志或旧生成图片类型作证，取当前正文及明确试跑张数。仅上传、视频或来源未知帖不能发起。 |
| POST `/feed/posts/{post_id}/image-retry` | 传来源正式批次 `source_batch_id` 和 UUID `request_id`。当前正式批次已确认生图全部失败、原帖就绪且仍无图、已保存并提交过有效最终请求时，可受理一次仅生图的正式重试，返回新批次 ID 和状态。同一请求重放返回同一批次。当前来源变更或正处理时返回 409，缺少提示词或结果未确认时拒绝执行。 |
| POST `/feed/posts/{post_id}/image-pipeline-retry` | 超管和训练传同帖当前失败正式批次的 `source_batch_id` 及 UUID `request_id`。原帖就绪且仍无图，分类、提炼或生图已明确失败时可用。按受理时的当前正文、原场景、目标张数及选型方式，用生效配置重新执行配图，人工指定时沿用类型。响应、重复请求处理和并发互斥同仅生图重试。成功图片补回原帖，保留发布时间。 |
| POST `/feed/posts/{post_id}/image-request/preview` | 传本帖正式 `source_batch_id` 及 `template_source=active/draft`。复用成功的提炼结果渲染最终请求。返回 `payload/template_source/template_version/request_hash`。预览仅拼装请求，调用供应商的次数为零。 |
| POST `/feed/posts/{post_id}/image-request/debug` | 在预览输入上增加 UUID `request_id`、`expected_request_hash`、`expected_prompt`。可用 `prompt` 临时修改本次最终提示词。服务端核对预览，过期返回 409。成功受理后返回独立调试批次 ID，可按该 ID 回看请求和图片。正式重试、预览与调试仅超管和训练可用。 |
| GET `/feed/image-usage` | `page/size` 分页，响应 `has_more/list`。每条仅含 `batch_id/date/status/value/unit`，按首次提交 UTC 及批次 ID 倒序。四态与来源见数据契约。 |
| GET `/feed/image-provider-status` | 返回 `adapter_registered/target_models/target_watermark/last_success`。方舟适配器已装配时另含 `configured/transport/sizes/reference_source/reference_url/negative_state`。配置取实际环境，最近成功取当前库中有成功转存的方舟批次，只返回 UTC 时间和型号。 |

超管、训练、运营、观察者可读帖子列表与追溯；仅超管和训练可建帖、运行试跑。系统参数和用量允许超管、训练、技术运维、观察者读取。五用途配置沿用 `GET /life-config` 的既有权限，十个文本配置键和最终生图模板键 `prompt_feed_image_request` 返回 `active_version/draft_version`。保存草稿、丢弃和 CONFIRM 发布逐键授权及记日志。未认证 401，角色不足 403，字段格式错误 422。

#### 生活计划（`life_plan_mgmt`）

| 方法 | 路径 | 权限 | 说明 |
|------|------|------|------|
| GET | `/life-plan/outline` | 编辑 + ops 只读 | `week_start_date` 或 `plan_date` |
| POST/PUT/DELETE | `/life-plan/outline...` | 编辑 | categories∈词汇表；同日已存在报错 |
| POST | `/life-plan/outline/generate` | 编辑 | LLM-01 手动生成本周剩余日 |
| GET/PUT | `/life-plan/settings` | GET 含 ops；PUT 编辑 | home_city + life_ratio_*；PUT **仅草稿**，发布走 `/life-config/publish` |
| GET | `/life-plan/daily` | 编辑 + ops | 单日或 `start&end&page&size` |
| POST | `/life-plan/daily/{plan_date}/generate` | 编辑 | LLM-02 |
| POST/PUT/DELETE | `/life-plan/daily/{plan_date}/scenes...` | 编辑 | category 必须∈当日大纲；scenes&lt;2 不主动降级 gen_status |

#### 她的宇宙（`worldview_mgmt`）

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/worldview/snapshots` | 仅 `plan_date`→数组；无参或 start/end→分页 `{total,page,size,list}`（默认近 14 天） |
| GET/PUT/DELETE | `/worldview/snapshots/{id}` | 删被 feed 引用时 WARN，可含 `referenced_by_post` |
| GET/POST/PUT/DELETE | `/worldview/events...` | `core_attitude` 四选项以前缀写入 `event_view` |

#### 朋友圈内容（`feed_mgmt`）

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/feed/pins` | 四个可读角色均可查。返回整组 `{version, posts}`，每条含 `id, summary, type, scheduled_publish_time, status`，包含当前不可公开展示的成员。 |
| PUT / DELETE | `/feed/pins/{post_id}` | 追加到末尾／取消成员，重复设置同一状态保持原排序。新追加的帖子须已提交且就绪。 |
| PUT | `/feed/pins/order` | 提交 `{version, post_ids}`，须完整列出当前成员各一次。版本或成员不符返回业务码 20059。成功返回 `{version, post_ids}`。 |
| GET | `/feed/posts` | status∈all/visible/hidden/failed。视频有已提交版本后才进入本列表和总数 |
| GET/PUT | `/feed/posts/{id}` | 详情含 `post_version`、图片、话题、去重值和互动基数。普通编辑必须带当前 `version`，旧版本返回 HTTP 409，视频帖只能经替换编辑换片。 |
| DELETE | `/feed/posts/{id}` | **现状=下架**（`is_visible=0`）；真删未实现（TD-035）；UI 不提供删除钮 |
| PATCH | `/feed/posts/{id}/visibility` | `{is_visible:0/1, version?}`，提供版本时校验，显隐实际改变时递增帖子版本 |
| POST | `/feed/video/edits/{id}/uploads/{operation_id}/keep-selected` | 编辑角色显式沿用原视频。请求含草稿 `version` 和原视频 `media_version`，路径指向本次失败的上传。版本或选择已变化返回 409。成功只保存选择，发布仍须单独提交。 |
| POST | `/feed/posts` | 文字／AI 两种正文来源、配图意图与响应见本页「朋友圈配图与正文来源」。管理员 AI 正文跳过去重，新帖按原规则写评论基数 |
| GET/PUT | `/feed/config/auto-publish` | 系统页写入口只对超管和训练开放。既有服务端 GET 另允许 ops_admin 与 observer，tech_ops 不在该 GET 名单；PUT 仅保存草稿。 |

`POST /feed/video/edits` 与 `PATCH /feed/video/edits/{id}` 支持 `hashtags: string[]` 和 `emotion: string`。新稿默认空话题和「平静」，情绪最多 20 字。PATCH 省略字段时保留原值，传空数组清空话题，传空白情绪恢复默认。草稿列表及详情回传两项。首次成功提交（含定时）按手动图文规则带入常驻城市及提交日季节，并按发帖配置分别抽取点赞和评论基数、倍率；幂等重试及后续替换沿用原帖计数。

视频草稿列表和详情的 `upload` 指向已选媒体，`pending_upload` 表示正在接收的文件。选片被拒、收件中断或预留到期后，`failed_upload` 返回失败文件与操作 ID，`last_receive_error` 说明原因。即使原片已就绪，提交也返回 409，直至新文件就绪或运营明确沿用原片。申请上传时可带 `version` 校验草稿版本。

<a id="feed-video-admin-api"></a>

#### 视频编辑与提交

下表路径均相对 `/api/admin/feed/video`。读取沿用内容页四角色，写入仅限 `super_admin` 和 `ai_trainer`。

| 方法 | 路径 | 调用约定 |
|---|---|---|
| POST / GET | `/edits` | 用唯一 `request_id` 建新稿／列出可恢复草稿。重放同一建稿请求返回原编辑。 |
| GET / PATCH / DELETE | `/edits/{eid}` | 读取／带草稿版本保存变更字段／放弃编辑。关闭页面可重开草稿。 |
| POST | `/posts/{post_id}/edits` | 用 `request_id` 和当前帖子 `version` 建替换草稿，带入已发布内容及媒体。 |
| POST | `/edits/{eid}/uploads` | 提交 `operation_id, filename, size_bytes` 预留空间，可带草稿版本。空间不足返回 507，格式或大小不合规返回 422。 |
| PUT | `/uploads/{operation_id}/content` | 本次操作人发送原始二进制正文。以实收长度、容器、视频轨和时长校验入队，已受理操作重放返回原任务。 |
| POST | `/edits/{eid}/uploads/{operation_id}/retry` | 从原编辑、原媒体版本重试处理。收件失败后的沿用操作见上表。 |
| PUT / POST | `/edits/{eid}/uploads/{operation_id}/cover`、`/edits/{eid}/uploads/{operation_id}/cover/default` | PUT 上传封面原始字节，POST 恢复默认封面。两者均带查询参数 `version`。 |
| POST | `/edits/{eid}/submit` | 显式提交 `{request_id, version}`，校验编辑、帖子及所选视频和封面就绪状态。同一成功请求重放原结果。 |

提交返回 `post_id, edit_id, post_version, action, media_version, scheduled_publish_time`。`action` 为 `published`、`scheduled` 或 `replaced`。新稿需非空文案，空计划时间按立即发布处理，将来时间按到点公开，已过时间拒绝。替换时原子切换已提交指针，沿用原帖 ID、日期、互动与置顶位置。未就绪或版本冲突返回 409，草稿和原公开版本可重新读取。

#### 评论管理（`feed_comment_mgmt`）

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/feed/comments` | 筛 post_id/user_id/gen_status（含 hidden） |
| GET/PUT/DELETE | `/feed/comments/{id}` | DELETE=`is_hidden=1` |
| POST | `/feed/comments/{id}/regenerate` | LLM-05 补发，立即 queued |

#### 感知消息（`agent_aware_mgmt`）

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/agent-aware` | queue LEFT JOIN agent_message |
| GET | `/agent-aware/{queue_id}` | 含 extra_context |
| POST | `/agent-aware/{queue_id}/retry` | 重试 failed |
| DELETE | `/agent-aware/{queue_id}` | 不撤回已送达 IM |
| POST | `/users/{user_id}/aware/reset` | **仅 super_admin**；特殊档计数归零 |

#### 生活流配置（`life_config_mgmt`）

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/life-config?keys=` | 生效值+草稿；白名单校验；ops/tech 只读 |
| PUT | `/life-config/draft` | 保存草稿 |
| DELETE | `/life-config/draft/{config_key}` | 丢弃草稿 |
| POST | `/life-config/publish` | Body 增加可缺省的 `confirm_text`；进入发布前必须精确等于 `CONFIRM`，否则返回 `20021`；发布 + Redis + 5min 监控 |

`confirm_text` 不替代既有角色鉴权，也不是二次认证。现有 7 个前端发布入口均在共享 `showConfirmInput` 回调内显式发送 `confirm_text: "CONFIRM"`；取消或错误文本不会调用发布接口。草稿、生效版本、历史、回滚、Redis 发布流程与数据库结构保持不变。

**白名单**：`life_feed_config` 全部 `CONFIG_*` + life_ratio_* + 四档延迟键（`comment_reply_delay_*` / `like_regular_delay_*` / `read_regular_delay_*`，stage∈stranger/friend/intimate/**soulmate**）+ Prompt/图像映射 + DeepSeek 节点模型键。

#### GET /api/admin/stats/liblib

- Query `days`（1~30，默认 7）；读 Redis `liblib_stats:{YYYYMMDD}`
- 权限：`super_admin` / `ai_trainer` / `tech_ops` / `observer`（与 `stats.py` `_LIBLIB_READ_ROLES` 及本页 RBAC「observer 可读生活流 GET」一致）
- `data`：`{ days, daily:[{date,total,success,failed,points_used}], summary }`；Redis 异常可 `redis_error:true`

#### RBAC（生活流）

| 角色 | 权限 |
|------|------|
| super_admin | 全部读写；唯一可 reset 特殊档 |
| ai_trainer | 全部读写 |
| ops_admin | 只读朋友圈内容、评论、感知、生活计划和她的宇宙，可读 life-config。自动发布开关已有的页面与服务端读取差异见接口行。 |
| tech_ops | 只读系统参数、旧 Liblib 看板及方舟接入与用量；帖子详情与试跑历史沿用内容角色权限。 |
| observer | 全部已批准生活流 GET 只读；不可草稿、发布、回滚、生成、增删改、显隐、重试或重置 |

---
