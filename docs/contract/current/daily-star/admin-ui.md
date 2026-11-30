# 每日星语管理后台

- 文档 ID 为 `contract-daily-star-admin`，权威状态为 `canonical`，功能范围为 `daily-star`。
- `/admin/pages/daily-star.html?section=content|deck|settings|runs` 对应每日内容、基础数据、业务配置、运行与记录。下列接口共用前缀 `/api/admin/daily-star`。

<a id="star-admin-access"></a>
## 权限、确认与回执

`GET /permissions` 返回当前角色及可执行动作。五个后台角色均可查看菜单、草稿、任务和汇总，按钮根据实际权限显示。每次写请求由服务端核对登录会话、角色、动作、目标和实际变更字段。[项目后台认证与角色](../_shared/auth-rbac.md)

| 动作 | 可操作角色 |
|---|---|
| 公共内容、牌库、固定模板、三个子开关 | `super_admin`、`ops_admin` |
| 两条模型配置、受控试跑、发布 | `super_admin`、`ai_trainer` |
| 调度配置与私有排错 | `super_admin`、`tech_ops` |
| 重试合格的公共失败任务 | `super_admin`、`ops_admin`、`tech_ops` |
| 开启总开关 | `super_admin` |
| 关闭总开关 | `super_admin`、`tech_ops`。技术运维紧急关停后，重开仍须超管。 |
| 查看全部星语审计 | `super_admin`、`observer`。其余角色按业务范围查询。观察者沿用全局只读限制。 |

受控变更使用 `operation_id/reason/expected/target/value/confirmed`，模型发布另用 `confirmation`。普通发布同时核对已见修订、目标版本、受控原因和二次确认。重复请求用 `GET /operations/{oid}` 核对原回执，操作号与动作或目标不符时拒绝。业务变更和星语专属审计同事务提交，审计失败回滚。后台业务码 `20400/20401/20402` 分别代表输入或确认无效、版本或操作冲突、提交未确认。

<a id="star-admin-content"></a>
## 每日内容

| 方法 | 相对路径 | 用途 |
|---|---|---|
| GET | `/content`、`/content/{day}/{sign}` | 按日查看十二星座的前台状态、候选或草稿、天象、规则和版本。列表可筛星座、前台或处理状态。 |
| POST | `/content/{day}/{sign}/{verb}` | 支持 `save/validate/publish/correct/repair/block/unblock/withdraw/restore`。人工保存产生独立候选并清除先前校验。人工拦截或撤回优先于自动生成、发布和补齐。历史修复保留原业务日。 |
| GET | `/content/{day}/batch/preview` | `mode=generate/retry`，可选 `sign`。服务端根据所见修订、目标、状态及角色计算可选项和跳过原因。 |
| POST | `/content/{day}/batch/run` | 按各星座的预览引用入队，两个后台入口复用同一批次及操作号。逐项返回原任务、入队任务、成功、失败或跳过原因。定时任务恢复中断批次。 |

生成草稿、校验、公开生效和安全下架各有独立动作。次日候选待目标日才生效，不能用过期预览覆盖已换版的内容。技术运维只能重试合格失败项。

<a id="star-admin-deck"></a>
## 基础数据与牌组

| 方法 | 相对路径 | 用途 |
|---|---|---|
| GET | `/decks`、`/decks/{version}` | 查询牌组、牌序、正逆位解读、来源、审批、缺项及与生效版的差异。 |
| POST | `/decks/{version}/create`、`/decks/{version}/{verb}` | 建立版本草稿，支持 `edit/review/validate/publish/withdraw`。经授权确认才切换生效版。 |
| POST | `/decks/{version}/images/{card}` | multipart 提交 WebP 和含来源、权利依据的 `meta`。服务端检验格式、比例及大小，在项目私有 OSS 按内容摘要写入并回读，已有原件可复用。 |
| GET | `/decks/{version}/images/{card}/{digest}`、`/decks/{version}/impact` | 前者是经后台授权的素材预览，后者核对撤回影响范围。 |

