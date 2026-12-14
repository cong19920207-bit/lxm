# Openapi Data

- 文档 ID：`contract-openapi-data`
- 权威状态：`canonical`
- 功能范围：`openapi`
- 必读依赖：`contract-shared-conventions`, `contract-chat-emotion-api`, `contract-agent-future-api`
- 相关技术债：`TD-030`, `TD-031`

### 表名：user_timeline_seq


| 字段名      | 类型            | 必填  | 默认值 | 说明   |
| -------- | ------------- | --- | --- | ---- |
| user_id  | Integer PK / FK(users.id, ON DELETE CASCADE) | 是   | -   | 复合主键之一 |
| next_seq | BigInteger    | 是   | 1   | 下一序号（ORM `default=1`） |

### 表名：user_api_keys

| 字段名 | 类型 | 说明 |
|--------|------|------|
| id | Integer PK | 自增 |
| user_id | Integer FK(users.id) UNIQUE | 每用户一行 |
| key_hash | String(64) | SHA-256(api_key + OPEN_API_PEPPER) |
| key_prefix | String(24) | 脱敏展示，Admin 原样输出 |
| created_at | DateTime | 首次签发时间（重新生成不刷新） |
| last_used_at | DateTime NULL | 鉴权成功且 ≥60s 节流更新 |
| created_by_admin_id | Integer NULL | 签发管理员 |

### 关系与通话的账号归属

现有有效 Key 可访问[关系](api.md#relationship-openapi)和[语音](api.md#voice-openapi)，沿用 [关系成长](../relationship/data.md)和[通话数据](../realtime-voice/data.md)的表、配额、租约及锁顺序。本次无需新增表、列或迁移。Key 轮换不改变账号、成长记录、剩余时长或幂等身份。

查询关系详情时，先结束 Key 鉴权遗留的读取事务，再按用户、关系的顺序加锁。取锁前已提交的通话成长应同时体现在亲密值、等级、升级历史和今日积分中。鉴权已提交的 `last_used_at` 更新保持有效。

同一账号的 H5 和 Open 共用 `voice_call_create_idempotency` 的拨号键，规范化请求相同则在重放期内返回同一 `call_id`。首连票据由原消费记录限制一次，重连票据由原进程在恢复窗口内核销。通话卡片沿用 `voice_call.sort_seq`，已占用的序号不重复分配。读取时按用户、终态、删除标志和清理标志过滤，并按保留期限制摘要和资源文案。外部接口不返回通话配置快照、内部记忆、完整转写或危机原文。

### 日记与朋友圈（2026-11-13）

原有 `user_api_keys` 即可读取该账号的日记及私有评论、进行朋友圈互动。轮换 Key 不改变账号、评论请求身份或已读状态。两端共用 `ai_diary`、`feed_post`、`feed_like`、`feed_comment`、`users.last_feed_entered_at`，空日记状态来自当前关系等级。

迁移 `v9z_feed_comment_idem_001` 为已有评论添加两个可空的 32 字节摘要及查询索引。旧评论和未提供请求键的评论保留 NULL。账号与键摘要的唯一索引使同一次有键操作只有一行；原始请求摘要包含帖子、原正文和回复标记，后续编辑评论不会重写该摘要。升级应先于新后端。回退数据库迁移会丢弃幂等身份，已发评论与回复仍保留。

H5 与 Open 的点赞、撤赞和发评论在 MySQL 使用请求级 READ COMMITTED 写事务，按账号和帖子加行锁。同一账号的并发请求可读取已提交的评论回执或频控记录，其他账号向不同帖子首次发评时可同时完成。此事务设置仅作用于这三种互动。

<a id="pet-request-key"></a>
### 养宠程序互动持久身份

复用[养宠数据](../pet-system/data.md)中的 `pet_profile`、`pet_state`、`pet_interaction`、事实、亲近度和活动记录，同一账号在 H5 与 Open 共用一只宠物。

- `pet_interaction.payload.completion_mode=programmatic` 标识 Open 发起的抚摸/陪玩；字段缺失视为原 H5 `gesture`，保持历史兼容。模式由服务端入口指定，调用方不可提交。
- 2026-12-12 增加 `v10x_pet_request_key_001`，前置版本 `v10w_feed_image_001`。先确认 MySQL 支持 `utf8mb4_0900_bin`（NO PAD），再执行迁移并升级后端。`pet_interaction.request_key` 保留 VARCHAR(96) 和原值，比较规则从 `utf8mb4_bin` 调整为 `utf8mb4_0900_bin`，尾随空格参与查找和去重。降级时若同一宠物存在按旧规则相等的键，迁移会拒绝回退，保留两条原始记录。
- 按请求键恢复、重放喂食或互动时，服务端先锁定账号和宠物，再用 `SELECT … FOR UPDATE` 读取互动并刷新会话中的已有对象，避免返回完成前的旧状态。
- `(pet_id,request_key)` 仍是共享唯一键，去重内容包含 kind 与完成模式；即时喂食沿原 actor=player 的身份，H5/Open 相同喂食请求可复用结果。
- `started_at`、`expires_at`、`config_id`、`pet_data_version`、payload 的 `minimum_seconds` 冻结该尝试的计时及依据；`ready_at/retry_after_ms` 由服务端派生，不新增列。
- Open 与 H5 finish 校验各自模式，最终共用 `complete_participation`；只把成功执行写为 `actual_execution`、`participants=[player]`。奖励、活跃、状态更新、表达沿原事务/事实键处理，重放不重复结算。
- MySQL REPEATABLE READ 下，认证可能先建立旧快照。互动回执及表达查询取得账号锁后，对事实、生成任务和宠物状态使用当前读并刷新 ORM 已加载对象，保证并发完成后返回原事件及最新表达状态，不因旧快照误报 `event_not_found`。
- 同一账号锁内，创建互动/喂食的占用检查、奖励历史、活动锚点和离开记录也使用当前读。不同请求键仍只能保留一个未过期占用；奖励计算包含等待锁期间新提交的奖励，已达每日上限或处于冷却时仍可完成但不追加亲近度；并发首次参与或回访不重复创建活动/离开记录。
- API Key 仍按用户归属，换 Key 不换宠物或请求身份。未领养请求可以更新 API Key 的 last_used_at，但不能建立养宠状态或互动事实。

### 每日星语与心愿簿

已签发且有效的账号 Key 可访问[每日星语对外接口](api.md#daily-star-openapi)。沿用[星语私有数据](../daily-star/data.md#star-private)的账号、清理代次、当日抽牌占用、心愿版本和请求回执。换 Key 不重置记录或额度。`v10x_pet_request_key_001` 之后执行 `v10y_star_wish_rate_001`，新增 `star_wish_rate_event`。两端在同一账号锁内核对幂等回执和滚动 60 秒内的成功新建次数。到期记录由星语定时任务清除。

批量清理和回执查询只接受原 H5 用户登录方式。清理成功后推进 `generation`，旧代次写入返回 10901。清理不重置当日抽牌占用和心愿限频。客户端重新读取账号状态后再接受新的用户操作，不自动把待发送内容改成新代次重放。
