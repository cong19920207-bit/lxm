# 实时语音接口契约

> 材料边界：文中标注“本地留存”的过程稿、测试报告、截图及运行证据未随本次提交。历史验证结论保留原日期、环境和未验边界，不代表远端可复现或生产已验收。

- 文档 ID：`contract-realtime-voice-api`
- 权威状态：`canonical`
- 功能范围：`realtime-voice`
- 必读依赖：`contract-shared-conventions`, `contract-shared-auth-rbac`, `contract-realtime-voice-data`
- 相关技术债：[TD-038～043](../../../tech-debt/active/realtime-voice.md)
- 更新：2026-09-29；合并 P1 M1～M7 与本地人工验收后已完成增量。状态以执行记录（本地留存，未随本次提交；原引用：`../../../design/realtime_voice/P1/execution/实时语音通话开发执行记录.md`）为准；开发验收不等于生产发布授权。

<a id="user-http"></a>
## 用户 HTTP 接口

外部客户端使用 [OpenAPI 语音接口](../openapi/api.md#voice-openapi)，前缀 `/api/open/v1/voice`。五项通话控制与 H5 共用预检、额度、状态、结束和重连逻辑，并提供 `GET /calls` 读取本人可见通话卡片。外部 HTTP 通过账号 API Key 鉴权，H5 的凭证和响应格式保持原样。

前缀 `/api/voice`；全部需要用户 Bearer JWT，按用户隔离；不可读取他人通话。成功为 `{code:0,data:...}`。状态、正文相关响应 `Cache-Control: no-store`。调用方不能提交用户 ID、有效助手正文或计费事实。

| 方法 / 完整路径 | 输入 | 成功语义 |
|---|---|---|
| POST `/api/voice/calls` | `source="home"`、UUID `device_id`、严格布尔 `browser_supported` 和 `microphone_granted`，可选正整数 `dial_started_at_ms`。请求头 `Idempotency-Key` 为 UUID | `call_id,status,call_ticket`。同用户、同键、同参数在有效期内只定位原通话，已消费或过期的票据为 null。详见[拨号时间](#dial-window)。 |
| GET `/api/voice/quota` | 无 | `remaining_seconds`；按当前已发布额度计算，只读，不靠 GET 修改旧账户 |
| GET `/api/voice/calls/{call_id}` | UUID 路径参数 | `call_id,status,end_reason,has_connected,duration_seconds,end_message,show_end_page,crisis`；无转写正文 |
| POST `/api/voice/calls/{call_id}/end` | 可选 Query `only_if_unconnected=false` | 请求结束；true 时只允许 deciding/ringing 原子取消；状态已变化返回409；清理不完整可返回 `cleanup_pending`，不得伪报结算完成 |
| POST `/api/voice/calls/{call_id}/reconnect` | 严格 Body `device_id` | 同一 call 在恢复窗口申请新单次票据；只允许 reconnecting、原设备及本进程 owner |

建通按浏览器、麦克风、封禁、总开关/开放范围、危机配置、余额、Provider、并发与租约预检。失败不留下半条通话或账本。当前活跃通话绑定发布版本和不可变快照，不随草稿/后续发布热变。

错误使用 HTTP 状态与结构化原因：401用户缺失；403封禁；404不存在或非本人；409幂等请求不一致（`IDEMPOTENCY_KEY_REUSED`）、并发/状态冲突；503内部、危机配置或 Provider 不可用。浏览器/麦克风/余额/冷却/开放范围的阻断原因由服务返回，客户端不得把预检失败展示成已接通。幂等记录不完整返回503，不猜测创建结果。

<a id="websocket"></a>
## WebSocket、来源和帧

OpenAPI 在 `/api/open/v1/voice/calls/{call_id}/stream` 与 `/api/open/v1/voice/calls/{call_id}/reconnect-stream` 复用同一首连和重连处理程序。以下来源校验、单次票据、音频和播放回执规则对两个入口均生效。[外部客户端接入流程](../openapi/api.md#voice-openapi-wss)

- WEBSOCKET `/api/voice/calls/{call_id}/stream` 与 `/api/voice/calls/{call_id}/reconnect-stream`。握手子协议为 `voice.v1`、`ticket.<票据>`、`device.<设备UUID>`；不把凭据放入 URL。单次短效票据原子消费，绑定用户/call/device/用途。默认票据30秒，心跳5秒、租约15秒。
- 必须有唯一合法 Host 与 Origin；显式 Origin 白名单优先，否则校验同源的协议/Host/端口。默认 WSS。开发 ws 仅在显式本地开关开启且浏览器来源、目标均 loopback、转发源为受信本地/私网代理时允许；不能把私网 Origin 泛化为允许。
- 首连和重连均在握手前校验并核销票据。拒绝时应用发送 ASGI 关闭码 4403，当前 Uvicorn 在升级前返回 HTTP 403。接受后的服务异常关闭码为 1011。并发连接和首连清理均核对 owner/generation。旧首连失败清理不能结束已经接通或已被新 owner 接管的通话。
- 同一恢复窗口内只允许一条重连握手进行。握手成功且窗口仍有效时才交给原通话恢复。失败后已核销的票据不可复用，原设备可在剩余时间内申请新票据，截止时间保持不变。拒绝其他连接不影响原通话。
- 上行16kHz PCM、下行24kHz PCM；上行目标40ms。帧上限12000字节、每秒60帧，PCM偶数字节且上限6400；非法/过量帧按网关策略拒绝。持久化不保存 PCM。
- 客户端控制帧包含心跳、播放 `progress`、`sentence`、`reply_complete`、`audio_complete`、`barge_in`。call/session/reply/播放进度须匹配服务端当前状态；客户端不决定 effective_text。字幕/生成正文不等于用户实际听到的正文。
- Nginx 专门代理 `/api/voice/` 和 `/api/open/v1/voice/`，传递 WebSocket Upgrade、原始 Origin 和实际转发链。服务侧校验单次票据。
- Docker 启动使用 `--no-proxy-headers`，由应用的统一代理中间件解析固定服务名 `nginx` 并校验原始连接源，再处理转发头。每5秒更新，新连接源触发最多每秒一次的提前解析；DNS失败清空信任地址，不回退到通配符或旧IP。手动诊断强制刷新，运行状态直接读取此中间件的同一快照；不再需要 `FORWARDED_ALLOW_IPS`。Nginx 经 Docker DNS 动态解析 `backend`，避免后端重建后仍转发旧IP。此机制不会迁移或恢复已经中断的通话。

<a id="dial-window"></a>
### 拨号时间和丢响应核实

新版 H5 和支持拨号时间的客户端在首次提交时冻结 `dial_started_at_ms`（Unix 毫秒）。它和设备、能力、许可一起参与原请求校验。省略时沿用旧行为，显式 null、非正整数或比服务端时间快超过 30 秒返回 422。首次请求和所有核实均须用相同账号、请求头编号和请求体，不能因拒绝或超时去掉时间重发。旧后端会拒绝额外字段。

无编号时，客户端从首次提交起满 24 小时即停发。服务端在取得账号和请求记录锁后判断。请求在途中跨过截止点时，仍可核实的记录只返回原编号、状态和空票据。记录已失效或被清理时，带原时间的过期请求返回 409 和 `idempotency_window_expired`，不新建。该拒绝不能证明原通话未创建或已结清。已有编号时始终按原编号核实。仅由用户重新发起时换用新编号和提交时间。

<a id="runtime"></a>
## 接通、播放、结束与恢复

- 状态值和计费事实见[数据契约](data.md#lifecycle)。CALL-01冻结人格/上下文，决策失败按已发布 fallback 策略；默认至少响铃4秒、等待上限12秒、兜底延迟4～8秒。`call01_fallback`只保存是否实际采用兜底，不把旧 NULL 当 false。
- 会前包分离固定人格、动态状态、近期有效文字和长期记忆；默认5000/2000/800字符、5条记忆、30天回看、总预算3000ms，受 ready barrier 约束。来源失败走已定义最小包，不能跨用户借用。
- 回合由服务端 ASR final、生成正文和播放证据组装。完整播放/精确片段/确认句子/无证据逐级降级；只有经安全门禁的用户 final 和有效助手正文进入后续记忆、摘要、成长与日记。
- 打断可立即停本地播放；远端取消、上下文截断只按有效能力证据启用，不能把请求发出当远端执行成功。轻附和识别要求原回复存在非零且推进的500ms播放证据；纯附和组合可丢弃，暂存上限2秒/64帧/64序号。514删除待TTS完结，571 ACK不是取消完成证据；缺失TTS尾部清理仍有已记录风险。
- 原生结束信号 `20000002` 等匹配回复播放完成后再等默认800ms（允许0～3000ms）结束；新用户发言撤销待结束。静默6/12秒进入确认/收尾；固定兜底只覆盖不可用情形，不覆盖明确拒绝或 time_low。不能用原生10秒期限截断仍在播放的音频。
- 重连默认15秒，恢复期暂停计费/成长，不重放 PCM、不重置最初接通时间。默认同call重建 Provider session 并重新构建上下文；只有证实的 session reconnect 能力才保留会话。当前只支持本进程 owner，无跨worker迁移承诺。
- 正常结束、取消、断线、硬停共用幂等 finalizer；结束响应和后台结果区分“业务结束请求”“结算完成”“租约清理完成”。恢复能力缺口保留[TD-038](../../../tech-debt/active/realtime-voice.md#td-038)。

<a id="recall"></a>
## 通话中召回及安全边界

- VOICE-RECALL-01只判断需要过去信息与检索问题，输出严格 JSON；先检查本通资料，再 preamble，不足才访问按用户隔离的四路长期检索。只选择提供的真实资料 ID；每路结果受预算控制，注入最多3条、每条600字符。
- 当前仅使用 Provider **502** 注入，不使用510。当前问题最多发出一次；在回复前安全窗口发送资料，并实施同一用户问题最多一个可交付回复的门禁。输出守卫保留首个事件350（句首）或首个非空事件550（文本）对应reply_id，后续不同reply_id被抑制，不能保证模型实际采用记忆。
- 迟到结果在本通缓存标记 `delivery_pending`，最早下一轮 final 后安全窗口尝试发送，不必等同话题再次检索；仅成功发送才原子消费对应缓存版本。结束、删除、过期或能力不满足时不发送。缓存只在当前通话使用。
- 502是否允许由后台配置及有效能力证据决定，不是面向用户的模型开关。AC30实际模型采用是用户已接受的开发验收偏差，发送成功不能标成采用成功。
- 危机与普通内容安全先于普通落库；危机原文隔离在专属表，不写普通回合、记忆、摘要和普通日志。词库缓存不可用时有限回退唯一有效发布行，满足条件才修缓存；数据库也无有效词库则阻断新通话。有效但不匹配的缓存不擅自覆盖。
- 用户只收到危机提示和资源，不收到识别原文/调试证据。危机隔离、告警和过期详见[data.md](data.md#safety)。

<a id="h5-ui"></a>
## H5 展示

<a id="chat-voice-entry"></a>首页电话仍直接进入原用途说明与权限流程。AppShell 消息页昵称旁的电话先走[登录及拨打确认](../h5-app/api.md#chat-phone)。取消确认不采麦、不创建。两端都按原能力、音频占用和权限检查拨打。发起页取自本次页面实例的 `context.route.name`，授权、核实和重连均不改变它。创建参数仍为 `source="home"`，核实未知创建时沿用原身份、设备、幂等键和冻结参数。

通话页显示头像、状态、接通后的时长与控件，不显示转写。首次连接和断线重连分别展示，重连沿用原通话并支持退出。保留横竖布局、安全区、reduced-motion 与键盘焦点处理。旧请求不得覆盖当前通话。帮助信息按本通及有效期展示。

<a id="chat-voice-result"></a>所有「返回聊天」「回聊天找她」按[发起页](../h5-app/api.md#chat-voice-return)处理。消息页关层并保留草稿和位置，首页点击后进入聊天一次。取消或 `show_end_page=false` 不展示结束页。未接听显示「她这次没有接听」和服务端未接提示，不套用通后主动消息模板，不立即重拨。接通前明确失败可重新尝试，使用新幂等键。今日可用时长用完（K02）只提供「回聊天找她」「稍后再说」。

收到终态后详情未取到（J05），重新检查只读本通详情。主动挂断失败时可手动重试原通话的结束和核实。重连超时仍无法取得结果（O04）不新增重试按钮。保留原通话标识，返回或关闭不额外创建或结束。交互结束请求在途时，本地清理与文档恢复不重复提交。文档恢复仅按原身份核实，仍须满足[本地关闭和远端清理条件](#bgm-audio-ownership)。

结束卡片和危机资源卡在[H5 timeline](../chat-emotion/api.md#voice-timeline)定义。Open API v1沿用[原协议](../openapi/api.md#voice-compatibility)。本机受控测试已核对前一通的 `refreshCrisis()` 在下一通开始后返回 401 时不会中断新通话。实体手机和真实通话仍待验。

<a id="bgm-audio-ownership"></a>
### BGM 准备与清理占用（STEP-016）

`VoiceEntry.isAudioOccupied()`只读返回本页是否仍有未清理的准备/通话归属；`voice:audio-occupancy`通知消费者重新读取该值，不能凭旧事件的detail释放新归属。全部静态检查及无声AudioContext的audioWorklet动态预检通过后，进入用途说明/权限查询前同步建立归属，早于首次resume/getUserMedia/通话输出。能力拒绝不建立归属；AudioContext构造异常保持原microphone_denied分类，仍关闭本次BGM。

每次准备独立持有context、transport、stream与未完成采麦操作。归属仅在本地close Promise成功且所有迟到采麦停止、远端无需清理或已有可信确认时幂等释放；隐藏面板、busy=false、发出end或调用releaseMic都不等于完成。未知创建保留占用，同幂等键重查可绑定原call；精确end的cleanup_pending=false或既有可信终态结果按call_id确认，旧归属不能释放新通话。拒绝的本地close和未知远端结果保持保守，不增加清账/重试后台协议。

BgmPage收到占用立即停止并关闭本次；释放仅解除call阻断，不自动复播。用途说明取消、拒麦、创建/连接失败、重连和单轮回复结束均不重开音乐；清理后只有主页明确播放/选曲可重开。BGM与语音context保持独立，后台配额/Provider/结束结算语义未变。本地Docker/Chrome正式页已核对原生context.resume/getUserMedia及通话输出前BGM停止、32秒真实接通后挂断、等待接听取消和人工重开；另有两次回复结束、短暂reconnecting与silence_timeout终态保持关闭的局部证据。实际权限拒绝、成功重连/恢复流、完整失败创建清理及Safari/手机/微信通话仍未验证；CALL-01决策兜底记录如实保留，不等同runtime technical_fallback，也不证明全部语音业务决策主路径。

2026-10-21 用户明确批准BGM本版按“开发交付完成、未验项保留”结项；这是BGM交付范围决定，不修改语音原有协议或将未验分支标为通过。人工测试反馈未说明逐项范围，详细证据和剩余项唯一见[BGM结项记录](../../../design/bgm_music/steps-verified.md#bgm-v13-closure)。

<a id="admin-config"></a>
## 后台配置、证据与发布

以下路径以 `/api/admin/voice` 开头；后台 Bearer JWT。五角色是 `super_admin / ops_admin / ai_trainer / tech_ops / observer`。读配置允许五角色；运行配置写仅 super_admin/tech_ops，话术写仅 super_admin/ai_trainer；observer无写入和导出权限。

| 方法 / 后缀 | 参数与语义 |
|---|---|
| GET `/config/{key}` | 读取配置/话术当前发布、草稿和版本信息，凭据脱敏；key按服务允许集合 |
| PATCH `/config/config/draft/{section}`、`/config/script/draft/{section}` | `base_version>=0,draft_revision>=1或null,content`；严格Body；分节草稿、乐观锁冲突409 |
| DELETE `/config/config/draft/{section}`、`/config/script/draft/{section}` | 删除该节草稿覆盖 |
| DELETE `/config/config/draft`、`/config/script/draft` | 丢弃整个草稿 |
| POST `/config/config/validate`、`/config/script/validate` | 校验候选；可选 followup_preview 含 stage/candidate_at/jitter_minutes，仅预览，无发送/发布副作用 |
| POST `/config/config/publish`、`/config/script/publish` | `confirm_text="CONFIRM",change_note`（1～500字符）；校验、冻结版本、审计后发布 |
| GET `/config/{key}/history`、`/config/{key}/history/{version}` | 版本列表/指定版本，敏感引用按角色投影 |
| POST `/config/config/rollback`、`/config/script/rollback` | `version>=1,confirm_text="CONFIRM",change_note`；历史内容以新版本发布，不改历史 |
| POST `/config/test-connection`、`/config/test-capability` | super_admin/tech_ops；严格测试请求，只测试指定配置，不自动发布/启用能力 |
| GET `/capability-evidence/{evidence_report_id}` | 五角色可读元信息；原始证据及操作者仅super_admin/tech_ops |
| POST `/config/capabilities/{capability_key}/force-test` | 服务层最终仅super_admin；`effective_scope="test",confirm_text="CONFIRM",reason`（1～500）；留审计；当前运行消费缺口见TD-042 |

测连接受空JSON或省略Body；能力测试精确Body `{capability_key}`，每次一项；请求开始冻结草稿，默认服务端60秒期限，取消/超时清理runner。

测试结果用 `data.status=passed|failed|error` 表达，Provider失败仍可为 HTTP200/code0；包含 nullable latency_ms、failure_category、`test_version=admin-voice-test/v1`、tested_draft_revision、tested_at，能力测试另含key/run/report引用。failure_category为none/invalid_config/credential_missing/authentication_failed/quota_exceeded/timeout/upstream_unavailable/protocol_error/evidence_invalid/internal_error。不回传密钥。通用schema错误422、权限401/403；业务错误20071～20078分别为参数、冲突、未找到、无草稿、缺凭据、危机配置无效、发布失败、人格缺失，以服务错误信封为准。

Provider连接、启动会话及收流收到错误码45000292时，分类为`quota_exceeded`，并计入`voice.provider.error`。日志`voice.provider.rejected`记录operation、reason、vendor_code及白名单quota_type；已识别累计Token额度为`tokens_lifetime`，其他为`unknown`，不记录供应商原始错误正文、凭据或上下文。这是供应商额度，独立于用户通话秒数，不据此修改用户余额或改变现有通话终态枚举。

测试passed写verified草稿投影、failed写failed/off、error写unverified/off，替换旧强制锚；测连不写能力状态，测试不发布active。强测需非空测试用户名单且仅允许unverified/stale，failed/verified/all拒绝；reason仅留长度与hash审计，当前运行消费缺口TD-042不被强测成功响应掩盖。

六能力声明/证据/运行有效值是三个不同事实。指纹、TTL、过期/跨版本证据规则见[data.md](data.md#configuration)；没有公开任意证据导入接口。当前profile与测连发布联动缺口保留TD-041，不能描述为已经完整门禁。

<a id="master-quota"></a>
## 独立总开关与人工额外时长

| 方法 / 完整路径 | 权限 / 请求 | 结果与约束 |
|---|---|---|
| GET `/api/admin/voice/master-switch` | 五角色 | enabled/version/updated_at/updated_by；独立发布行，缺失或无效失败关闭 |
| POST `/api/admin/voice/master-switch/publish` | super_admin/tech_ops；严格bool enabled，严格int expected_version>=1 | 乐观锁；相同值不升版本。开启校验已发布语音包/人格/凭据/能力条件；关闭不要求通过开启检查；DB与审计同事务 |
| GET `/api/admin/voice/master-switch/diagnostics` | 五角色 | no-store；当前进程自动发现/信任地址、实例与版本、解析时间；最近一次诊断；UTC当日保留的首连/重连拒绝观测，缺失不视为零 |
| POST `/api/admin/voice/master-switch/diagnostics/probes` | super_admin/tech_ops | 每账号3秒限频；强制刷新DNS并签发独立30秒单次诊断票据，返回probe_id/ticket/path，不创建通话或改变总开关 |
| GET `/api/admin/voice/master-switch/diagnostics/probes/{probe_id}` | 五角色 | 读取该次诊断，结果保留300秒；不存在或过期404，存储不可用503 |
| WEBSOCKET `/api/voice/diagnostics/stream` | 独立诊断票据 | 走与通话相同的Nginx入口和Origin/TLS守卫；子协议 `voice.v1,ticket.<诊断票据>,device.diagnostic`，票据放请求头不进URL，绑定Host且Redis原子消费。发送ready、等待3秒ack、再记录消息往返passed；未通过守卫拒绝握手并记录可读原因 |
| GET `/api/admin/voice/users/{user_id}/quota` | super_admin/ops_admin/observer | quota_date,daily_free_seconds,free_remaining_seconds,extra_remaining_seconds,remaining_seconds,version |
| POST `/api/admin/voice/users/{user_id}/quota/extra` | super_admin/ops_admin；严格int seconds 1～86400、expected_version>=0 | 单用户加时、版本冲突409，账户与审计同事务；不支持减时/批量修改 |

总开关 `voice_call_master_switch` 独立于运行配置与话术，旧 `global.enabled` 仅保留兼容。开放范围、维护和软停仍独立生效。新发布每日额度对已用/未用旧账户均按当前额度减已用秒数计算，保留额外秒数，不把存量300秒账户永远冻结在300；快照中的通话规则不因此改写。

诊断票据使用独立 Redis 命名空间，不能用于真实通话，真实通话票据也不能用于诊断。诊断不访问Provider、麦克风、业务通话/配额表，不混入 `voice.ws.rejection` 业务观测。结果为pending/passed/failed；60秒后、进程或信任版本变化后不得作为当前健康证明。缓存不可用、未收到结果或只有DNS成功时不报链路通过。本地显式HTTP模式单独标记，不能作为生产HTTPS验证。

<a id="admin-ops"></a>
## 运维与危机

| 方法 / 完整路径 | 权限 / 语义 |
|---|---|
| GET `/api/admin/voice/ops/active-calls` | super_admin/tech_ops/observer；活跃元信息，无正文 |
| POST `/api/admin/voice/ops/soft-stop` | super_admin/tech_ops、CONFIRM；阻止新建，不强结束既有 |
| POST `/api/admin/voice/ops/hard-stop` | super_admin/tech_ops、CONFIRM；停止新建并请求结束既有，逐项报告结果 |
| POST `/api/admin/voice/calls/{call_id}/force-end` | super_admin/tech_ops、CONFIRM；幂等结束，报告结算/清理状态 |
| GET `/api/admin/voice/crisis-records`、`/crisis-records/{record_id}` | 仅super_admin；列表page默认1/page_size默认20最大100，AI事故优先、时间/id倒序；列表不含原文/命中词，详情仅未过期时含content_plaintext/matched_keyword；逐记录（空列表也有一次）审计/no-store；不提供危机导出 |

<a id="admin-records"></a>
## 通话记录、导出、删除与任务

| 方法 / 完整路径 | 权限 / 语义 |
|---|---|
| GET `/api/admin/voice/calls` | super_admin/ops_admin/observer；分页/过滤、默认不含已删除记录 |
| GET `/api/admin/voice/calls/{call_id}` | 同上；公开元信息及合法未到期摘要 |
| GET `/api/admin/voice/calls/{call_id}/turns` | 同上；仅有效正文投影；after>=0、limit默认50最大200 |
| GET `/api/admin/voice/calls/{call_id}/usage` | 同上；账本、有效/计费/免费/额外秒数 |
| GET `/api/admin/voice/calls/{call_id}/config` | 同上；冻结快照脱敏副本，不回写历史；super_admin可见credential_ref及当前configured布尔，ops/observer只见configured；credential_revision_ref都隐藏 |
| GET `/api/admin/voice/calls/{call_id}/audit` | 同上；通话相关审计 |
| GET `/api/admin/voice/calls/{call_id}/debug` | 仅super_admin；有效期内生成正文/推理诊断；不包含隔离危机原文 |
| POST `/api/admin/voice/calls/export` | super_admin/ops_admin，observer显式拒绝；严格call_ids 1～100，去重、缺失则全批404；只导出call_id、turn_index、user_text_final、assistant_text_effective、effective_text_expires_at五字段有效转写投影，固定now、按call_id/turn_index加锁校验后审计，成功data为items/snapshot_at；过期/隔离行不输出空壳 |
| DELETE `/api/admin/voice/calls/{call_id}` | 仅super_admin；先锁任务设置删除围栏再清理，保留账本/成长/已成功向量及必要元信息；成功data含call_id/changed/cache_keys/deleted_at，不含完整对象；异常503固定提示；不等于账号注销 |
| GET `/api/admin/voice/calls/{call_id}/jobs` | super_admin/ops_admin/observer/tech_ops；kind memory/postprocess/followup、after/limit；只给任务元信息，符合条件才返回retry_path，无提取快照或正文 |
| POST `/api/admin/voice/jobs/{job_id}/retry` | super_admin/tech_ops；失败记忆任务满足保留期/围栏/快照条件才允许补跑，返回job_id/job_type=memory/status/attempt_count；累计尝试不重置，不增加耗尽的自动预算 |
| POST `/api/admin/voice/summary-jobs/{job_id}/retry` | super_admin/tech_ops；失败摘要任务的受限补跑 |

列表 Query：page默认1、page_size默认20最大100、user_id、status、end_reason、provider、model、config_version、summary_status、memory_status、postprocess_status、interrupted、expired、cleared、audit_view；deleted只在audit_view使用；started_from含起点/started_before不含终点，UTC时间。**尚不支持voice_id过滤**（TD-043）。

上述记录读写实施R04审计：每请求摘要和call_reference使用同request_id；列表过滤白名单，provider/model/end_reason等自由文本仅散列，不记未知参数、正文和密钥。合法身份的拒绝与业务失败同样留痕；未认证不伪造管理员身份。审计失败不返回成功正文。导出和详情共享保留期/删除/安全投影，不能从调试正文回补有效正文。

<a id="admin-metrics"></a>
## 指标与成本只读接口

五角色均可读，前缀 `/api/admin/voice/metrics`：GET `/dictionary`、`/daily`、`/observations`、`/history`、`/billing-preview`。daily/observations要求day；history要求start/end，daily/history可选simulated_pricing=false；history最多31日。口径、空值和维度以[data.md](data.md#metrics)为唯一事实定义；看板不能用UTC重试样本替换业务日分母。

- daily从持久化源只读计算；history读已物化日聚合，标记 `current_durable_state`；observations读短期Redis样本，字典提供来源/单位/空值原因。普通估算未配置价格返回null，显式 `simulated_pricing` 使用模拟单价和独立维度。
- billing-preview要求起止日与账单起止日对应，含首尾最多31日、同币种三位大写、unit minute/second、非负十进制单价/账单成本，6位ROUND_HALF_UP。只计算返回，不写真实账单，不以模拟数据冒充商业对账。

<a id="admin-prompts-playback"></a>
## Prompt 只读与管理播放

- GET `/api/admin/voice/prompt-view`、`/prompt-view/{prompt_key}`：super_admin/ai_trainer/observer；7个Tab展示10个当前执行源码模板：call_answer、recall、memory、summary、time_low、silence_confirm、goodbye、silence_fallback、closing_review、followup_review；保留占位符，不拼出用户私有单通完整Prompt。会前 `context_pack.voice_instruction_template` 仍是配置页的独立可编辑模板。
- POST `/api/admin/voice/config/test-playback`：super_admin/tech_ops；独立NDJSON流 `audio/playback_end/result`，不采麦克风、24k PCM，不改变正式能力。
- POST `/api/admin/voice/config/test-playback/{test_id}/ack`、`/api/admin/voice/config/test-playback/{test_id}/stop-ack`：同角色且原管理员；绑定call/session/reply/audio_bytes（最多4MiB），仅实际音频播放完成后ACK；stop-ack包含真实播放时长与停止事实，played_ms与字节/48取整一致。过期/身份/状态冲突409，格式422。Redis只存短效身份，默认60秒；单管理员一个探针，Provider45秒/总体60秒上限。收到音频不等于实际播放成功。

能力测试同时支持Accept: application/x-ndjson：复用audio/playback_end/result和播放ACK，独立事务提交证据/草稿投影/审计。管理截断按实际已播前缀512查询→513截断→512读回，目标/ACK/前缀不唯一或不匹配为error/unverified；音频只在本请求内使用，不保存PCM。每次探针只获一个指定操作权限，不进入业务snapshot或自动重试；keep_alive不发送push_to_talk专用515。命中回答不证明RAG生成等待门，未知/超时不当成可信不支持。

<a id="memory-write-recovery"></a>
### 语音记忆源写入、索引与恢复边界

本节登记已实现契约；2026-10-13本地Docker环境`local-docker:lxmfor`已完成S15清理/保留核验并开放epoch2，旧库及旧隔离分区已退役。实际版本、验证和保留风险见唯一STEP §3.39。

原doc_id/embedding、Stable Key、排名及配额保持。writer回执区分源结果与索引结果，`MemoryWriteResult(str)`/`VoiceAtomResult(str)`保留旧字符串兼容并携同一receipt；准确字段唯一见[记忆写入接口](../memory-knowledge/api.md)。trace仅证明源曾确认，不等于BM25索引ready。

prepared且确证未发送时只dispatch原intent；unknown仅reconcile原tag。源确认后才提交trace；source外层20秒wait保持，取消/超时/trace提交失败后复读原operation、补trace及独立修索引，不重新提取。提取ready快照中的原writer配置与source_entry见[语音持久上下文](data.md#memory-write-context)。

原子写与retention/删除清理共用call gate，先gate再SQL，写入另持doc gate。trace前后两段短事务都核原writer epoch、call/cleared/deletion、job token/lease/turn与trace顺序；独立源事务期间不持同fence行锁。已开始原子写先完成再删除，删除先完成则拒绝后续新写。MySQL连接级call gate最多等待20秒后busy拒绝，SQL提交不释放gate，退出释放失败使连接失效；这不改变提取模型45秒请求/50秒墙钟/任务lease210秒/原2次退避策略，不新增全渠道事实排序保证。

明确environment时语音HTTP/WS、scheduler及迟到失败回调核原env/epoch/target，识别cleared。业务fence、外部排空确证及停写维护资格见[记忆接口](../memory-knowledge/api.md)，不能由不明外部结果推定安全开放，也不重派未发送旧intent。

<a id="memory-dotproduct"></a>
### 既有实时/会前消费者的 DotProduct 兼容

实际query严格L2归一化，会前直接HTTP不依赖上游已归一化。实时/会前分数消费 `bounded_dotproduct_score`，合法[-1,1]及绝对1e-6传输舍入容差，边界夹到±1；拒绝非有限、布尔和真正越界。分数越大越相关，实时原0.7门槛、会前原非负选择保持。

原TopK、时间/quality/expiry过滤、去重、数量、缓存、前述会前构建/实时投递预算和迟到丢弃保持；本步只适配DotProduct，不升级延期读取算法。此函数不用于新链rerank或BM25。target与embedding参数来源及普通Agent/直接HTTP/缓存/CRUD/星云/后台测连的公共适配唯一见[记忆接口](../memory-knowledge/api.md)；本轮准备配置同目标证据不代表所有业务入口已激活。

## AppShell 源码增量（2026-10-23）

仅同步H5退出/本地清理与占用接点，不改变Provider、配额、计费、服务器结束/核实协议。Safari/Chrome的iPhone真实接通、听到远端语音、主动挂断后麦克风指示消失且BGM不恢复已有用户证据；其余权限/时序/目标环境仍按[唯一记录](../../../design/h5-appshell/steps-verified.md#8-h5-appshell-step进度)保留待验。

<a id="appshell-delta-08"></a>
### BGM准备与清理占用

语音能力通过后取得 call 租约并关闭本次 BGM；实际暂停/静音/gain归零屏障确认后才 resume/getUserMedia。离页先同步停止本地输入/输出/计时，异步未知清理保留原身份、原attempt、原call；原key核实不创造新拨号。远端cleanup_pending=false和本地实际清理共同构成释放依据，不以401/WS断开/终态文字替代。 CallOwners按原principalId/authEpoch/attemptKey/requestIdentity持有清理，页面卸载不丢unknown；旧key只核实/结束原call。VoiceAudioTransport通过当前build的Resources取得锁定Worklet URL，无可变路径fallback；通话独立context不会销毁BGM图。
