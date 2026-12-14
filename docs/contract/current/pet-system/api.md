# 养宠接口与客户端

- 文档 ID：`contract-pet-system-api`
- 权威状态：`canonical`
- 功能范围：`pet-system`
- 实现入口：`backend/routers/pet.py`、`frontend/static/js/pet/`

## 客户端入口与鉴权

首页快捷区的养宠入口打开 `/pages/pet.html`。AppShell 使用 `frontend/templates/pet.html` 和 `frontend/static/js/pages/pet.js` 装配，独立页入口也可打开。两种入口均向游客展示小狗介绍。点击「登录后，接它回家」在当前页打开平台通用登录弹窗，取消后仍可浏览介绍。

登录成功后先恢复当前养宠页，宠物资料在页内加载。通常通过 `GET /api/pet/me` 读取当前账号的宠物。已有宠物时直接进入房间。确认没有宠物时停留在介绍页，取得开放状态后，用户再次点击「认识它，准备接回家」才进入取名流程。若暂时读不到领养开关，可点「重新读取领养状态」。已有宠物的账号进房无需等待该开关。

资料请求返回 HTTP 401 时回到当前养宠页的游客介绍。入口的资料、领养开关和待确认领养结果查询各最多等待 30 秒。资料超时或其他读取失败时可点「重新读取」，也可返回 LXM 主页。重试读到宠物后即可打开档案或返回主页，无需等待回访请求。用户在养宠页开始其他操作后收到回访内容，可稍后回房间主动查看。已返回主页的用户停留在主页。重新进入养宠时会再次查询档案。

如果当前标签页保存着该账号上次尚未确认的领养，先查询 `GET /api/pet/adoption-result`。查到宠物时显示领养成功页，查明尚未领养时回到原确认页，由用户决定是否提交。查询失败时可重试或返回 LXM 主页，保留原请求，供下次进入时继续核对。已有宠物且保存着待确认的改名时，读取档案后进入改名结果核对页。登录与恢复只查询原结果，均不自动重放领养或其他写操作。

`GET /api/pet/intro` 公开返回固定小狗标识、年龄文案和当前是否允许领养。其余养宠 API 使用用户 Bearer JWT，服务端按当前账号核对归属。路由设置 `Cache-Control: private, no-store` 和 `Vary: Authorization`，账号切换或离页后旧响应不能更新新页面。权限、错误与数据写入以服务端结果为准。