导入草稿清单 `lxm-night-v1` 后，逐项审核 22 张大阿卡纳牌面、1 张牌背及 44 组正逆位中文关键词、牌义和生活提示。每个图像登记版本、来源、权利及摘要，原创图内嵌制作标识。英文标识和关键词取自固定版 Tarotoo v2.0.0 数据，仓库保留其 MIT 许可。测试标记仅可用于显式允许的隔离会话。整套通过校验才允许新抽。正常换版保留旧图，安全下架使关联历史显示不可用，无关牌图仍可读。用户页使用专门的素材接口。[H5 图片交付](api.md#star-tarot)

<a id="star-admin-settings"></a>
## 业务配置

`GET /config/{path}` 读取当前值、草稿及版本、差异、实际生效时点和历史。`POST /config/{path}/{verb}` 按路径执行 `save/restore/publish`，模板另有 `review`，模型另有 `trial`。恢复历史生成新草稿，发布才改变运行配置。固定规则只读。

| 配置路径 | 生效条件 |
|---|---|
| `switches`、`schedule` | 开关按字段差异授权并校验修订，重开保留已配置子项和人工限制。调度显示北京时间的下次预生成时刻及目标业务日。 |
| `model-public`、`model-personal` | 两条路径分别配置模型、提示词、思考模式、Token 上限及重试。发布前须有当前路径、同版草稿的服务端通过记录，填写原因及准确的 `CONFIRM`。公共试跑使用公共天象，个人试跑仅使用虚构话题。发布影响下一次生成，已开始的任务保留原引用。 |
| `template-fallback`、`template-blessing` | 可加载项目中文候选并保存草稿。生效需独立审核、确认发布和内容安全复检。已有公开快照保留原版本。心愿祝福使用已审固定文案。 |

牌义、模板和人工公共稿的审核共用项目已发布敏感词库。检测不可用时保留待审状态和原生效版。[安全检测与模型计量](data.md#star-generation)

<a id="star-admin-runs"></a>
## 运行与记录

| 方法 | 相对路径 | 返回范围 |
|---|---|---|
| GET | `/runs/summary` | 北京日期及截止时点，全站与模块可识别登录账号及占比、同一初始访问群的 D+1/D+7 回访、游客设备、十二星座互斥覆盖、账号日、心愿历史成功量与当前留存。公共模型、个人模型与试跑独立计量。 |
| GET | `/runs/tasks` | 按日期、路径、星座、状态、提示词版本筛选。个人正式生成仅按状态与版本汇总。 |
| POST | `/runs/inspect/{kind}/{trace}` | 超管或技术运维按对象和原因排错。寄语、抽牌与清理只返回允许的必要元数据，须先提交模块审计。 |
| GET | `/runs/audit` | 按实际处理日、动作、操作号及操作人筛选，结果限制在当前角色可见范围。 |

`GET /runs/summary` 可增传 `days=1/7/30`。后台默认近 7 个北京日，`day` 为选期最后一日。分步、回访和八类心愿的发生量按周期查看。十二星座前台可用内容、正式与备用生产、模型用量及费用按选定业务日，当前心愿存量按查询时点。省略 `days` 继续返回原单日结构。

显示已暂停、零分母、真实 0 或部分周期取决于实际门禁及来源覆盖。每个指标或同算法表头的「？」可触屏打开，说明当前口径并保留日期和周期。个人生成成功是生产任务成功，个人寄语展示依据正文在设备前台入屏。[星语数据口径](data.md#star-activity)

单次请求仅在实返模型、缓存命中和未命中输入、输出用量及当时价格均可核实时估算人民币金额，缺少的用量或费用留空。管理员、系统和本人操作写星语专属审计。原有全局操作日志的列表、详情和 Excel 导出沿用原数据和权限。[全局操作日志](../admin-security-accounts/api.md)
