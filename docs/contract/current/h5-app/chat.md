# H5 聊天输入、提交与回放

- 文档 ID：`contract-h5-app-chat`
- 权威状态：`canonical`
- 功能范围：`h5-app`
- 必读依赖：[H5 页面与身份](api.md)、[聊天接口](../chat-emotion/api.md#chat-voice)

以下规则适用于 AppShell 消息页和独立聊天页。访客沿用[开放页访问规则](api.md#开放页访客态)，登录后不自动发送或采麦。

<a id="voice-input"></a>
## 录音

1. 查询[录音和回复能力](../chat-emotion/api.md#voice-drafts)不申请麦克风权限。切换输入方式保留文字和光标。首次按[账号说明与授权规则](api.md#聊天语音消息的首次说明)处理，授权后立即释放，重新按住才录音。触屏可在明确操作后预加载采样模块。
2. 每次按住重查能力。麦克风就绪后从首个实际样本开始计时。草稿或连接未就绪时，本条采样只放内存，连接通过校验后按顺序上传单声道 16 kHz 音频和切区事件。客户端每包最多 640 个样本。松手立即停麦，补发余量再结束。取消时清空未传数据，迟到的草稿只作清理。
3. 无音轨的音频上下文最多复用 20 秒，切回键盘或离页释放。正常松手或录满只交一次 `{client_message_id,duration_ms,voice_draft_id,ready}`。草稿未创建时标识可暂为 null。上一条是否回听、就绪不影响下一次录音。

<a id="voice-queue"></a>
## 文字与语音共用发送队列

- 按用户确认发送或松手的顺序排队，文字入队前防连点 300 ms。队首调用 [prepare](../chat-emotion/api.md#voice-admission)。录音须等 `ready` 确认是本人同一份可提交草稿。首发沿用 `client_message_id`，只传文字或草稿引用之一。SSE 或状态 GET 确认受理即可放行下一条，无需等回复。
- `sessionStorage.chat_send_queue:v1` 在同标签页保留账号归属、未提交文字和顺序，重进后未发项须本人确认，退出或换号清除。AppShell 正常松手后同账号切页可完成原上传及一次提交。临时原声只放内存。完整超时仅由本人点击重传，调用原草稿 `retry` 并上传同一录音，缺原声或失效则重录。
- 未确认队首超过首次核实窗后停自动轮询，只能由本人明确放弃。响应丢失时按原身份 GET，未知不得当作放弃。等待项可取消。放弃流程暂停后，核实上一条已受理或已放弃，再由本人点击继续。可恢复文字重试保留原身份，不能原样重试的拒绝内容不持久保存，只在本页显示失败与取消。重试回复沿用点击时失败组和版本。

<a id="voice-bubbles"></a>
## 气泡与音频占用

- 按正式来源和消息 ID 合并历史与实时结果。完整可见按[已读规则](api.md#chat-unread)确认。用 `voice.audio_id` 获取[本人播放、文稿与回执](../chat-emotion/api.md#voice-media)。只接受约定的同源音频路径，票据放请求头，过期只重新授权一次。实际播放进度开始才确认已听。展开只查已有文稿，成功展示后确认，收起清空内容。
- 待补交的已听 ID 按账号隔离。轮换查询仍有红点的消息，`heard_id` 使用消息 ID，仅按 `listened_ids` 清除命中的红点。换号、离页丢弃迟到响应。收听变更未确认提示跟随所属轮的末条结果，失败重试复用原组按钮和快照。
- AppShell 使用 `AudioService`，独立页使用 `BgmPage`。录音登记 `recording`，回放登记 `short`，先停回放再采麦。拨号前停止回放并中止未松手录音。收到 `voice:audio-occupancy` 占用时禁止新播放或录音。隐藏、换号和离页回收本次资源，不重启录音，聊天音频不创建通话。
- 受理待回复期间，约 2～3 秒后开始间歇显示省略号，约 25 秒转为顶部「思考中」。录音或输入时暂停提示。终态或原页面失效后停止显示。提示不改变任何截止或费用。[计时上报](../chat-emotion/api.md#voice-timing)独立核对客户端动作及服务端阶段。

<a id="chat-client-timing"></a>
## 提交计时配置

本节登记已实现契约；2026-10-13本地Docker环境`local-docker:lxmfor`已完成S15清理/保留核验并开放epoch2，旧库及旧隔离分区已退役。实际版本、验证和保留风险见唯一STEP §3.39。

通过认证只读 [GET /api/chat/client-timing](../chat-emotion/api.md#client-timing-operation)取得 ApiResponse.data。CLIENT_TIMING随chat router/真实main导入校验，非法值启动拒绝；配置未就绪不POST，visible/online/pageshow合并恢复配置后继续原ID/原窗口。下面可配置字段对应同名uppercase环境变量，版本 `chat-client-v1:` 加参数摘要。

| 字段 | 默认 | 有效范围 |
|---|---:|---|
| text_status_poll_interval_ms | 2000 | 1000～10000 |
| text_status_poll_max_interval_ms | 10000 | poll_interval～30000 |
| text_status_poll_backoff_factor | 2 | >1且≤3 |
| text_status_max_inflight_per_target | 1 | 固定1 |
| text_status_max_inflight_per_page | 2 | 1～5 |
| text_admission_reconcile_window_ms | 240000 | 180000～300000 |
| text_client_transport_margin_ms | 20000 | server_wait_margin～60000 |
| text_local_submission_retention_seconds | 604800 | 180+server reconcile秒～server retention |

同时返回服务端派生 text_business_deadline_ms=180000、text_status_probe_timeout_ms（默认3000）、text_status_reconcile_margin_ms（默认60000）、text_server_wait_margin_ms（默认10000）、server_timing_config_version 及 timing_config_version，来源见[服务端计时](../chat-emotion/data.md#chat-timing)。客户端配置不是业务截止权威，不能延长原D。

<a id="chat-submission-sync"></a>
## 原身份核实、有界轮询与迟到隔离

`chat-submissions.js` Reconciler 在首次send/resend fetch前保存 `chat_submissions:<JWT user_id>` 最小 operation/request_id/首次时间/固定until/exhausted/有效代D/十进制revision/source user ID及sort_seq。无正文或凭据副本，终态清索引；AppShell卸载/退出/主体切换停止本地等待并清无归属草稿，不一概删除按原user白名单/期限保存的有效提交索引；新主体不能显示旧主体提交。规范UTF8 b64路径见[状态GET](../chat-emotion/api.md#submission-status)，meta前断线仍按原身份查询，不按文本猜测。

状态同步独立于历史cursor/loading/noMore；同target最多1、页面默认2在途，失败有限退避，probe取配置及剩余窗较小者。可信D+reconcile或首次未知核实窗固定，不刷新续期；耗尽停循环、显示待核实，以后显式回页仅一次GET。未核实不显示已失败/已保存，不自动POST；显式合法重发才建立新身份，资格来自[服务端资格接口](../chat-emotion/api.md#resend-eligibility)，POST再次校验。

按可信message ID、generation及十进制revision就地收敛；旧GET/SSE不覆盖新版本，assistant按ID去重，迟到history用户排回复前。资格GET不能覆盖其在途期间的新状态；全部异步POST/reader退出写UI须原user/UI epoch/send session/当前record匹配。

transport计时覆盖整个SSE读取，按首次submitted+180秒+margin或可信effectiveD+margin，finally才清timer。隐藏/离页/离线/退出仅停止本地等待，不取消服务端任务、不把未知判failed、不自动重发；本账号合法未知继续待核实，新账号不显示旧流提示。原页面视觉、键盘、300ms防连点及历史分页规则保持。