对外程序另使用现有 API Key 调用 [`/api/open/v1/pet/*`](../openapi/api.md#pet-openapi)。必须先在平台领养；未领养时只提供入口引导，Open 不开放领养。已领养后的喂食、抚摸、陪玩、查询与记录复用同一只宠物，成功程序互动等同本人参与，查询不计活跃。H5 手势模式与 Open 程序计时模式不能互换完成入口，其他状态、占用及奖励规则共享。

改名的空值与纯空格在客户端阻止提交，非法名字显示可修改的输入提示；服务端已明确拒绝的参数错误不进入结果未知恢复。日常房间收起可选回顾后恢复互动操作区；首次回访引导未退出时仍保留“回到日常”入口。

## 房间互动操作

初见页顶部使用单一返回箭头，幼犬插画支持轻触问候。领养入口按登录状态和开放状态展示。日常房间左侧为返回 LXM 主页的箭头，中央身份按钮展示头像、名字、阶段与相伴天数并进入档案，右侧圆形按钮进入回忆。

饱腹、精力、心情使用食碗、闪电和笑脸图标，配合琥珀色、蓝色和莓红色的数值与进度条。数值取 `values`，读屏说明同时包含数值和 `state_labels`。320px 宽屏保留三位数和四个完整触控区。

房间底部毛玻璃操作栏包含四个入口。


| 入口 | 动作 | 入口下方提示 |
|---|---|---|
| 摸摸（主操作） | `POST /interactions`，`kind=touch` | 无 |
| 喂食 | `POST /feed` | `state_labels.satiety` 为“吃饱了”时显示“吃饱了”，仍可点击并沿用拒食回应 |
| 玩球 | 先选“自己玩”（`kind=play`）或“和小梦一起”（`POST /joint/invitations`） | `availability.play.reason=low_energy` 时显示“它困了”，否则共同玩球可用时显示“可邀小梦” |
| 合影 | `POST /photos` | “和小梦” |

- 入口不可用时保持可点击并标记 `aria-disabled`，点击后以消息提示原因：低精力用 `messages.low_energy`，其他按 `availability.*.reason` 映射文案。客户端不再把低精力的陪玩自动改为抚摸，`availability.play.alternative` 仅作提示依据。请求进行中的按钮仍为禁用。
- 维护中或宠物被另一端占用时，操作区下方显示对应状态文字；其他情况不显示说明文字。
- 互动进行中只保留底部一条提示栏（操作说明、辅助完成、取消），合影入口暂时隐藏，避免遮挡小狗的抚摸与拖球区域。共同玩球时附带“你来递球／小梦接应／一起完成”进度。
- 共同玩球完成后显示结果文字与“再来一次／好啦”；演出播放期间另显示“跳过演出”。演出结束约 8 秒无操作自动按“好啦”收起，只清理本地状态，不调用接口。
- 小梦的主动邀请在 `availability.joint_invitation.allowed=true` 且场景就绪时，于进入房间约 3 秒后以气泡显示在小梦身旁（原画坐标锚点，不遮挡面部）。“好呀”以 `initiator=invitation` 直接开始共同玩球；“等会儿”仅在本次进入房间内不再显示。玩球选择或成长留影提示展开时，邀请气泡暂时隐藏。
- 成长留影提示（`POST /photos/growth-prompt` 返回 `show=true`）以气泡显示在底部入口上方，含“一起留影／稍后”。成长页的留影入口不变。
- 互动回应消息在房间内显示于小狗上方。房间内文字不小于 12px；屏幕高度不超过 600px 时入口按钮缩小。

## 场景适配与音乐入口

房间以 `851×1848` 的原画坐标等比例居中铺满画布，屏幕比例不同时裁切超出部分，人物、小狗和球不按宽高分别拉伸。绘制、抚摸命中、球的拖动与可点击区域共用 `scene-viewport.js` 的正反坐标转换，视口变化时重新定位拖球区域。页面 SVG 图标保持原有固定正方形尺寸，介绍与成长图片沿用 `object-fit: contain`。

AppShell 和独立养宠页均使用公共 BGM 悬浮唱片，覆盖游客领养介绍、房间和各子页。唱片避让导航、底部操作区及玩球和邀请控件。公开幼犬、成长阶段及房间插画复用项目 `pet-assets/v4` 与生效外观映射。留影回看和事件册使用该次拍摄或对应历史快照的授权图片地址，按原始比例显示。

`tests/test_pet_responsive_browser.cjs` 覆盖实际构建壳与独立页的六种视口、DPR 1／2、状态读数和图标、圆形导航、毛玻璃操作栏、画布命中与实拖，以及互动前后唱片的可见性。

## 用户 API

以下路径相对于 `/api/pet`。成功响应使用共享 `ApiResponse`。业务失败以 `data.reason` 提供原因，鉴权失败走 HTTP 401。状态冲突和返回结果不确定时先核对原请求或尝试。

| 场景 | 方法和相对路径 | 约定 |
|---|---|---|
| 介绍与档案 | `GET /intro`、`GET /me` | 介绍不含个人数据。档案包含宠物状态及运行能力，读取档案可触发规则结算。 |
| 领养 | `POST /adopt`、`GET /adoption-result` | 提交 `name`、`acknowledged` 和 `request_key`。每个账号绑定一只宠物，结果查询不触发结算。 |
| 改名 | `POST /rename`、`GET /rename-requests/{request_key}` | 按请求键核对实际结果。改名不追改已归档的历史名字。 |
| 抚摸、陪玩和喂食 | `POST /interactions`、`GET /interaction-requests/{request_key}`、`GET /interactions/{attempt_id}`、`POST /interactions/{attempt_id}/finish`、`POST /feed` | 创建和按键查询共用原始 `request_key`，长度 1–96，至少含一个非空白字符，保留首尾空格。交互结算由服务端结合尝试状态与证据处理，记录已完成事实。 |
| 共同玩球 | `POST /joint/invitations`、`POST /joint/{attempt_id}/accept`、`POST /joint/{attempt_id}/pass`、`POST /joint/{attempt_id}/resolve`、`POST /joint/{attempt_id}/cancel` | 后四条操作同一尝试。服务端区分邀请、接应、传球、完成与取消。 |
| 留影 | `POST /photos/growth-prompt`、`POST /photos`、`POST /photos/{attempt_id}/prepare`、`POST /photos/{attempt_id}/capture`、`POST /photos/{attempt_id}/archive`、`POST /photos/{attempt_id}/cancel`、`GET /photos/{attempt_id}` | 拍摄提交场景快照及阶段、记录、资源版本。拍摄成功可回看，手动归档后才进入正式记录。 |
| 记录与发现 | `GET /records`、`/events/{event_id}`、`/album`、`/preferences/{key}`、`/birthday` | 日记录按业务日查阅，事件和发现显示已保存依据。相册支持游标，默认 20 条，最多 50 条。 |
| 活动与回访 | `POST /view-sessions`、`POST /view-sessions/{session_id}/heartbeat`、`POST /returns/entry`、`GET /returns/{return_id}` | 心跳提交递增序号、前台状态和页面场景。回访读取冻结的离开期间依据。 |
| 即时表达 | `GET /expressions/{event_id}` | 查询指定已保存事件的表达状态或结果。 |

共同留影的照片保存在私有 OSS，访问链接经本人或有权后台接口校验后签发。旧照片不可用时保留历史依据并标示不可用。手机本地下载是后续版本需求，见 [RP-007](../../../requirement-pool/active/pet-photo-mobile-download/RP-007.md#rp-007)。

## 生效范围与联动

- 生效配置分规则、素材、运行开关和 AI 四域。新领养绑定成长规则版本。后续状态结算与互动按适用规则执行，历史事实、已归档快照和已保存文字保留原依据。
- 新领养、互动、自动照顾与 AI 表达由独立运行开关控制。模型生成另受事实资格、预算和并发约束。调试请求使用模拟输入并计入调试与全局额度。
- 管理接口使用独立前缀 `/api/admin/pets`，见[后台契约](admin-ui.md)。持久化与版本边界见[养宠数据契约](data.md)。
