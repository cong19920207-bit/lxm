# 林小梦 OpenAPI v1 接口

- 文档 ID：`contract-openapi-api`
- 权威状态：`canonical`
- 功能范围：`openapi`
- 必读依赖：`contract-shared-conventions`, `contract-chat-emotion-api`, `contract-agent-future-api`
- 相关技术债：`TD-030`, `TD-031`

<a id="open-v1"></a>
## 对外接口范围

2026-12-14 源码共 10 个模块、56 条 HTTP 路径、63 个方法与路径组合。聊天 7 项、主动消息 3 项、养宠 10 项、日记 2 项、朋友圈 12 项、BGM 1 项、记忆星云 1 项、[每日星语](#daily-star-openapi) 17 项、[关系](#relationship-openapi) 4 项、[语音](#voice-openapi) 6 项。另有 [2 条语音 WebSocket 路径](#voice-openapi-wss)。统计范围为 `/api/open/v1`，后台签发与轮换单列。实际可用范围取决于目标环境的后端版本和功能开关。

所有对外 HTTP 操作都需要 `Authorization: Bearer <API Key>`，已签发且仍有效的 Key 可用，服务端据此确定账号。语音 WebSocket 使用 HTTP 签发的短效单次票据。请勿把 Key 或票据放入网址、日志、截图或跳转 H5 的参数中。61 个 JSON 操作的响应先看 HTTP 状态，再看 `{code,message,data}` 中的 `code`，0 表示成功。401 表示凭证不可用，422 表示参数校验失败，503 可能为维护中或对应服务暂不可用。朋友圈事件流成功时返回 SSE，塔罗图片成功时返回 WebP。

在项目 Python 环境运行 `python -m scripts.export_openapi_v1 > openapi-v1.json`，可从当前应用导出仅含对外路径及其依赖字段的 OpenAPI JSON。对接时使用目标后端版本生成的文件。

### POST `/api/open/v1/chat/send`

- 鉴权：`get_current_user_by_api_key`
- Body：`OpenChatSendRequest` `{ "content": "1-2000" }`
- 成功 `data`：`{ messages, emotion, round_id }`。每个 `messages[]` 含 `id, sort_seq, type, content, is_read`，序号为十进制字符串，来自已保存的气泡。在请求身份保留期内，重放同一成功请求会返回原气泡 ID 和当前已读状态。过期标识清理后，用原键再次提交可能生成新回复并增加未读。[请求身份与提交状态](#submission-status)
- 业务码：10101/10102/10104/10108 等同 H5 规则
- 发送及合格重发均由服务端在该轮领取时确定已发布的正文、模型和思考模式。下一次发布或回滚只影响新开始的轮次。[文字轮次与模型](../chat-emotion/api.md#m8-retrieval-consumption)

<a id="chat-voice-v1"></a>
#### 普通聊天语音消息兼容

v1 仅接收原文字请求。发送、重发、提交核实及 `10110` 内嵌状态均按原字段重新构造，保留原请求身份、状态枚举及消息 ID。涉及 H5 语音时，回复项仍为 `type=text`，`content` 仅给「[语音] N秒」，按毫秒向上取整，时长缺失则给「[语音已失效]」。[十字段时间线](#voice-compatibility)采用相同占位。不得输出文稿、语音元数据、收听提示、草稿、票据或 H5 专用重试字段。内部正式正文和模型上下文不受占位影响。

仅有 API Key 的请求不能签发本人收听证据。新发明确只收语音时，按[交付许可与安全检查](../chat-emotion/api.md#voice-delivery)允许一次技术性文字回退，不合成。发生冲突时保留原失败路径。

### POST `/api/open/v1/chat/resend`

- **无 Body 参数**（空 POST），成功结果与 send 相同。
- 先按原身份重放。新重试仅在原受理依据仍在保留期、能唯一绑定当前失败组且原许可允许时开放。存在多组歧义、无法核准或原组只收语音时返回 `10107`，需要语音的重试提示切换到支持语音消息的聊天页。
- 10107/10105 等同 H5；`failed_blocked` 不可 resend（TD-030）

### GET `/api/open/v1/chat/timeline`

- Query：`cursor`、`limit`；`data`沿用Open v1原十字段/三来源投影（`timeline_read_service`），不继承H5语音扩展，见下方兼容边界。

### 聊天未读与逐条回执

以下接口从 API Key 确定账号，和 H5 共用同一份未读。账号内任一端确认一个气泡后，另一端下次查询即反映该确认。调用方在用户看到具体气泡后提交回执，预取时间线、接收发送结果和后台程序获取回复均保留未读。

| 接口 | 行为 |
|---|---|
| `GET /api/open/v1/chat/unread` | 返回 `{count,first_unread,latest_unread}`。总数包括普通回复和主动消息。 |
| `GET /api/open/v1/chat/unread/status` | 通过可重复的 `assistant_id` 和 `agent_id` 核对 1 至 100 个气泡，返回 `{unread:[{source,id}]}`。 |
| `POST /api/open/v1/chat/messages/{source}/{message_id}/read` | 按 `assistant` 或 `agent` 和消息 ID 确认一条，返回 `{source,id,is_read:true}`。重复提交成功，非本人、角色错误或不存在返回 10111。 |

时间线中的普通回复和主动消息返回布尔 `is_read`，用户发言返回 null。历史普通回复中未记录的状态按已读展示。[统一计数与回执规则](../chat-emotion/api.md#chat-unread)

### GET `/api/open/v1/agent/messages` · GET `/api/open/v1/agent/unread-count` · POST `/api/open/v1/agent/messages/{message_id}/read`

- `data` 与对应 H5 `/api/agent/*` 一致
- `messages` 按时间倒序返回本人未读主动消息，元素含 `id,trigger_type,content,action_score,created_at`。
- `unread-count` 返回 `{count}`，仅统计主动消息。按 `message_id` 标记本人消息已读，成功时 `data=null`，重复提交成功。

### Admin：GET/POST `/api/admin/users/{user_id}/open-api-key`

- `super_admin`、`ops_admin`、`observer` 可 GET。未签发时返回 `{enabled:false}`。观察员始终只看到 `enabled`。另两种角色在已启用时还可见 `key_prefix,created_at,last_used_at`。
- 只有 `super_admin`、`ops_admin` 可 POST。签发或轮换后一次性返回 `api_key,key_prefix,created_at`，操作日志记录 `create` 或 `edit`。权限见[后台角色契约](../_shared/auth-rbac.md)。

---

<a id="voice-compatibility"></a>
### 与H5语音时间线的兼容边界

`GET /api/open/v1/chat/timeline` 保留 `items/next_cursor/has_more` 和原有分页方式，每项仍为 `source,sort_seq,id,content,created_at,emotion_label,delivery_status,skipped_in_prompt,is_read,trigger_type` 十个字段。`source` 只含 `user/assistant/agent`。需要通话记录时，独立请求 [GET /api/open/v1/voice/calls](#voice-openapi)。客户端可按同账号 `sort_seq` 的整数值合并展示，两个接口分别使用各自的游标。序号不连续不代表漏消息。

<a id="relationship-openapi"></a>
### 关系 `/api/open/v1/relationship`

与 [H5 关系页](../relationship/api.md) 使用同一账号的等级、亲密值和成长记录。下面路径相对本节前缀。成功响应为 `{code:0,message:"success",data:...}`，带 `Cache-Control: private, no-store` 和 `Vary: Authorization`。服务端从 Key 确定用户，客户端不能指定其他账号、修改亲密值或领取奖励。

| 请求 | `data` 与使用方式 |
|---|---|
| `GET /status` | 列表或首页用 `level,level_name,growth_value,current_growth,next_threshold,progress_percent,silence_days,ai_current_emotion`。最高等级的 `next_threshold` 为 null。 |
| `GET /detail` | 关系页用 `level_info,growth_info,milestones,level_history,today_growth,ai_current_emotion`。今日总分、语音积分和语音日上限分别读 `today_growth` 下的 `today_total_points,today_voice_points,today_voice_limit`。上限为 null 时未知，为 0 时当日无语音奖励。 |
| `GET /history` | 沿用 H5 今日行为明细数组，每项为 `action_type,earned_today,daily_limit,points_per_action`。保留对话、登录、深度聊天和回应主动消息四项。展示今日任务与总分请直接读 `/detail`。 |
| `GET /growth-log?page=1&page_size=20` | `page` 从 1 开始，`page_size` 为 1–50。返回 `list,total,page,page_size,window_start,window_end`。每条含 `id,action_type,action_label,points,created_at`。按北京时间含今天在内近 7 个自然日倒序分页，窗口起点包含、终点排除。超出末页时返回空数组，保留总数、请求页码、每页条数和时间窗口。窗口改变时回第一页。 |

<a id="voice-openapi"></a>
### 语音通话 `/api/open/v1/voice`

以下路径相对本节前缀。HTTP 使用现有账号 Key，成功响应格式和缓存策略同上。与 H5 共用语音总开关、开放范围、时长余额、并发占用、成长和结算。用户主动拨打且客户端取得麦克风权限后才能提交建通请求。

| 请求 | 输入与返回 |
|---|---|
| `GET /quota` | 返回 `remaining_seconds`。余额可用于展示，能否拨打由创建时的预检决定。 |
| `POST /calls` | 请求头 `Idempotency-Key` 为新拨号的标准小写 UUID。请求体见下例。返回 `call_id,status,call_ticket`，初始状态 `deciding`。 |
| `GET /calls/{call_id}` | 返回 `call_id,status,end_reason,has_connected,duration_seconds,end_message,show_end_page,crisis`。`crisis` 为 null 或当前可展示的 `banner,resource,expires_at`。 |
| `POST /calls/{call_id}/end` | 主动挂断使用默认值。清理尚未接通的拨号时传 `?only_if_unconnected=true`，若已接通则返回 409。返回 `call_id,changed,cleanup_pending`。清理未完成时沿用原通话 ID 重试核实。 |
| `POST /calls/{call_id}/reconnect` | 状态为 `reconnecting` 时，在恢复窗口内提交 `{"device_id":"原设备的 UUID"}`，返回 `call_id,call_ticket,expires_ms`。过期时间为 Unix 毫秒。每次签发只保留最新的重连票据。 |
| `GET /calls?limit=20` | 仅查询本账号可见的已结束和未接通话，按 `sort_seq` 倒序。`limit` 范围 1–50。返回 `items,has_more,next_cursor`。首屏省略 `cursor`，续页原样传回上一页的 `next_cursor` 字符串。`cursor` 只接受 1–9223372036854775807 的十进制正整数字符串，无符号、空格或前导零，非法值返回 422。 |

`POST /calls` 请求示例。`device_id` 为客户端在本机生成并保存的标准小写 UUID。`browser_supported` 表示当前客户端具备采集、播放 PCM 和 WebSocket 能力。两个布尔字段均须如实传 JSON 布尔值。可省略 `source`，其固定协议值为 `home`。

```json
{
  "device_id": "839ab47c-27ad-4f02-8c8d-adb896d57863",
  "browser_supported": true,
  "microphone_granted": true
}
```

**首次提交时间**　上例保留旧客户端格式。新版客户端在同一请求体中另传可选正整数 `dial_started_at_ms`，值为首次拨号的 Unix 毫秒，此后保持不变。无编号满 24 小时停止重试。在途请求到期时，服务端能定位原记录就返回原编号和空票据，过期且记录不可用时返回 409 和 `idempotency_window_expired`，不能据此断言未创建。旧格式仍按服务端原有效期处理，到期后可能重新准入。详见[两端共用的拨号时间规则](../realtime-voice/api.md#dial-window)。

**超时与错误处理**。创建响应丢失时，24 小时内用同一账号、同一幂等键和相同请求体重试。已消费或过期的首连票据返回 null，此时查询原 `call_id` 的状态。创建被拒时查看 `data.block_reason`，例如 `disabled`、`not_allowlisted`、`microphone_denied`、`quota_empty`、`user_busy`、`provider_unavailable`。同键不同参数返回 409 和 `IDEMPOTENCY_KEY_REUSED`。无权限查看的通话与不存在的通话均返回 404。重连条件不满足时返回 409。认证或参数错误还可能只返回 `detail`。

**历史卡片**。每项包含 `call_id,sort_seq,created_at,call_status,duration_seconds,summary_status,call_summary,crisis_resource`。`sort_seq` 和 `next_cursor` 是十进制字符串，按整数比较。`created_at` 沿用 H5 的 UTC 时间，已结束时取结束时间，未接时取发起时间。仅当摘要 `ready` 且仍在保留期内才有正文，`pending` 可稍后刷新原卡片。已删除、清理中或已清空的记录不可见。资源卡仅返回仍有效的展示文案和到期时间，不包含命中词、转写或内部推理。

<a id="voice-openapi-wss"></a>
#### 音频首连与断线恢复

1. 取得 `call_ticket` 后，首连使用 `wss://<服务域名>/api/open/v1/voice/calls/{call_id}/stream`。按顺序提供三个 WebSocket 子协议 `voice.v1`、`ticket.<call_ticket>`、`device.<device_id>`，协商结果为 `voice.v1`。无需再次发送 Key。URL 禁止带查询参数。必须有唯一合法的 Host 和 Origin。原生客户端需要传服务允许的 HTTPS Origin，浏览器由页面来源决定。默认同源，显式白名单优先。
2. 双向均使用 JSON 文本帧。每条上行帧带 `v:1`、`seq`、`type`，每条新连接的 `seq` 从 1 连续递增，所有帧共用计数。可像 H5 每秒发一次 `{"v":1,"seq":1,"type":"heartbeat"}`。收到 `type=state,status=connected` 后才上行音频。`deciding` 和 `ringing` 表示等待接通。
3. 音频帧使用 `type=audio` 和 `pcm_base64`。单声道有符号 16 位小端 PCM，上行 16 kHz，建议每 40 ms 一帧，解码后最多 6400 字节且长度为正偶数。下行 24 kHz。每秒上行最多 60 帧，每帧 JSON 最多 12000 字节。静音或设备变化发送 `type=microphone_state` 和布尔字段 `muted,available`。
4. 按下行 `metadata.reply_id` 归属播放，收到 `stop_playback` 停止对应回复。播放回执均增加 `call_id,reply_id,event_seq`，`event_seq` 是独立递增的正整数。根据实际播放位置发送 `client_playback_progress` 或 `client_barge_in`，附 `played_audio_ms`。完整句播完发送 `client_sentence_played`，沿用 `provider_event` 中的 `data.sentence_id`。收到 `text_finished`、`tts_finished` 且音频播完后发送 `client_reply_playback_completed`。仅音频播完时用 `client_audio_playback_completed` 并附实际播放毫秒数。禁止自行拼接转写或上报未播放内容。
5. 断线后暂停音频，核对同一 `call_id`，在 `reconnect_timeout_ms` 窗口内申请重连票据。使用原设备和新票据连接 `wss://<服务域名>/api/open/v1/voice/calls/{call_id}/reconnect-stream`，等待 `connected` 后恢复。首连和重连票据各自单次有效，不能互换。服务端在接受重连前核销票据，无效票据无法建立连接。握手失败后，在原窗口剩余时间内申请新票据重试。挂断时停止采集和播放，并用 HTTP 结束接口核实结果。释放本机麦克风无需等待网络返回。

部署时将语音 HTTP 和两条 WebSocket 路由转发至持有该通话的后端进程，保留 Upgrade、Host、Origin 和真实协议。详见[实时语音连接与帧](../realtime-voice/api.md#websocket)。导出 JSON 的 `paths` 只统计 HTTP，两个票据接口的说明中列出了对应的 WebSocket 路径。

<a id="submission-status"></a>
### 原身份复用与 GET /api/open/v1/chat/submissions/{operation}/{request_id}

本节登记已实现契约；2026-10-13本地Docker环境`local-docker:lxmfor`已完成S15清理/保留核验并开放epoch2，旧库及旧隔离分区已退役。实际版本、验证和保留风险见唯一STEP §3.39。

send 可选请求头 `Idempotency-Key`≤64、resend≤128；空串合法，缺失生成内部UUID。身份与H5同可信user/operation域，不按API key/入口拆分。原字节ID、重复/冲突、额度及D规则唯一见[文字身份](../chat-emotion/api.md#chat-idempotency)。原成功data仍 `{messages,emotion,round_id}`，timeline原十字段/三来源、cursor/limit不变。

此GET使用原API key认证用户，只读ApiResponse；operation=send/resend，request_id=`b64.`+规范无填充base64url原UTF8，空ID=`b64.`，非法422。返回字段、精度、not_found/expired/unverified和未知不可重发规则完整复用[SubmissionStatus](../chat-emotion/api.md#submission-status)，不复制第二套DTO。

SQL提交、未知回执及有限恢复权威见[文字持久状态](../chat-emotion/data.md#chat-lifecycle)，Open和H5调用同一实际bundle。无ID旧调用方可继续，但丢回执后不能凭正文/时间精确核实；第三方保留原身份查询，项目不代改其本地timeout或新增重发动作。

<a id="pet-openapi"></a>
### 养宠 `/api/open/v1/pet`

接口前缀为 `/api/open/v1/pet`。验证规则与迁移说明见[养宠请求键](data.md#pet-request-key)。

使用现有 `Authorization: Bearer <API Key>` 与 `get_current_user_by_api_key`。操作账号在平台领养的同一只小狗，状态、记录、占用及亲近度与 H5 共享。成功程序互动按本人参与计算；只查询不计活跃，不创建页面停留心跳。接口使用 `ApiResponse`，响应设置 `Cache-Control: private, no-store`、`Vary: Authorization`。

**必须先在平台领养。** Open 不提供 `/adopt`，也不自动领养。`GET /me` 成功返回 `{adopted,pet,adoption_path}`：

- 未领养：`{adopted:false,pet:null,adoption_path:"/pages/pet.html"}`，message 为“请先到平台领养小狗”。相对入口使用平台站点地址打开。
- 已领养：`adopted:true`、`pet` 为[现有宠物档案](../pet-system/api.md)，`adoption_path:null`。读取可触发时间结算，但不是用户参与。
- 其他业务接口均服务端核对宠物归属。无宠物时 `code=20302`，`data={reason:"pet_not_found",adoption_path:"/pages/pet.html"}`，message 同上；不创建宠物、尝试或事实。资源不存在或属于他人时返回对应不可用原因，不返回领养引导。

以下路径相对 `/api/open/v1/pet`；所有写入请求体拒绝未知字段，不接受 user_id、actor、completion_mode 或手势 evidence。写入和两种按键查询均要求 `request_key` 长 1–96 字符且至少含一个非空白字符。长度合规但全为空白时返回 `20301/invalid_request_key`。保留原值，区分大小写及尾随空格。尝试和事件标识 `attempt_id/event_id` 最长 36 字符。

2026-12-12 修正了按请求键恢复互动时的并发读取。若查询在等待账号锁期间另一端已完成互动，查询会返回该次完成结果。MySQL 必须先执行[请求键迁移](data.md#pet-request-key)，才能区分 `"play"` 与 `"play "` 等标识。

| 方法 | 路径 | 请求与成功 data |
|---|---|---|
| GET | `/me` | 上述领养状态与档案。 |
| POST | `/feed` | `{request_key}`；即时喂食，返回现有互动结果。已饱或被占用时沿现有拒绝规则。 |
| POST | `/interactions` | `{kind:"touch"或"play",request_key}`；创建程序互动尝试。 |
| GET | `/interaction-requests?request_key=...` | 推荐恢复入口，查询参数按 URL 编码，支持包含斜杠、空格等字符的原键；未查到时 `data=null`。 |
| GET | `/interaction-requests/{request_key}` | 同一结果的路径别名，适用于 UUID 等单路径段标识；任意请求键使用上述 query 入口，避免路径解码或归一化改变原键。 |
| GET | `/interactions/{attempt_id}` | 本账号尝试结果；读取不自动完成或推进尝试终态。 |
| POST | `/interactions/{attempt_id}/finish` | `{}` 或 `{cancel:false}` 尝试完成；`{cancel:true}` 取消。 |
| GET | `/records` | 可选 `day=YYYY-MM-DD`，按上海业务日返回现有日记录。 |
| GET | `/events/{event_id}` | 可选 `origin=daily/album`、`origin_date=YYYY-MM-DD`，返回现有事件详情。 |
| GET | `/expressions/{event_id}` | 返回事件表达及 `pending/stale/source`；保持模板兜底与 AI 预算约束。 |

互动结果沿用 `{id,kind,state,event_id,result,expression,started_at,expires_at,payload,pet}`；程序抚摸/陪玩额外返回 `ready_at` 和 `retry_after_ms`。`payload.completion_mode=programmatic`，`minimum_seconds` 为创建时适用规则。终态 `retry_after_ms=0`。

按键或 `attempt_id` 查询还可读到[本人 H5 互动](../pet-system/api.md#用户-api)。按 `kind` 和当前进度读取可选字段，Open 端不能发起或完成以下三类互动。

| `kind` | `payload` | `result` |
|---|---|---|
| `joint_ball` | 邀请来源及时间、`steps/progress`、展示配置和双方事件 ID | 完成后含传球步骤、展示文案、`player_event_id/xiaomeng_event_id` 及奖励结果。 |
| `photo` | 准备和拍摄状态、`profile/state/resources` 快照、`image.sha256/size` | 归档后含 `captured_at/image_sha256/contributions`。已清理的旧照片可只返回 `photo_cleared` 标记和完成状态。 |
| `growth_prompt` | 提示时的 `stage` | `state=shown` 时 `completed/active_eligible` 均为 false。 |

- 创建后根据 `retry_after_ms` 等待，再提交 finish；过早 finish 保持 `code=0,state=pending` 并返回剩余等待，不奖励、不终结。单纯等待或 GET 不完成动作。客户端依据服务端状态处理，不能仅靠本地时钟认定完成。
- 到时 finish 重验运行开关、宠物版本、期限和状态；成功 `state=done,result.completed=true`，通过同一完成服务记录事实、状态变化、亲近度与活跃。冷却或当日奖励已满仍可完成，按原规则不给额外亲近度。
- 取消、过期、版本变化、停用或精力不足可分别返回 `cancelled/expired/obsolete/blocked/refused`；不能当作成功参与。程序尝试窗口为 `max(60秒,minimum_seconds+30秒)`。
- 同键同动作同模式重放返回原尝试；同键换动作或模式为 `20303/request_content_changed`。H5 原尝试不能由 Open finish 完成，Open 原尝试也不能用 H5 finish 完成；返回 `20303/interaction_entry_mismatch`。两端同账号结果可读。
- 网页及 Open 共用单个待完成互动占用，冲突按现行 `pet_busy` 处理。现有奖励冷却、每日上限、喂食与精力规则、AI 并发和费用上限都继续生效。
- 丢回执时保留原 `request_key/attempt_id` 查询。查不到也只重试原请求，不换键重做。GET 返回过期时间已过但仍为 pending 时，可用原 finish 收敛为 expired，或由下次新动作清理过期占用。
- 鉴权 HTTP 401；结构错误 HTTP 422；宠物业务错误 HTTP 200 + 非零 code/data.reason。客户端必须同时检查 HTTP 状态和业务码；不要因 `code=0` 就把 pending/refused 当作已完成。

最小调用示例（`LXM_BASE_URL`、`LXM_API_KEY` 由调用方设置，密钥不写入代码或日志）：

```bash
curl "$LXM_BASE_URL/api/open/v1/pet/me" \
  -H "Authorization: Bearer $LXM_API_KEY"

# 确认 adopted=true 后，为这次动作生成并保存唯一请求键。
curl "$LXM_BASE_URL/api/open/v1/pet/interactions" \
  -H "Authorization: Bearer $LXM_API_KEY" -H 'Content-Type: application/json' \
  -d '{"kind":"touch","request_key":"一次动作的唯一请求键"}'

# 保存返回的 id 到 ATTEMPT_ID，按 retry_after_ms 等待后提交；未知结果用原 id 查询。
curl "$LXM_BASE_URL/api/open/v1/pet/interactions/$ATTEMPT_ID/finish" \
  -H "Authorization: Bearer $LXM_API_KEY" -H 'Content-Type: application/json' -d '{}'
```

循环由外部程序驱动：读状态与 `availability` → 选择动作 → 等待/完成或处理拒绝 → 读结果与记录 → 决定下次动作。共同玩球、照片、改名、前台心跳和服务器托管自动照顾不在此 Open 接口范围内。

<a id="feed-diary-openapi"></a>
### 日记与朋友圈（2026-11-13）

以下路径相对 `/api/open/v1`。每个请求均使用 `Authorization: Bearer <现有 API Key>`。升级前已签发且仍有效的 Key 可直接使用，新旧 Key 使用相同规则。服务器从 Key 确定账号，与 H5 共享评论、点赞、进入时间、回复和日记已读。业务响应使用 `ApiResponse`，成功 `code=0`，业务拒绝为 HTTP 200 加非零 code。鉴权失败为 HTTP 401，结构校验失败为 HTTP 422。账号数据和事件流响应使用 `Cache-Control: private, no-store` 及 `Vary: Authorization`。

| 方法与路径 | 请求与结果 |
|---|---|
| `GET /feed/config/header` | 封面、头像、昵称、签名和主场城市。封面和头像为绝对 HTTP(S) 地址。 |
| `GET /feed/list` | `size` 默认 20、范围 1–50。首轮不传 `cursor`，后续原样回传上页 `next_cursor`，为 null 时结束。按北京发布时间及同时间的帖子 ID 倒序，非法游标返回 10001。返回 `{posts,next_cursor}`。 |
| `GET /feed/pins` | 返回 `{posts,total}`。按后台置顶顺序过滤当前可见帖，使用绑定账号的点赞、评论投影，独立于列表分页。 |
| `GET /feed/posts/{post_id}` | 返回一条与列表同形的可见原帖。列表、置顶和详情均含 `media_kind`、`is_pinned`，视频另含已提交版本的 `video` 对象。图片地址按原顺序返回，可直接打开。字段见[生活流公开帖子字段](../life-feed/api.md#feed-public-post-v8)。 |
| `POST /feed/{post_id}/like`、`DELETE /feed/{post_id}/like` | 点赞或撤销，返回 `{user_liked,display_likes}`。重复设为同一状态不会重复计数。 |
| `POST /feed/{post_id}/comments` | JSON `{content,reply_to_lxm?}`。内容 1–200 字，拒绝全空白，同账号同帖 30 秒频控，与 H5 共用内容安全检查。成功返回 `{comment_id,created_at,gen_status:"pending",reply_to_lxm}`。 |
| `GET /feed/badge`、`POST /feed/enter` | 后台刷新用 badge，返回 `{has_new,new_post_count,unread_reply_count}`。真正进入页面才调用 enter，更新进入时间并返回最近未读可见回复的位置 `{anchor_post_id,anchor_comment_id}`，没有时两者均为 null。 |
| `POST /feed/{post_id}/read`、`POST /feed/comments/{comment_id}/read` | 分别上报已阅读的帖子和小梦的回复。前者进入既有阅读感知逻辑；后者返回 `{affected}`，未生成回复或重复上报均为 0。预取不发送这两种请求。 |
| `GET /feed/events` | 带认证头读取 `text/event-stream`，`feed_new` 事件给出 `delta`。长连接断开后先刷新列表和角标再重连。事件不补发，也不用于等待评论正文。 |
| `GET /diary/list` | `page` 从 1 开始，`page_size` 默认 20、范围 1–50。返回 `{items,total,page,page_size}`，每篇含 `id,content,created_at,covers_beijing_date,relationship_level_at_creation,is_read`。仅当 total=0 时附 `empty_state:{kind,message}`，kind 为 `new` 或 `active`。 |
| `POST /diary/{diary_id}/read` | 实际展示该篇正文后显式上报，无请求体，成功时 data 为 null，重复提交成功。外账号或不存在返回 10300。 |

**发评论与读取回复。** 调用方可为一次发评提供 `Idempotency-Key`（1–128 个可见 ASCII 字符，不含空格）。同账号、同键、同帖、相同正文和回复标记，重放得到原创建回执，即使小梦已回复也不会创建新任务。更换帖子、正文或标记返回 10507。未提供请求键时，失去回执后先刷新详情核实。评论过快返回 10504。单帖查询中的 `comments[]` 仅有本账号未隐藏的评论，含 `id,content,reply_to_lxm,lxm_reply,lxm_reply_at,lxm_reply_read_at`。首次发评成功时回复可能为空，之后刷新单帖可见。点小梦的回复时，按同一帖再提交 `reply_to_lxm:true`。

**可见性与日期。** 仅到点、已就绪、可见且在历史窗口内的帖子可读取或互动，失效的帖子 ID 返回 10500。不可见或不属于本人的评论已读请求返回 10506。日记按创建时间、ID 倒序，同一日期可翻多篇；优先按 `covers_beijing_date` 归日，旧数据为 null 时客户端以 `created_at` 的本地日期回退。月历和七日栏从分页结果构造，完整加载前不能把缺失日期当作空日。正文展示规则和信纸索引见[日记页面契约](../diary/api.md)。聊天消息角标使用 `GET /api/open/v1/chat/unread`，主动消息列表的角标使用 `GET /api/open/v1/agent/unread-count`，音乐使用 [Open BGM 曲库](#bgm-openapi)。

外部客户端示例（`LXM_BASE_URL` 为可访问的站点地址）：

```bash
curl "$LXM_BASE_URL/api/open/v1/diary/list?page=1&page_size=20" \
  -H "Authorization: Bearer $LXM_API_KEY"
curl "$LXM_BASE_URL/api/open/v1/feed/list?size=20" \
  -H "Authorization: Bearer $LXM_API_KEY"
curl "$LXM_BASE_URL/api/open/v1/feed/$POST_ID/comments" \
  -H "Authorization: Bearer $LXM_API_KEY" -H "Idempotency-Key: $REQUEST_ID" \
  -H "Content-Type: application/json" -d '{"content":"这张照片在哪儿拍的？"}'
```

2026-11-13 版本发布时先运行数据库迁移 `v9z_feed_comment_idem_001`，再启用对应后端。账号与授权决定见[功能 PRD v1](../../../design/openapi/PRD-日记与朋友圈外部API-v1.md)，存储约定见[Open 数据契约](data.md)。

2026-11-13 本地 Docker 已完成上述迁移，后端镜像为 `lxm_for-backend:feed-diary-open-20261113`。通过 `http://127.0.0.1:8000` 使用升级前已签发的 Key，实测通过日记列表、已读日记重复上报，以及朋友圈页头、角标、列表翻页、单帖详情、评论与回复读取、已读回复重复上报、点赞与取消点赞的同状态重试和 SSE 心跳。抽取的帖子配图可匿名读取，空白评论返回 10502。此次实测未新增评论或触发新的阅读感知。

<a id="bgm-openapi"></a>
### BGM 曲库（2026-11-14）

`GET /api/open/v1/bgm/catalog` 沿用现有 Bearer API Key，无参数。每次请求先校验 Key 和账号状态；缺少或无效 Key、账号禁用均返回 HTTP 401。目录和媒体版本与 [H5 公开曲库](../bgm/api.md)共用，成功返回 `code=0` 和 `data={catalog_version,default_track_id,tracks}`。数组按发布顺序排列，每项含 `id,name,media_version,audio_url,duration_seconds,cover_url,cover_version`。
播放器匿名读取 HTTPS 音频及可选封面。合法空目录仍为 HTTP 200，`default_track_id=null, tracks=[]`。目录服务暂不可用返回 HTTP 503、`code=20207, data=null` 和 `Retry-After: 2`。HTTP 200 和 503 响应均设置 `Cache-Control: private, no-store` 和 `Vary: Authorization`。

本地 Docker 已通过既有 Key 读取曲库并对照 H5 核对快照。两首已发布曲目的音频分段请求均返回 206，完整音频均可解码，封面可读取。调用示例见[第三方接入指南](../../../partner/林小梦-OpenAPI-宠物端接入指南.md#partner-bgm)。

<a id="memory-nebula-openapi"></a>
### 记忆星云（记忆星球）

`GET /api/open/v1/memory/list` 使用已签发的 Bearer API Key，只读该账号的 `user` 记忆。与 [H5 记忆星云](../memory-knowledge/api.md)共用记忆来源、归属校验和列表顺序。分页参数为 `page`（默认 1，最小 1）和 `page_size`（默认 20，1–50）。成功为 HTTP 200、`code=0`，`data={total,page,page_size,list}`。可浏览集合最多 500 条，按 `doc_id` 升序分页。单项只投影 `doc_id,key,value,content` 四个字符串。旧记录保留原文并允许空键。

空页返回 `list=[]`，保留当前集合的 `total`。缺少或无效 Key、账号禁用为 401，分页参数越界为 422。记忆源读取失败为 HTTP 503、`code=20129,data=null`。全站维护时沿用全局 503/20126。路由的成功响应和记忆源不可读响应均带 `Cache-Control: private, no-store`、`Vary: Authorization`。

2026-11-14 本地 Docker 已用升级前签发的 Key 验证实际分页、末页后空列表、四个展示字段及鉴权。接入和渲染示例见[第三方接入指南](../../../partner/林小梦-OpenAPI-宠物端接入指南.md#partner-memory)。

<a id="daily-star-openapi"></a>
### 每日星语 `/api/open/v1/daily-star`

以下路径相对本节前缀。包括公开内容在内的所有请求均须使用本人 API Key。星座、个人寄语、塔罗和心愿簿与 [H5 每日星语](../daily-star/api.md) 共用记录、业务日和开关。已有 Key 获得本人心愿正文、实现感想的读写权限。响应按账号隔离，客户端切换账号后丢弃旧结果，避免在日志和埋点中保存私密正文。

**整批清空只在 H5 操作。** 从 `GET /scope` 读取 `cleanup_path="/pages/settings.html"`。用户主动选择清空时，在平台站点打开该相对路径，由本人登录，在「数据管理 → 清理每日星语数据」核对范围并二次确认。打开页面本身不会删除数据。Open 不提供批量清理、清理准备或状态查询接口。确认后会删除本人保存的星座、塔罗记录、心愿和个人寄语，保留当日已用的抽牌次数和当前 60 秒内的心愿新建计数。返回客户端后重新读取当前账号数据。[清理范围及回执](../daily-star/api.md#star-cleanup)

| 方法与路径 | 请求与可观察结果 |
|---|---|
| `GET /scope` | 返回 `enabled,zodiac,tarot,wish,date,default_sign,cleanup_path`。总开关关闭仍可读取。日期按北京时间计算。 |
| `GET /today` | 可选 `sign`。缺省使用服务端当日日历星座。只在 `available=true` 时展示 `content`，区分正式稿和备用稿。 |
| `GET /history`、`GET /history/{day}` | 均须传 `sign`。列表为含当天的近 30 个业务日内已发布的星语。日期格式为 `YYYY-MM-DD`，已撤回或超出窗口时详情返回 `available=false`。 |
| `GET /me/sign`、`PUT /me/sign` | GET 返回 `account_id,generation,sign`，未选时 `sign=null`。PUT 提交账号、代次、星座，可附 `request_id`。 |
| `GET /me/greeting`、`POST /me/greeting` | 获取当日状态或申请生成。POST 需 `page_date`。按资格与额度返回 `none/running/ready`，就绪时读取 `greeting`。 |
| `GET /me/tarot`、`POST /me/tarot` | GET 查询 `undrawn/drawn/cleared`。未抽时检查 `can_draw`，用户主动抽牌才 POST，附 `page_date,request_id`。同一账号在桌宠、H5 同日共用一次机会。 |
| `GET /me/tarot/history`、`GET /me/tarot/history/{request_id}` | 本人历史分页与解读。详情参数使用抽牌结果的 `id`。已撤回内容 `available=false`。 |
| `GET /assets/{version}/{card}/{digest}` | 校验牌组、发布状态和摘要后返回 WebP。也可直接使用 `image/card_back` 中的同站 `/api/daily-star/assets/…` 地址，该公共图片地址无须携带 Key。已撤回返回 404，存储暂不可用返回 503。 |
| `GET /me/wishes`、`GET /me/wishes/{wish_id}` | 本人心愿列表、汇总与详情。过滤参数 `scope=all/pending/realized/archived`，默认 `all` 仅含未归档条目。 |
| `POST /me/wishes` | 新建心愿需 `request_id,body`，可附 `category,expected_date`。正文去除首尾空白后 1–200 字。同一账号在滚动 60 秒内最多新建 10 条，H5 和 Open 共用。重复请求不多计，单条删除、整批清空和跨日都不重置。 |
| `POST /me/wishes/{wish_id}` | 携带 `request_id,version,action`。支持 `edit/realize/reflect/undo/archive/restore/delete`。感想 `reflection` 最多 200 字。撤销实现和删除单条都要用户确认后传 JSON 布尔值 `confirmed: true`，同请求号重试也要保留该值。缺省或 false 返回 10903，字符串、数字和 null 返回 HTTP 422。 |

- **按本人星座展示**　读取 `/scope` 和 `/me/sign`。有已选星座时显式请求如 `/today?sign=aries`，未设置时请求 `/today`。跨日刷新业务日与当日内容。
- **写入**　每个 PUT、POST 均携带同账号对应 GET 返回的 `account_id,generation`，心愿使用列表返回的绑定字段。需要 `page_date` 时使用页面打开时的 `scope.date`。需要 `request_id` 的新操作使用新的 UUID，同次请求重试保留原值。
- **分页与错误**　列表用 `page` 和 `page_size`，默认 1 和 20，每页最多 100 条。10900 表示功能关闭，10901 表示账号、代次、日期或版本过期，先重读并核对后再操作。10902 表示暂不可用，10903 表示输入或动作无效，10904 表示投递过频。心愿校验错误 422 省略原文。
