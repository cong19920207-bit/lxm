# 聊天语音消息后台

- 文档 ID：`contract-chat-emotion-admin`
- 权威状态：`canonical`
- 功能范围：`chat-emotion`
- 必读依赖：[后台角色](../_shared/auth-rbac.md#chat-voice-roles)、[普通聊天接口](api.md#chat-voice)、[数据与配置](data.md#voice-model)
- 相关技术债：[TD-045](../../../tech-debt/active/chat-emotion.md#td-045)

入口为「语音通话与消息 → 聊天语音消息」的 `admin/pages/chat-voice.html`。下列请求以 `/api/admin/chat-voice` 为前缀。先校验后台身份与操作角色，再按当前环境、账号和对象复核。开放、服务实测、普通聊天 Prompt 和真实音频授权分别管理。

<a id="voice-config"></a>
## 开放与发布

`GET /config` 返回环境、生效版本、脱敏依赖、通话音色来源、文字润色状态和[回复校验开关](api.md#chat-reply-checks)。有配置权限者另见凭据引用与配置状态、账号范围、草稿、修订、历史、差异、缺项、可选增强和同版验证结果。页面不展示密钥。未指定 `CHAT_VOICE_ENV` 或缺必要证据时不开放。

以下四项 POST 共用整数 `version, revision` 及 `reason`。事由为灰度验证、范围调整、紧急停用、切换资源或恢复历史配置。

| 路径 | 行为 |
|---|---|
| `/config/draft` | 传白名单 `config`，校验[结构、资源引用](data.md#voice-settings)及账号有效性，递增草稿修订。 |
| `/config/test` | 只核验已保存草稿与依赖证据。返回 `missing, diff, revision, passed`，不触发计费。`chat_voice_checked_revision` 保存同版校验摘要。 |
| `/config/publish` | 要求 `confirm=CONFIRM`。锁内复核版本、修订、名单及依赖摘要，缺证或失效不得生效。通过则产生新版本，保留历史。 |
| `/config/rollback` | 传历史 `target_version` 及单侧 `direction=recording/reply`。取该方向及其资源，另一侧沿用当前生效值，只生成新草稿。版本 0 为默认关闭。 |

字段不合法、修订冲突、确认不符、测试失效分别为 `20071, 20072, 20021, 20022`。变更、拒绝、差异及缺项进入操作日志。两项回复校验即时开关独立于上述草稿流程。

### 运行判定与本机试用

录音与回复分别查同环境、终端、账号及实测依据。录音另需按住、设备可采集、说明确认、麦克风授权、识别和私有存储。回复另需可播放、时间充足、已发布音色、服务基线与持续有效的许可。合成和提交只可收窄冻结时的能力，不换音色或恢复过期权限。关闭新录音或回复不撤销已有正式媒体。

首次正式发布前，只有 `CHAT_VOICE_ENV=local`、`VOICE_ALLOW_INSECURE_LOCAL=1` 且正式版本 0 时可试用。单账号指定正整数 `CHAT_VOICE_LOCAL_PREVIEW_USER_ID`。全账号须清空单账号值，设置 `CHAT_VOICE_LOCAL_PREVIEW_ALL=1` 且 `MEMORY_RUNTIME_ENVIRONMENT_ID=local-docker:lxmfor`。只允许已识别 H5 的本人登录态，沿用已发布通话音色、`doubao_s2s`、私有存储、独立回放密钥与设备授权，只用 Standard。

`local_preview` 对全账号显示 `{all:true}`，单账号只向写入角色显示 `account`，其余为 null。试用不签发验收记录。已有发布历史或撤回后不能借试用重新开放。结束试用时清空对应变量并更新后端运行环境。

### 生产环境单账号限时验收

生产在正式范围全部关闭时，可用服务端 `CHAT_VOICE_ACCEPTANCE_WINDOW` 指定一个测试账号。依次填写账号 ID、已生效聊天语音配置版本、已生效通话配置版本、开始 Unix 秒，以 `:` 分隔。只允许正整数，不接受名单或全量。开始后 24 小时失效，重启不延时。清空该变量并更新后端运行环境可提前撤回。发布新版本也会使原授权失效。

仅支持桌面 Chrome、iPhone Safari、安卓 Chrome 的本人登录态。要求 production 环境、有效回放密钥、私有存储配置、当前资源的识别实测和 Standard 同音色基线，禁止本机试用或不安全传输开关。设备授权、禁听、发送和交付时限照常执行。只用 Standard，实际使用按真实聊天存储和计量。结束时已开始的合规录音仍可完成，尚未提交的回复重新核验。

`GET /config` 在授权有效时返回 `acceptance_window`，包括 `terminals`、`expires_at`（Unix 秒）和 `account`（只读角色为 null）。试用不更改正式范围、分端验收或发布校验结果。后台草稿不能创建、续期或扩大此授权。

### 生产环境分端人工放行

从生效 V2 起，iPhone Safari、iOS Chrome、安卓 Chrome、微信内置浏览器、桌面 Chrome 的「用户发送语音」和「小梦语音回复」可分别关闭、指定账号或向全部合格账号开放。下拉框显示草稿，当前生效范围另列。保存、测试都不影响线上范围。

1. 只调整终端范围，保存草稿。正式验收未覆盖的变更满足放行条件时，超级管理员可见 `manual_paths` 和待放行标记。范围已验收或仅关闭时走普通发布。
2. 超级管理员选择「范围调整」并测试草稿。缺少分端验收时 `passed` 和 `tested` 仍为 false。若当前草稿、依赖和测试摘要匹配，后台返回 `manual_available=true`，显示人工放行入口。
3. 核对全部差异、放行方向及缺项，输入 `RELEASE V{下一版本号}` 并二次确认。`POST /config/manual-publish` 提交原 `version, revision, reason, confirm`。服务端持锁复核管理员、草稿、名单、验收依据和服务依赖。成功返回 `manual_published=true`，整份草稿生效。审计记录放行方向、范围及验收缺项，不生成验收报告。

人工放行只豁免对应方向的分端验收。必须具备生产私有存储和回放密钥，禁止本机试用和不安全传输。录音要求当前识别实测，回复要求已发布音色和同音色 Standard 基线，不人工放行增强语气。凭据或增强配置变更不能与人工放行一起发布。设备授权、禁听、时限、对象及本人资格照常核验。

`manual_active` 列出当前靠人工许可运行的「终端-方向」。每次发布保留未改动且仍有效的许可。关闭、改范围、提交或撤回分端评审只撤销对应方向的旧许可。重开须有正式验收或重新人工放行。单侧回滚只恢复草稿值（`restored_draft`），需人工放行时先重新保存草稿再测试。

首次 V1 升 V2 仍限 R1、账号 1 验收窗口有效、通话音色 V5、两项凭据均为 `doubao_s2s`，桌面 Chrome、iPhone Safari、安卓 Chrome 的六个方向从关闭改为全部合格账号，微信、iOS Chrome 与增强均关闭。后续分端放行不依赖该窗口。

<a id="voice-trials"></a>
## 服务测试与对比试听

- `GET /service` 展示资源、凭据是否配置、「林小梦 · 已发布通话音色」的版本与参数、服务基线及增强验证时间。只读角色看生效组合，配置角色测试最近保存的版本。
- `POST /service/recognize` 与 `POST /service/compare` 提交随机 `id`、`version, revision, confirm_cost=true`。识别仅用固定摘要的本地合成录音。对比只另收预置 `sample, style`，单项为通话、自然、指定增强 3 份，`all` 为 9 份。不能指定地址或自由文本。先提示费用，失败即停，不自动重发。
- Redis 按环境、操作者、测试号保留 30 分钟。`GET /service/trials/{trial_id}` 只恢复本人的缓存，过期或未完成返回错误，不重新生成。试听统一用 WAV，字母和模型对应关系留在服务端。测试调用单独计量，不写正式聊天、记忆或音频，不记录原声、转写、签名或凭据。
- `POST /service/review` 仅收 `id, votes`。每段核对 `same, tone, quality, preference`，重查版本、环境、音色、资源及映射，提交后才展示模型、控制、时长和结论。通话与自然均须音色相似、清晰合适，自然不能为「不喜欢」。增强另须音色相似、语气正确、清晰合适且偏好不低于自然。结果通过 `admin_config` 的 `chat_voice_proof_*` 和 `chat_voice_trial_*` 分别保留。

<a id="voice-acceptance"></a>
### 分端验收凭据

已鉴权的内部流程用 `chat_voice_acceptance.target` 取候选快照，核对原始报告后用 `register` 加锁复查。仅有效、未锁定的超级管理员和技术运维可登记。没有 HTTP 写入口。`chat_voice_terminal_{环境}_{终端}` 分方向保留报告 SHA-256、检查项、范围、绑定摘要、服务版本及增强。`scope.mode=off` 单侧撤回。日志留操作者、方向、范围类型与数量、报告摘要及检查项。登记后仍须履行配置发布流程。

| 适用范围 | 必需检查 |
|---|---|
| 两方向分别核验 | `device, hard_rules, timing, rollback`。保留设备及浏览器版本、实测范围和原始证据。核对环境、终端、方向、服务身份及版本，账号名单只覆盖其子集。 |
| 录音另需 | `gateway, asr, private_recording, owner_playback` |
| 回复另需 | `playback, recovery, model_review, standard, verbatim`，并绑定生效模型、模板及解析依赖。 |

`passed_since` 按基础和各增强分别保留最近连续通过的起始版本。基础失效则旧端侧结论失效。增强失败只停用该项，保留仍有效的 Standard，该项恢复后需重新验收。扩大范围要覆盖所有涉及终端。配置草稿、单独资源键、试音页和本地体验反馈都不能替代同版分端凭据。

<a id="voice-records"></a>
## 发送记录与逐轮核对

- `GET /records` 按原组首次受理的北京时间自然日查询，`start, end` 含首尾日，`page` 默认 1，`size` 默认 20、最大 100。支持 `cohort, explicit, unsatisfied` 等筛选。技术运维仅可看故障字段，AI 训练员只看统计汇总。
- `GET /records/{generation}` 按原组展开输入、Step5、校验、加工、交付、记忆六个节点。核对当时终端、模型与版本、关系等级、近十轮频率、原稿条数、原始与生效动作、目标位置、计时、失败和当前重试依据。
- `GET /unsubmitted` 只列有准备证据的未受理和已放弃项。`GET /sources/{uid}/{mid}` 仅在有[会话读取权限](../admin-security-accounts/api.md#voice-conversation)时逐条核对原文，来源不可用返回 404。不随记录列表返回原文或播放资格。

<a id="voice-access"></a>
## 单条音频授权

`GET /access` 仅超管查名单及审计。`POST /access` 传 `environment, admin_id, action=grant/revoke, reason`。只能向其他有效超管授予。仅一个超管时可在服务器受控环境设置 `CHAT_VOICE_ADMIN_BOOTSTRAP` 的 `environment, admin_id, reason`，显式运行 `backend.services.chat_voice_access` 预置一次，已有历史不得重放。撤销先提交，再补记审计。

`POST /access/issue` 仅接收单条 `user, message, environment, reason`，复核名单、授权和业务事由，专属审计及普通日志成功后才发票。`GET /access/read/{uid}/{mid}` 使用 `X-Chat-Admin-Ticket`，票据绑定本次登录与目标，120 秒失效。每次请求重查授权，禁止以普通会话查看权限播放。

<a id="voice-usage"></a>
## 统计与计量

`GET /stats` 返回无正文汇总。原组按首次受理日，重试按当次受理日，正式语音按发送日，用量按实际调用日。先排除被替代代次，在组内确定首个结算结果和最终状态，再按各自有效要求筛选。待定、重试中及改口单列。分位数使用最近秩法。

明确语音请求分别看首次、最终和每次尝试的完整满足率，并分希望语音与只收语音。仅完整核实的目标计入满足数。明确可核准的目标即使缺稿位也进入分母，不补造气泡关系。分段朗读有一处转文字就不算该段完整。成功但目标未核实记 `unverified`，即使全为语音也不计完整。已终结失败计未满足。另列选用、实际交付、目标、气泡与技术回退比例。

`GET /usage` 分开正式与测试，只有会话明细角色可逐笔追溯。按调用号去重，取消保留已知识别时长，重收回执不累加。ASR 与通话样音按毫秒，TTS 按计费字符并记录实际模型、目标语气、耗时、结束状态及错误分类，存储请求按次，回放只计实际读取字节。私有存量为当前登记字节，未确认临时对象单列，存量估价不代表月度实付。

服务端 `CHAT_VOICE_PRICES` 为 JSON 数组，含 `environment, kind, resource, region, tier, model, unit, start, end, basis, currency, price, per`。按 UTC 调用日匹配，价格区间左闭右开，地域和等级分别取 `CHAT_VOICE_PROVIDER_REGION`、`CHAT_VOICE_PROVIDER_TIER` 或对应 `CHAT_VOICE_OSS_REGION`、`CHAT_VOICE_OSS_TIER`。仅唯一匹配且依据、用量齐全时按 `quantity × price / per` 计价，未知或重叠不报金额。

<a id="voice-cleanup"></a>
## 告警、撤权与清理

`GET /alerts` 和 `POST /alerts` 只供超管与技术运维使用。按 `environment, code, reference` 去重，处理 `resolution=handled` 后才能复核为 `verified`，均写操作日志。读取和播放出口另有同步保护与脱敏错误日志。

`GET /cleanup` 查看清理项，`POST /cleanup/retry` 仅传 `id, environment, reason`。服务端重查原授权、归属、引用、目标与状态，只重试已授权失败项。删除失败不恢复访问，失败与处理结果记日志。调度器每 30 秒扫描清理任务，每 5 分钟巡检及补记撤销审计。退出只撤销该用户活跃草稿，删除管理员、记忆向量、通话或养宠数据不触发普通聊天删除。[整批维护](../memory-knowledge/api.md#voice-reset)沿用原独立授权。
