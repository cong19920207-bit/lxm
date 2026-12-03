# 每日星语客户端与接口

- 文档 ID 为 `contract-daily-star-api`，权威状态为 `canonical`，功能范围为 `daily-star`。
- H5 使用 `/pages/xingyu.html`。以下 HTTP 路径共用前缀 `/api/daily-star`，JSON 接口沿用项目 `ApiResponse`。

星语在主站排行统一归 `main/xingyu`。摘要与今日详情分别观察实际到达，一行有效正文在前台屏内可见才算展示。公共寄语与个人寄语单独判定。公共和塔罗各自区分历史列表到达和具体正文入屏。选座、主动跳过、再开当日结果、心愿列表与详情按实际动作或视图记。登录保存、首次抽牌及心愿操作依服务端成功回执。[专项使用数据](data.md#star-activity)

<a id="star-client"></a>
## 入口与访问

AppShell 和独立 H5 共用星语视图及查询参数。星语首页、选座、星语详情与历史、塔罗和心愿簿各子页均使用[公共 BGM 悬浮唱片](../bgm/api.md#悬浮唱片step-015)，打开心愿确认窗或登录弹窗时暂时隐藏。主页「每日星语」在开放时可供游客直接进入。总关时快捷按钮禁用，直达页显示关闭状态。星座详情、公共历史可匿名打开。个人寄语、账号选座、抽牌和心愿使用用户 Bearer JWT。登录成功恢复目标页，写操作需要用户明确触发。私有响应使用 `Cache-Control: private, no-store`。切换账号、页面、业务日或清理代次后，客户端丢弃旧请求的结果。[主页访问策略](../h5-app/api.md) · [开关例外与业务日](data.md#star-clock)

<a id="star-public"></a>
## 今日星座与公共历史

| 方法 | 相对路径 | 请求与可观察结果 |
|---|---|---|
| GET | `/scope` | 总开关 `enabled`、子项 `zodiac/tarot/wish`、北京业务日 `date`、默认浏览星座 `default_sign`。总关可读。 |
| GET | `/today` | 可选 `sign` 为十二星座英文标识，缺省按服务端日历选择。返回 `date/sign/available/disclosure` 和默认星座，有生效版时返回 `version/source/content` 及可用的 `moon_phase`。 |
| GET | `/history` | 必填 `sign`，`page` 从 1 开始，`page_size` 默认 20、上限 100。返回 `list/total/page/page_size`。含当日在内近 30 个北京业务日倒序，只列曾发布的日期。 |
| GET | `/history/{day}` | 必填 `sign`。详情读取指定日期和星座的生效版本。撤回或超窗时返回 `available=false`，省略正文。 |
| GET、PUT | `/me/sign` | 登录账号读到 `account_id/generation/sign`，未选择时为 `null`。保存需传同一账号、清理代次和星座，可携带操作 UUID `request_id`。 |

前四项接受可选 Bearer，带无效认证头返回 HTTP 401。正式稿 `source=formal` 的内容含日期、星座、单一关键词、主题、综合及事业／财富／感情／生活分项、幸运色名与色值、数字、物件、宜、忌和小梦寄语。备用稿 `source=fallback` 显示「今日生活灵感」，只展示实际可用的字段。空态可以重试。公共缓存按日期、星座和版本共享，每次读取先核对生效指针及下架状态。

游客选座只保存于当前会话。登录账号沿用自己的选择，采用游客选择须主动确认。历史筛选只影响浏览。星座插画、公共主题及两种首页的入口见 [H5 页面契约](../h5-app/api.md)。

<a id="star-tarot"></a>
## 今日塔罗与本人历史

| 方法 | 相对路径 | 行为 |
|---|---|---|
| GET、POST | `/me/tarot` | GET 区分 `undrawn/drawn/cleared`。POST 传 `account_id/generation/page_date/request_id`。同一账号同一天只占用一次，两个均匀随机选择确定 22 张中的一张及正逆位。 |
| GET | `/me/tarot/history` | 本人分页历史，无公共星语的 30 天限制。塔罗子项暂停时仍可回看。 |
| GET | `/me/tarot/history/{request_id}` | 返回同一次抽取的日期、方向、版本及固化的中文牌义。正常换版保留旧结果。安全撤回关联内容时保留原记录与当日占用，回看显示不可用。 |
| GET | `/assets/{version}/{card}/{digest}` | 已发布或正常退役的牌组用此地址读 WebP，`digest` 为 SHA-256 前 24 位。总关、撤回、审批或摘要不符返回 404，存储读取失败返回 503。 |

请求结果未知时沿用原请求 UUID 核对。跨日可找回原请求结果，新的请求携带过期页面日期会被拒绝。完整审核牌组才能新抽。逆位只旋转卡面，字保持正向。网络故障可重试同一张图，已安全下架的图按撤回状态显示。星语首页展示塔罗缩略图，抽牌前展示牌背。抽牌结果及历史详情在牌面下方直接展示解读。上述位置均省略素材生成方式的文案。牌面及牌背由后端核对状态后从项目私有 OSS 读取，验证字节长度与完整摘要，经网关返回 `image/webp` 和 `private, no-store`。[牌库审核与撤回](admin-ui.md#star-admin-deck)

<a id="star-wish"></a>
## 心愿簿

| 方法 | 相对路径 | 行为 |
|---|---|---|
| GET、POST | `/me/wishes` | GET 以 `scope=all/pending/realized/archived` 分页，返回本人记录和汇总。POST 以账号、代次、请求 UUID、正文及可选分类／期望日投递。投递成功后展示已审核的固定祝福。 |
| GET、POST | `/me/wishes/{wish_id}` | GET 只读本人详情。POST 携带绑定字段、操作 UUID、版本及 `action`，支持 `edit/realize/reflect/undo/archive/restore/delete`，需确认的操作校验 `confirmed`。 |

心愿正文和实现感想各至多 200 字。归档和恢复保留原实现日期及感想。版本冲突仅回最新条目标识、状态、归档位和版本。每账号 60 秒最多受理 10 次新建，先核对同代次已受理的请求。子项暂停时仍可查看本人记录及按条删除。正文、感想仅供本人读写，模型、记忆、聊天、审计、日志和访客统计均不接收原文。[事件与保留](data.md#star-activity)

<a id="star-greeting"></a>
## 小梦给本人的当日寄语

`GET /me/greeting` 返回当天的 `none/running/ready`，仅就绪时附 `greeting`。`POST /me/greeting` 绑定 `account_id/generation/page_date`，仅合格账号触发。当天同账号共享请求与重试预算。页面可先显示公共星语，缺少可用私人寄语时保留公共体验。

资格检查回看 48 小时。文字按成功完成的本人逻辑回合及其真实成员核对 `ChatSubmission.channel`，接受可归属的同一 `h5` 或 `open` 渠道。语音在同一话轮确认用户确实说话且小梦的回复实际播出。转写可读时按非空最终识别和播放进度或已播证据判断，单字回应也可计入。转写过期或清除后只接受足以证明原话轮合格的非正文证据，无法判断的跳过。

选题另看最近 7 天，只有当时可读的合格内容才可提取受控日常类别。模型只接收公共人设、版本化指令和获准的类别，可在无合适题材时自然问候。原话、心愿和实现感想均不作为输入。每次尝试及写回前复核开关、业务日和清理代次。[正文与计量保留](data.md#star-private)

<a id="star-cleanup"></a>
## 设置中的专项清理

`GET /me/cleanup` 读取本人当前清理代次。`POST /me/cleanup` 传 `account_id/generation/operation_id/confirmed`，总关仍可执行。`GET /me/cleanup/{operation_id}` 查询本人原操作，状态为 `accepted/processing/success/failed`。相同操作重放复用回执，旧代次写入拒绝。一次成功事务清理本人星座、塔罗解读、心愿和个人寄语，并推进代次。当天已用抽牌次数继续有效。[设置入口](../core-user-auth/api.md#star-settings-clear) · [数据库保留范围](data.md#star-private)

业务码 `10900` 表示关闭，`10901` 表示状态已更新，`10902` 表示结果暂不可用，`10903` 表示输入或操作无效，`10904` 表示投递过频。心愿字段校验失败的 HTTP 422 响应省略用户输入。
