# 代码面覆盖表

- 文档 ID：`contract-code-surface-coverage`
- 权威状态：`canonical`
- 功能范围：`routing`
- 来源：当前代码路由装饰器、ORM模型、管理/H5页面与scheduler注册；2026-09-29原覆盖；2026-10-13仅补齐M3–M8实际新增与受影响位置；2026-10-16补齐代理自动发现与连接诊断登记；2026-10-19补齐BGM STEP-002～007的12条管理路由（5读/7写）与1条匿名目录路由、5模型与1管理页；2026-11-07补齐养宠Open的10条路由。2026-12-02补齐朋友圈配图的5条管理路由、6张表、5个页面及恢复任务。2026-12-03 新增请求预览、独立调试、仅重试生图、重跑配图全流程四条路由及生图请求配置页。 2026-12-22 同步聊天语音消息、普通聊天模板及受影响的路由、模型和任务位置。
- 机器清单登记 HTTP 路由 497，模型 142，后台页面 56，H5 页面 10，调度 34。下表同一文件的多个位置可合列，逐项以 [manifest](../llm-manifest.json) 为准。
- WebSocket 单独登记，不计入 HTTP 路由。通话见[首连与重连](current/realtime-voice/api.md#websocket)和[连接诊断](current/realtime-voice/api.md#master-quota)。录音上传见[聊天语音草稿](current/chat-emotion/api.md#voice-drafts)，入口为 `backend/routers/chat_voice.py`。
- 本表只建立唯一归属，不表示所有全仓测试通过；未读取或重建迁移基线。

| 类型 | 代码位置 | 功能范围 | 契约文档 ID |
|---|---|---|---|
| 后台页面 | `admin/pages/accounts.html:1` | `admin-security-accounts` | `contract-admin-security-api` |
| 后台页面 | `admin/pages/agent-aware.html:1` | `agent-future` | `contract-agent-future-admin` |
| 后台页面 | `admin/pages/agent-rules.html:1` | `agent-future` | `contract-agent-future-admin` |
| 后台页面 | `admin/pages/chat-prompt-agent.html:1` | `agent-future` | `contract-agent-future-admin` |
| 后台页面 | `admin/pages/chat-prompt-step15.html:1` | `chat-emotion` | `contract-chat-emotion-api` |
| 后台页面 | `admin/pages/chat-prompt-step3.html:1` | `chat-emotion` | `contract-chat-emotion-api` |
| 后台页面 | `admin/pages/chat-prompt-step8.html:1` | `chat-emotion` | `contract-chat-emotion-api` |
| 后台页面 | `admin/pages/dashboard.html:1` | `observability-third-party` | `contract-observability-admin` |
| 后台页面 | `admin/pages/data-report.html:1` | `observability-third-party` | `contract-observability-admin` |
| 后台页面 | `admin/pages/diary-history.html:1` | `diary` | `contract-diary-admin` |
| 后台页面 | `admin/pages/diary-rules.html:1` | `diary` | `contract-diary-admin` |
| 后台页面 | `admin/pages/error.html:1` | `admin-security-accounts` | `contract-admin-security-api` |
| 后台页面 | `admin/pages/feed-comments.html:1` | `life-feed` | `contract-life-feed-admin` |
| 后台页面 | `admin/pages/feed-posts.html:1` | `life-feed` | `contract-life-feed-admin` |
| 后台页面 | `admin/pages/knowledge.html:1` | `memory-knowledge` | `contract-memory-knowledge-admin` |
| 后台页面 | `admin/pages/life-feed-global.html:1` | `life-feed` | `contract-life-feed-admin` |
| 后台页面 | `admin/pages/life-feed-prompts.html:1` | `life-feed` | `contract-life-feed-admin` |
| 后台页面 | `admin/pages/life-feed-system.html:1` | `life-feed` | `contract-life-feed-admin` |
| 后台页面 | `admin/pages/life-plan.html:1` | `life-feed` | `contract-life-feed-admin` |
| 后台页面 | `admin/pages/login.html:1` | `admin-security-accounts` | `contract-admin-security-api` |
| 后台页面 | `admin/pages/memory-rules.html:1` | `memory-knowledge` | `contract-memory-knowledge-admin` |
| 后台页面 | `admin/pages/operation-logs.html:1` | `admin-security-accounts` | `contract-admin-security-api` |
| 后台页面 | `admin/pages/persona.html:1` | `persona-prompt-world-state` | `contract-persona-admin` |
| 后台页面 | `admin/pages/prompt.html:1` | `persona-prompt-world-state` | `contract-persona-admin` |
| 后台页面 | `admin/pages/relationship-rules.html:1` | `relationship` | `contract-relationship-admin` |
| 后台页面 | `admin/pages/safety-rules.html:1` | `persona-prompt-world-state` | `contract-persona-admin` |
| 后台页面 | `admin/pages/step5-5-switch.html:1` | `persona-prompt-world-state` | `contract-persona-admin` |
| 后台页面 | `admin/pages/system-logs.html:1` | `observability-third-party` | `contract-observability-admin` |
| 后台页面 | `admin/pages/system-monitor.html:1` | `observability-third-party` | `contract-observability-admin` |
| 后台页面 | `admin/pages/test-tool.html:1` | `persona-prompt-world-state` | `contract-persona-admin` |
| 后台页面 | `admin/pages/third-party.html:1` | `observability-third-party` | `contract-observability-admin` |
| 后台页面 | `admin/pages/user-detail.html:1` | `admin-security-accounts` | `contract-admin-security-api` |
| 后台页面 | `admin/pages/users.html:1` | `admin-security-accounts` | `contract-admin-security-api` |
| 后台页面 | `admin/pages/vector-token-config.html:1` | `memory-knowledge` | `contract-memory-knowledge-admin` |
| 后台页面 | `admin/pages/voice-calls.html:1` | `realtime-voice` | `contract-realtime-voice-admin-ui` |
| 后台页面 | `admin/pages/voice-config.html:1` | `realtime-voice` | `contract-realtime-voice-admin-ui` |
| 后台页面 | `admin/pages/voice-crisis.html:1` | `realtime-voice` | `contract-realtime-voice-admin-ui` |
| 后台页面 | `admin/pages/voice-jobs.html:1` | `realtime-voice` | `contract-realtime-voice-admin-ui` |
| 后台页面 | `admin/pages/voice-master-switch.html:1` | `realtime-voice` | `contract-realtime-voice-admin-ui` |
| 后台页面 | `admin/pages/voice-metrics.html:1` | `realtime-voice` | `contract-realtime-voice-admin-ui` |
| 后台页面 | `admin/pages/voice-ops.html:1` | `realtime-voice` | `contract-realtime-voice-admin-ui` |
| 后台页面 | `admin/pages/voice-prompts.html:1` | `realtime-voice` | `contract-realtime-voice-admin-ui` |
| 后台页面 | `admin/pages/worldview.html:1` | `persona-prompt-world-state` | `contract-persona-admin` |
| H5页面 | `frontend/pages/chat.html:1` | `h5-app` | `contract-h5-app-chat` |
| H5页面 | `frontend/pages/diary.html:1` | `diary` | `contract-diary-api` |
| H5页面 | `frontend/pages/feed.html:1` | `life-feed` | `contract-life-feed-api` |
| H5页面 | `frontend/pages/index.html:1` | `h5-app` | `contract-h5-app-api` |
| H5页面 | `frontend/pages/login.html:1` | `core-user-auth` | `contract-core-user-auth-api` |
| H5页面 | `frontend/pages/memory.html:1` | `memory-knowledge` | `contract-memory-knowledge-api` |
| H5页面 | `frontend/pages/relationship.html:1` | `relationship` | `contract-relationship-api` |
| H5页面 | `frontend/pages/settings.html:1` | `core-user-auth` | `contract-core-user-auth-api` |
| 模型 | `backend/models/admin_config.py:12` | `admin-security-accounts` | `contract-admin-security-data` |
| 模型 | `backend/models/admin_operation_log.py:13` | `admin-security-accounts` | `contract-admin-security-data` |
| 模型 | `backend/models/admin_user.py:12` | `admin-security-accounts` | `contract-admin-security-data` |
| 模型 | `backend/models/agent_aware_queue.py:20` | `agent-future` | `contract-agent-future-data` |
| 模型 | `backend/models/agent_message.py:32` | `agent-future` | `contract-agent-future-data` |
| 模型 | `backend/models/ai_diary.py:12` | `diary` | `contract-diary-data` |
| 模型 | `backend/models/conversation_log.py:14` | `chat-emotion` | `contract-chat-emotion-data` |
| 模型 | `backend/models/emotion_log.py:12` | `chat-emotion` | `contract-chat-emotion-data` |
| 模型 | `backend/models/feed_comment.py:17` | `life-feed` | `contract-life-feed-data` |
| 模型 | `backend/models/feed_like.py:14` | `life-feed` | `contract-life-feed-data` |
| 模型 | `backend/models/feed_post.py:17` | `life-feed` | `contract-life-feed-data` |
| 模型 | `backend/models/life_plan.py:12` | `life-feed` | `contract-life-feed-data` |
| 模型 | `backend/models/life_plan_outline.py:15` | `life-feed` | `contract-life-feed-data` |
| 模型 | `backend/models/login_log.py:12` | `admin-security-accounts` | `contract-admin-security-data` |
| 模型 | `backend/models/memory.py:12` | `memory-knowledge` | `contract-memory-knowledge-data` |
| 模型 | `backend/models/realtime_voice.py:126` | `realtime-voice` | `contract-realtime-voice-data` |
| 模型 | `backend/models/realtime_voice.py:202` | `realtime-voice` | `contract-realtime-voice-data` |
| 模型 | `backend/models/realtime_voice.py:233` | `realtime-voice` | `contract-realtime-voice-data` |
| 模型 | `backend/models/realtime_voice.py:302` | `realtime-voice` | `contract-realtime-voice-data` |
| 模型 | `backend/models/realtime_voice.py:328` | `realtime-voice` | `contract-realtime-voice-data` |
| 模型 | `backend/models/realtime_voice.py:353` | `realtime-voice` | `contract-realtime-voice-data` |
| 模型 | `backend/models/realtime_voice.py:398` | `realtime-voice` | `contract-realtime-voice-data` |
| 模型 | `backend/models/realtime_voice.py:427` | `realtime-voice` | `contract-realtime-voice-data` |
| 模型 | `backend/models/realtime_voice.py:482` | `realtime-voice` | `contract-realtime-voice-data` |
| 模型 | `backend/models/realtime_voice.py:517` | `realtime-voice` | `contract-realtime-voice-data` |
| 模型 | `backend/models/realtime_voice.py:581` | `realtime-voice` | `contract-realtime-voice-data` |
| 模型 | `backend/models/realtime_voice.py:613` | `realtime-voice` | `contract-realtime-voice-data` |
| 模型 | `backend/models/relationship.py:14` | `relationship` | `contract-relationship-data` |
| 模型 | `backend/models/relationship_change_history.py:14` | `relationship` | `contract-relationship-data` |
| 模型 | `backend/models/relationship_growth_log.py:12` | `relationship` | `contract-relationship-data` |
| 模型 | `backend/models/relationship_level_history.py:12` | `relationship` | `contract-relationship-data` |
| 模型 | `backend/models/user.py:12` | `core-user-auth` | `contract-core-user-auth-data` |
| 模型 | `backend/models/user_api_key.py:12` | `openapi` | `contract-openapi-data` |
| 模型 | `backend/models/user_short_term_emotion.py:12` | `chat-emotion` | `contract-chat-emotion-data` |
| 模型 | `backend/models/user_timeline_seq.py:11` | `openapi` | `contract-openapi-data` |
| 模型 | `backend/models/world_state.py:12` | `persona-prompt-world-state` | `contract-persona-data` |
| 模型 | `backend/models/worldview_event.py:16` | `persona-prompt-world-state` | `contract-persona-data` |
| 模型 | `backend/models/worldview_snapshot.py:15` | `persona-prompt-world-state` | `contract-persona-data` |
| HTTP路由 | `backend/main.py:270` | `shared-conventions` | `contract-shared-conventions` |
| HTTP路由 | `backend/main.py:275` | `shared-conventions` | `contract-shared-conventions` |
| HTTP路由 | `backend/main.py:281` | `shared-conventions` | `contract-shared-conventions` |
| HTTP路由 | `backend/main.py:286` | `shared-conventions` | `contract-shared-conventions` |
| HTTP路由 | `backend/main.py:295` | `shared-conventions` | `contract-shared-conventions` |
| HTTP路由 | `backend/routers/admin/accounts.py:98` | `admin-security-accounts` | `contract-admin-security-api` |
| HTTP路由 | `backend/routers/admin/accounts.py:111` | `admin-security-accounts` | `contract-admin-security-api` |
| HTTP路由 | `backend/routers/admin/accounts.py:163` | `admin-security-accounts` | `contract-admin-security-api` |
| HTTP路由 | `backend/routers/admin/accounts.py:213` | `admin-security-accounts` | `contract-admin-security-api` |
| HTTP路由 | `backend/routers/admin/accounts.py:254` | `admin-security-accounts` | `contract-admin-security-api` |
| HTTP路由 | `backend/routers/admin/accounts.py:289` | `admin-security-accounts` | `contract-admin-security-api` |
| HTTP路由 | `backend/routers/admin/agent_aware_mgmt.py:67` | `agent-future` | `contract-agent-future-api` |
| HTTP路由 | `backend/routers/admin/agent_aware_mgmt.py:121` | `agent-future` | `contract-agent-future-api` |
| HTTP路由 | `backend/routers/admin/agent_aware_mgmt.py:142` | `agent-future` | `contract-agent-future-api` |
| HTTP路由 | `backend/routers/admin/agent_aware_mgmt.py:166` | `agent-future` | `contract-agent-future-api` |
| HTTP路由 | `backend/routers/admin/agent_aware_mgmt.py:188` | `agent-future` | `contract-agent-future-api` |
| HTTP路由 | `backend/routers/admin/agent_mgmt.py:57` | `agent-future` | `contract-agent-future-api` |
| HTTP路由 | `backend/routers/admin/agent_mgmt.py:69` | `agent-future` | `contract-agent-future-api` |
| HTTP路由 | `backend/routers/admin/agent_mgmt.py:140` | `agent-future` | `contract-agent-future-api` |
| HTTP路由 | `backend/routers/admin/agent_mgmt.py:152` | `agent-future` | `contract-agent-future-api` |
| HTTP路由 | `backend/routers/admin/agent_mgmt.py:200` | `agent-future` | `contract-agent-future-api` |
| HTTP路由 | `backend/routers/admin/agent_mgmt.py:222` | `agent-future` | `contract-agent-future-api` |
| HTTP路由 | `backend/routers/admin/agent_mgmt.py:259` | `agent-future` | `contract-agent-future-api` |
| HTTP路由 | `backend/routers/admin/auth.py:94` | `admin-security-accounts` | `contract-admin-security-api` |
| HTTP路由 | `backend/routers/admin/auth.py:173` | `admin-security-accounts` | `contract-admin-security-api` |
| HTTP路由 | `backend/routers/admin/auth.py:192` | `admin-security-accounts` | `contract-admin-security-api` |
| HTTP路由 | `backend/routers/admin/chat_prompt_view.py:22` | `chat-emotion` | `contract-chat-emotion-api` |
| HTTP路由 | `backend/routers/admin/chat_prompt_view.py:33` | `chat-emotion` | `contract-chat-emotion-api` |
| HTTP路由 | `backend/routers/admin/chat_prompt_view.py:44` | `chat-emotion` | `contract-chat-emotion-api` |
| HTTP路由 | `backend/routers/admin/chat_prompt_view.py:55` | `chat-emotion` | `contract-chat-emotion-api` |
| HTTP路由 | `backend/routers/admin/emotion_config.py:37` | `chat-emotion` | `contract-chat-emotion-api` |
| HTTP路由 | `backend/routers/admin/emotion_config.py:49` | `chat-emotion` | `contract-chat-emotion-api` |
| HTTP路由 | `backend/routers/admin/feed_comment_mgmt.py:59` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/feed_comment_mgmt.py:104` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/feed_comment_mgmt.py:125` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/feed_comment_mgmt.py:152` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/feed_comment_mgmt.py:171` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/feed_mgmt.py:125` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/feed_mgmt.py:314` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/feed_mgmt.py:351` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/feed_mgmt.py:394` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/feed_mgmt.py:419` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/feed_mgmt.py:515` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/feed_mgmt.py:590` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/feed_mgmt.py:604` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/knowledge_mgmt.py:44` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/admin/knowledge_mgmt.py:67` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/admin/knowledge_mgmt.py:99` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/admin/knowledge_mgmt.py:132` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/admin/life_config_mgmt.py:76` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/life_config_mgmt.py:108` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/life_config_mgmt.py:130` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/life_config_mgmt.py:153` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/life_plan_mgmt.py:105` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/life_plan_mgmt.py:134` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/life_plan_mgmt.py:167` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/life_plan_mgmt.py:197` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/life_plan_mgmt.py:219` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/life_plan_mgmt.py:262` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/life_plan_mgmt.py:280` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/life_plan_mgmt.py:346` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/life_plan_mgmt.py:378` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/life_plan_mgmt.py:408` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/life_plan_mgmt.py:457` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/life_plan_mgmt.py:505` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/memory_mgmt.py:118` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/admin/memory_mgmt.py:132` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/admin/memory_mgmt.py:161` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/admin/memory_mgmt.py:180` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/admin/memory_mgmt.py:207` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/admin/memory_mgmt.py:252` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/admin/memory_mgmt.py:321` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/admin/operation_logs.py:44` | `admin-security-accounts` | `contract-admin-security-api` |
| HTTP路由 | `backend/routers/admin/operation_logs.py:123` | `admin-security-accounts` | `contract-admin-security-api` |
| HTTP路由 | `backend/routers/admin/operation_logs.py:155` | `admin-security-accounts` | `contract-admin-security-api` |
| HTTP路由 | `backend/routers/admin/persona.py:93` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/persona.py:118` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/persona.py:130` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/persona.py:154` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/persona.py:169` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/persona.py:192` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/persona.py:239` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/persona.py:256` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/persona.py:293` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/prompt_mgmt.py:171`、`backend/routers/admin/prompt_mgmt.py:179`、`backend/routers/admin/prompt_mgmt.py:184`、`backend/routers/admin/prompt_mgmt.py:211`、`backend/routers/admin/prompt_mgmt.py:216` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/prompt_mgmt.py:246`、`backend/routers/admin/prompt_mgmt.py:263`、`backend/routers/admin/prompt_mgmt.py:288`、`backend/routers/admin/prompt_mgmt.py:314`、`backend/routers/admin/prompt_mgmt.py:332` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/prompt_mgmt.py:341`、`backend/routers/admin/prompt_mgmt.py:353`、`backend/routers/admin/prompt_mgmt.py:370`、`backend/routers/admin/prompt_mgmt.py:375`、`backend/routers/admin/prompt_mgmt.py:393` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/prompt_mgmt.py:404`、`backend/routers/admin/prompt_mgmt.py:432`、`backend/routers/admin/prompt_mgmt.py:448`、`backend/routers/admin/prompt_mgmt.py:471`、`backend/routers/admin/prompt_mgmt.py:476` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/prompt_mgmt.py:489`、`backend/routers/admin/prompt_mgmt.py:500`、`backend/routers/admin/prompt_mgmt.py:543`、`backend/routers/admin/prompt_mgmt.py:554`、`backend/routers/admin/prompt_mgmt.py:579` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/relationship_mgmt.py:57` | `relationship` | `contract-relationship-api` |
| HTTP路由 | `backend/routers/admin/relationship_mgmt.py:69` | `relationship` | `contract-relationship-api` |
| HTTP路由 | `backend/routers/admin/relationship_mgmt.py:198` | `relationship` | `contract-relationship-api` |
| HTTP路由 | `backend/routers/admin/relationship_mgmt.py:210` | `relationship` | `contract-relationship-api` |
| HTTP路由 | `backend/routers/admin/relationship_mgmt.py:281` | `relationship` | `contract-relationship-api` |
| HTTP路由 | `backend/routers/admin/safety_rules.py:95` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/safety_rules.py:119` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/safety_rules.py:151` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/safety_rules.py:167` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/safety_rules.py:218` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/safety_rules.py:233` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/safety_rules.py:248` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/safety_rules.py:263` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/stats.py:77` | `observability-third-party` | `contract-observability-api` |
| HTTP路由 | `backend/routers/admin/stats.py:87` | `observability-third-party` | `contract-observability-api` |
| HTTP路由 | `backend/routers/admin/stats.py:112` | `observability-third-party` | `contract-observability-api` |
| HTTP路由 | `backend/routers/admin/stats.py:154` | `observability-third-party` | `contract-observability-api` |
| HTTP路由 | `backend/routers/admin/stats.py:240` | `observability-third-party` | `contract-observability-api` |
| HTTP路由 | `backend/routers/admin/system_monitor.py:95` | `observability-third-party` | `contract-observability-api` |
| HTTP路由 | `backend/routers/admin/system_monitor.py:183` | `observability-third-party` | `contract-observability-api` |
| HTTP路由 | `backend/routers/admin/system_monitor.py:403` | `observability-third-party` | `contract-observability-api` |
| HTTP路由 | `backend/routers/admin/system_monitor.py:510` | `observability-third-party` | `contract-observability-api` |
| HTTP路由 | `backend/routers/admin/system_monitor.py:716` | `observability-third-party` | `contract-observability-api` |
| HTTP路由 | `backend/routers/admin/system_monitor.py:787` | `observability-third-party` | `contract-observability-api` |
| HTTP路由 | `backend/routers/admin/test_cases.py:46` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/test_cases.py:73` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/test_cases.py:133` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/users.py:57`、`backend/routers/admin/users.py:164`、`backend/routers/admin/users.py:261`、`backend/routers/admin/users.py:425`、`backend/routers/admin/users.py:674` | `admin-security-accounts` | `contract-admin-security-api` |
| HTTP路由 | `backend/routers/admin/users.py:691`、`backend/routers/admin/users.py:708`、`backend/routers/admin/users.py:726`、`backend/routers/admin/users.py:744`、`backend/routers/admin/users.py:761` | `admin-security-accounts` | `contract-admin-security-api` |
| HTTP路由 | `backend/routers/admin/users.py:778`、`backend/routers/admin/users.py:796`、`backend/routers/admin/users.py:816`、`backend/routers/admin/users.py:850`、`backend/routers/admin/users.py:870` | `admin-security-accounts` | `contract-admin-security-api` |
| HTTP路由 | `backend/routers/admin/users.py:929`、`backend/routers/admin/users.py:1008` | `admin-security-accounts` | `contract-admin-security-api` |
| HTTP路由 | `backend/routers/admin/vector_config.py:98` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/admin/vector_config.py:103` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/admin/vector_config.py:110` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/admin/vector_config.py:115` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/admin/voice_config.py:276` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_config.py:299` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_config.py:325` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_config.py:351` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_config.py:364` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_config.py:391` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_config.py:412` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_config.py:433` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_config.py:452` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_config.py:471` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_config.py:488` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_config.py:505` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_config.py:524` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_config.py:543` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_config.py:562` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_config.py:581` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_config.py:605` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_config.py:628` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_config.py:647` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_crisis.py:50` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_crisis.py:61` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_master_switch.py:34` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_master_switch.py:43` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_metrics.py:19` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_metrics.py:24` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_metrics.py:48` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_metrics.py:55` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_metrics.py:68` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_ops.py:19` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_ops.py:50` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_ops.py:55` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_ops.py:63` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_ops.py:75` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_playback.py:43` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_playback.py:119` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_playback.py:140` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_prompt_view.py:11` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_prompt_view.py:17` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_quota.py:54` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_quota.py:72` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_records.py:24` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_records.py:47` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_records.py:99` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_records.py:136` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_records.py:151` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_records.py:163` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_records.py:191` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_records.py:216` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_records.py:228` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_records.py:250` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_records.py:267` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/world_state_mgmt.py:35` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/world_state_mgmt.py:47` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/world_state_mgmt.py:82` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/worldview_mgmt.py:100` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/worldview_mgmt.py:163` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/worldview_mgmt.py:177` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/worldview_mgmt.py:204` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/worldview_mgmt.py:244` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/worldview_mgmt.py:268` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/worldview_mgmt.py:291` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/worldview_mgmt.py:325` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/agent.py:21` | `agent-future` | `contract-agent-future-api` |
| HTTP路由 | `backend/routers/agent.py:57` | `agent-future` | `contract-agent-future-api` |
| HTTP路由 | `backend/routers/agent.py:88` | `agent-future` | `contract-agent-future-api` |
| HTTP路由 | `backend/routers/app.py:27` | `h5-app` | `contract-h5-app-api` |
| HTTP路由 | `backend/routers/auth.py:104` | `core-user-auth` | `contract-core-user-auth-api` |
| HTTP路由 | `backend/routers/auth.py:151` | `core-user-auth` | `contract-core-user-auth-api` |
| HTTP路由 | `backend/routers/auth.py:222` | `core-user-auth` | `contract-core-user-auth-api` |
| HTTP路由 | `backend/routers/auth.py:249` | `core-user-auth` | `contract-core-user-auth-api` |
| HTTP路由 | `backend/routers/chat.py:664`、`backend/routers/chat.py:670`、`backend/routers/chat.py:676`、`backend/routers/chat.py:689`、`backend/routers/chat.py:690` | `chat-emotion` | `contract-chat-emotion-api` |
| HTTP路由 | `backend/routers/chat.py:714`、`backend/routers/chat.py:745`、`backend/routers/chat.py:772`、`backend/routers/chat.py:820`、`backend/routers/chat.py:849` | `chat-emotion` | `contract-chat-emotion-api` |
| HTTP路由 | `backend/routers/diary.py:16` | `diary` | `contract-diary-api` |
| HTTP路由 | `backend/routers/diary.py:28` | `diary` | `contract-diary-api` |
| HTTP路由 | `backend/routers/feed.py:47` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/feed.py:59` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/feed.py:69` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/feed.py:80` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/feed.py:90` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/feed.py:104` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/feed.py:119` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/feed.py:138` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/feed.py:182` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/feed.py:196` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/memory.py:19` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/open/agent.py:19` | `openapi` | `contract-openapi-api` |
| HTTP路由 | `backend/routers/open/agent.py:28` | `openapi` | `contract-openapi-api` |
| HTTP路由 | `backend/routers/open/agent.py:37` | `openapi` | `contract-openapi-api` |
| HTTP路由 | `backend/routers/open/chat.py:25`、`backend/routers/open/chat.py:35`、`backend/routers/open/chat.py:44`、`backend/routers/open/chat.py:57` | `openapi` | `contract-openapi-api` |
| HTTP路由 | `backend/routers/realtime_voice.py:58` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/realtime_voice.py:67` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/realtime_voice.py:77` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/realtime_voice.py:89` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/realtime_voice.py:121` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/relationship.py:15` | `relationship` | `contract-relationship-api` |
| HTTP路由 | `backend/routers/relationship.py:26` | `relationship` | `contract-relationship-api` |
| HTTP路由 | `backend/routers/relationship.py:37` | `relationship` | `contract-relationship-api` |
| HTTP路由 | `backend/routers/relationship.py:48` | `relationship` | `contract-relationship-api` |
| 调度任务 | `backend/tasks/scheduler.py:209` | `diary` | `contract-diary-api` |
| 调度任务 | `backend/tasks/scheduler.py:222`、`backend/tasks/scheduler.py:231`、`backend/tasks/scheduler.py:240` | `agent-future` | `contract-agent-future-api` |
| 调度任务 | `backend/tasks/scheduler.py:249`、`backend/tasks/scheduler.py:258`、`backend/tasks/scheduler.py:269`、`backend/tasks/scheduler.py:276`、`backend/tasks/scheduler.py:285` | `life-feed` | `contract-life-feed-api` |
| 调度任务 | `backend/tasks/scheduler.py:294`、`backend/tasks/scheduler.py:303` | `life-feed` | `contract-life-feed-api` |
| 调度任务 | `backend/tasks/scheduler.py:312` | `agent-future` | `contract-agent-future-api` |
| 调度任务 | `backend/tasks/scheduler.py:321`、`backend/tasks/scheduler.py:326` | `life-feed` | `contract-life-feed-api` |
| 调度任务 | `backend/tasks/scheduler.py:334`、`backend/tasks/scheduler.py:339`、`backend/tasks/scheduler.py:344`、`backend/tasks/scheduler.py:349`、`backend/tasks/scheduler.py:354` | `realtime-voice` | `contract-realtime-voice-data` |
| 调度任务 | `backend/tasks/scheduler.py:359`、`backend/tasks/scheduler.py:364` | `realtime-voice` | `contract-realtime-voice-data` |
| 调度任务 | `backend/tasks/scheduler.py:370`、`backend/tasks/scheduler.py:372` | `chat-emotion` | `contract-chat-emotion-admin` |
| 调度任务 | `backend/tasks/scheduler.py:375`、`backend/tasks/scheduler.py:380`、`backend/tasks/scheduler.py:385`、`backend/tasks/scheduler.py:390`、`backend/tasks/scheduler.py:395` | `pet-system` | `contract-pet-system-data` |
| 调度任务 | `backend/tasks/scheduler.py:400`、`backend/tasks/scheduler.py:405` | `pet-system` | `contract-pet-system-data` |
| 调度任务 | `backend/tasks/scheduler.py:410`、`backend/tasks/scheduler.py:412` | `observability-third-party` | `contract-observability-api` |
| 调度任务 | `backend/tasks/scheduler.py:415`、`backend/tasks/scheduler.py:418` | `daily-star` | `contract-daily-star-data` |
| 模型 | `backend/models/memory_config.py:16` | `memory-knowledge` | `contract-memory-knowledge-data` |
| 模型 | `backend/models/memory_config.py:29` | `memory-knowledge` | `contract-memory-knowledge-data` |
| 模型 | `backend/models/memory_control.py:34` | `memory-knowledge` | `contract-memory-knowledge-data` |
| 模型 | `backend/models/memory_control.py:45` | `memory-knowledge` | `contract-memory-knowledge-data` |
| 模型 | `backend/models/memory_control.py:73` | `memory-knowledge` | `contract-memory-knowledge-data` |
| 模型 | `backend/models/memory_control.py:123` | `memory-knowledge` | `contract-memory-knowledge-data` |
| 模型 | `backend/models/memory_control.py:148` | `memory-knowledge` | `contract-memory-knowledge-data` |
| 模型 | `backend/models/memory_control.py:167` | `memory-knowledge` | `contract-memory-knowledge-data` |
| 模型 | `backend/models/memory_maintenance.py:11` | `memory-knowledge` | `contract-memory-knowledge-data` |
| 模型 | `backend/models/memory_backfill.py:11` | `memory-knowledge` | `contract-memory-knowledge-data` |
| 模型 | `backend/models/memory_backfill.py:33` | `memory-knowledge` | `contract-memory-knowledge-data` |
| 模型 | `backend/models/memory_backfill.py:50` | `memory-knowledge` | `contract-memory-knowledge-data` |
| 模型 | `backend/models/memory_backfill.py:83` | `memory-knowledge` | `contract-memory-knowledge-data` |
| 模型 | `backend/models/memory_diagnostic.py:8` | `memory-knowledge` | `contract-memory-knowledge-data` |
| 模型 | `backend/models/chat_lifecycle.py:16`、`backend/models/chat_lifecycle.py:23`、`backend/models/chat_lifecycle.py:59`、`backend/models/chat_lifecycle.py:82`、`backend/models/chat_lifecycle.py:92` | `chat-emotion` | `contract-chat-emotion-data` |
| 模型 | `backend/models/chat_lifecycle.py:105`、`backend/models/chat_lifecycle.py:116`、`backend/models/chat_lifecycle.py:125` | `chat-emotion` | `contract-chat-emotion-data` |
| 模型 | `backend/models/future_consumption.py:9` | `agent-future` | `contract-agent-future-data` |
| HTTP路由 | `backend/routers/admin/memory_diagnostics.py:55` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/admin/memory_diagnostics.py:65` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/admin/memory_diagnostics.py:91` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/admin/memory_diagnostics.py:99` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/admin/memory_index_maintenance.py:28` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/admin/memory_index_maintenance.py:38` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/admin/memory_index_maintenance.py:44` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/admin/memory_index_maintenance.py:53` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/admin/memory_index_maintenance.py:62` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/admin/memory_index_maintenance.py:69` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/admin/memory_index_maintenance.py:74` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/admin/memory_write_operations.py:13` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/admin/vector_config.py:122` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/chat_unread.py:21`、`backend/routers/chat_unread.py:27`、`backend/routers/chat_unread.py:40` | `chat-emotion` | `contract-chat-emotion-api` |
| 后台页面 | `admin/pages/memory-diagnostics.html:1` | `memory-knowledge` | `contract-memory-knowledge-admin` |
| 后台页面 | `admin/pages/memory-index-maintenance.html:1` | `memory-knowledge` | `contract-memory-knowledge-admin` |
| HTTP路由 | `backend/routers/admin/voice_transport.py:55` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_transport.py:72` | `realtime-voice` | `contract-realtime-voice-api` |
| HTTP路由 | `backend/routers/admin/voice_transport.py:97` | `realtime-voice` | `contract-realtime-voice-api` |
| 模型 | `backend/models/bgm.py:24` | `bgm` | `contract-bgm-data` |
| 模型 | `backend/models/bgm.py:53` | `bgm` | `contract-bgm-data` |
| 模型 | `backend/models/bgm.py:62` | `bgm` | `contract-bgm-data` |
| 模型 | `backend/models/bgm.py:84` | `bgm` | `contract-bgm-data` |
| 模型 | `backend/models/bgm.py:110` | `bgm` | `contract-bgm-data` |
| 后台页面 | `admin/pages/bgm.html:1` | `bgm` | `contract-bgm-admin-ui` |
| HTTP路由 | `backend/routers/admin/bgm.py:21` | `bgm` | `contract-bgm-api` |
| HTTP路由 | `backend/routers/admin/bgm.py:32` | `bgm` | `contract-bgm-api` |
| HTTP路由 | `backend/routers/admin/bgm.py:38` | `bgm` | `contract-bgm-api` |
| HTTP路由 | `backend/routers/admin/bgm.py:51` | `bgm` | `contract-bgm-api` |
| HTTP路由 | `backend/routers/admin/bgm.py:58` | `bgm` | `contract-bgm-api` |
| HTTP路由 | `backend/routers/admin/bgm.py:69` | `bgm` | `contract-bgm-api` |
| HTTP路由 | `backend/routers/admin/bgm.py:74` | `bgm` | `contract-bgm-api` |
| HTTP路由 | `backend/routers/admin/bgm.py:80` | `bgm` | `contract-bgm-api` |
| HTTP路由 | `backend/routers/admin/bgm.py:86` | `bgm` | `contract-bgm-api` |
| HTTP路由 | `backend/routers/admin/bgm.py:92` | `bgm` | `contract-bgm-api` |
| HTTP路由 | `backend/routers/admin/bgm.py:99` | `bgm` | `contract-bgm-api` |
| HTTP路由 | `backend/routers/admin/bgm.py:105` | `bgm` | `contract-bgm-api` |
| 路由 | `backend/routers/bgm.py:13` | `bgm` | `contract-bgm-api` |

## AppShell 实现代码面（2026-10-23）

新增代码族仍服务原八个H5地址，不新增业务HTTP端点、数据模型或调度任务；上表既有计数不因客户端模块数量增加。原独立HTML保留作未激活与回退入口。当前候选及未验项以[唯一进度](../design/h5-appshell/steps-verified.md#8-h5-appshell-step进度)为准。

| 类型 | 代码位置 | 功能范围 | 契约文档 ID |
|---|---|---|---|
| 壳入口/资源 | `frontend/app.html`、`frontend/static/js/app/{entry,bootstrap,resources,shared-resources}.js` | h5-app | contract-h5-app-api |
| 导航/作用域/状态 | `frontend/static/js/app/{router,page-context,page-timers,page-state,history,document-state,overlay-manager}.js` | h5-app | contract-h5-app-api |
| 身份/表单/文档恢复 | `frontend/static/js/app/{auth-service,auth-interactions,lifecycle,recovery}.js` | h5-app | contract-h5-app-api |
| 八页装配/模板/样式 | `frontend/static/js/pages/`、`frontend/templates/`、`frontend/static/css/pages/` | h5-app | contract-h5-app-api |
| 共享音乐/活动归属 | `frontend/static/js/app/{audio-service,activity-leases}.js` | bgm | contract-bgm-api |
| 通话清理归属 | `frontend/static/js/app/{call-owners,call-owner-protocol,call-verification}.js`、`frontend/static/js/voice-entry.js`、`frontend/static/js/voice-audio-transport.js` | realtime-voice | contract-realtime-voice-api |
| 文字原提交恢复 | `frontend/static/js/pages/chat.js`、`frontend/static/js/chat-submissions.js` | chat-emotion | contract-chat-emotion-api |
| H5入口选择/资源响应 | `backend/appshell.py`、`backend/main.py`、`nginx/nginx.conf` | h5-app | contract-h5-app-api |
| 完整构建/激活回退 | `scripts/build_appshell.py`、`scripts/release_appshell.py` | h5-app | contract-h5-app-api |

`scripts/appshell_device_preview.cjs`仅为本任务局域网验收辅助，不是新增生产网关；媒体/Origin适配的限制见STEP-026操作单。`frontend/app-entry.html`为显式激活产物，缺省继续旧页；构建目录不可变且不提前清理。

## 养宠代码面（2026-11-04）

新增登记 74 条 HTTP 路由、32 个模型、7 个调度任务、1 个 H5 页面与 1 个后台页面。逐条装饰器和模型位置见 [manifest](../llm-manifest.json) 的 `code_surface_coverage`，范围为 `pet-system`。

| 类型 | 代码入口 | 归属 |
|---|---|---|
| 用户 API 与客户端 | `backend/routers/pet.py`、`frontend/pages/pet.html`、`frontend/static/js/pet/` | [养宠接口与客户端](current/pet-system/api.md) |
| 管理 API 与页面 | `backend/routers/admin/pet*.py`、`admin/pages/pet.html` | [养宠管理后台](current/pet-system/admin-ui.md) |
| 数据、迁移和调度 | `backend/models/pet*.py`、`alembic/versions/v9i_pet_foundation.py` 至 `v9x_pet_config_drafts.py`、`backend/tasks/scheduler.py` 的养宠任务 | [养宠数据与迁移](current/pet-system/data.md) |

## 养宠 Open API（2026-11-07）

| 类型 | 代码位置 | 功能范围 | 契约文档 ID |
|---|---|---|---|
| HTTP路由 | `backend/routers/open/pet.py:62` | `openapi` | `contract-openapi-api` |
| HTTP路由 | `backend/routers/open/pet.py:73` | `openapi` | `contract-openapi-api` |
| HTTP路由 | `backend/routers/open/pet.py:78` | `openapi` | `contract-openapi-api` |
| HTTP路由 | `backend/routers/open/pet.py:83` | `openapi` | `contract-openapi-api` |
| HTTP路由 | `backend/routers/open/pet.py:89` | `openapi` | `contract-openapi-api` |
| HTTP路由 | `backend/routers/open/pet.py:95` | `openapi` | `contract-openapi-api` |
| HTTP路由 | `backend/routers/open/pet.py:101` | `openapi` | `contract-openapi-api` |
| HTTP路由 | `backend/routers/open/pet.py:107` | `openapi` | `contract-openapi-api` |
| HTTP路由 | `backend/routers/open/pet.py:112` | `openapi` | `contract-openapi-api` |
| HTTP路由 | `backend/routers/open/pet.py:120` | `openapi` | `contract-openapi-api` |
| HTTP路由 | `backend/routers/admin/memory_diagnostics.py:74` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/admin/memory_diagnostics.py:85` | `memory-knowledge` | `contract-memory-knowledge-api` |
| HTTP路由 | `backend/routers/admin/memory_router_config.py:61` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/memory_router_config.py:73` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/memory_router_config.py:81` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/memory_router_config.py:86` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/memory_router_config.py:91` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/memory_router_config.py:102` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/memory_router_config.py:130` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/memory_router_config.py:135` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/memory_router_config.py:140` | `persona-prompt-world-state` | `contract-persona-api` |

## 日记与朋友圈 Open API（2026-11-13）

朋友圈 11 项与日记 2 项路由见[集成契约](current/openapi/api.md#feed-diary-openapi)。逐路由源码位置及归属登记于 [manifest](../llm-manifest.json) 的 `code_surface_coverage.entries`。

## BGM Open API（2026-11-14）

`backend/routers/open/bgm.py:18` 对应 [BGM 外部曲库](current/openapi/api.md#bgm-openapi)。

## 记忆星云 Open API（2026-11-14）

`backend/routers/open/memory.py:40` 对应[账号记忆星云列表](current/openapi/api.md#memory-nebula-openapi)。

### H5 访客统计与设备信息

| 类型 | 代码位置 | 功能范围 | 契约文档 ID |
|---|---|---|---|
| HTTP 路由 | `backend/routers/admin/stats.py:37` | `observability-third-party` | `contract-observability-api` |
| HTTP 路由 | `backend/routers/admin/stats.py:44` | `observability-third-party` | `contract-observability-api` |
| HTTP 路由 | `backend/routers/admin/stats.py:49` | `observability-third-party` | `contract-observability-api` |
| HTTP 路由 | `backend/routers/admin/stats.py:55` | `observability-third-party` | `contract-observability-api` |
| HTTP 路由 | `backend/routers/visitors.py:24` | `h5-app` | `contract-h5-app-api` |
| HTTP 路由 | `backend/routers/visitors.py:33` | `h5-app` | `contract-h5-app-api` |
| 模型 | `backend/models/visitor.py:15` | `observability-third-party` | `contract-observability-api` |
| 模型 | `backend/models/visitor.py:22` | `observability-third-party` | `contract-observability-api` |
| 模型 | `backend/models/visitor.py:31` | `observability-third-party` | `contract-observability-api` |
| 模型 | `backend/models/visitor.py:46` | `observability-third-party` | `contract-observability-api` |
| 模型 | `backend/models/visitor.py:59` | `observability-third-party` | `contract-observability-api` |
| 后台页面 | `admin/pages/visitor-devices.html:1` | `observability-third-party` | `contract-observability-admin` |

## 每日星语

| 类型 | 代码位置 | 功能范围 | 契约文档 ID |
|---|---|---|---|
| HTTP路由 | `backend/routers/daily_star.py:58` | `daily-star` | `contract-daily-star-api` |
| HTTP路由 | `backend/routers/daily_star.py:70` | `daily-star` | `contract-daily-star-api` |
| HTTP路由 | `backend/routers/daily_star.py:88` | `daily-star` | `contract-daily-star-api` |
| HTTP路由 | `backend/routers/daily_star.py:134` | `daily-star` | `contract-daily-star-api` |
| HTTP路由 | `backend/routers/daily_star.py:152` | `daily-star` | `contract-daily-star-api` |
| HTTP路由 | `backend/routers/daily_star.py:160` | `daily-star` | `contract-daily-star-api` |
| HTTP路由 | `backend/routers/daily_star.py:170` | `daily-star` | `contract-daily-star-api` |
| HTTP路由 | `backend/routers/daily_star.py:175` | `daily-star` | `contract-daily-star-api` |
| HTTP路由 | `backend/routers/daily_star.py:182` | `daily-star` | `contract-daily-star-api` |
| HTTP路由 | `backend/routers/daily_star.py:192` | `daily-star` | `contract-daily-star-api` |
| HTTP路由 | `backend/routers/daily_star.py:197` | `daily-star` | `contract-daily-star-api` |
| HTTP路由 | `backend/routers/daily_star.py:208` | `daily-star` | `contract-daily-star-api` |
| HTTP路由 | `backend/routers/daily_star.py:214` | `daily-star` | `contract-daily-star-api` |
| HTTP路由 | `backend/routers/daily_star.py:221` | `daily-star` | `contract-daily-star-api` |
| HTTP路由 | `backend/routers/daily_star.py:236` | `daily-star` | `contract-daily-star-api` |
| HTTP路由 | `backend/routers/daily_star.py:241` | `daily-star` | `contract-daily-star-api` |
| HTTP路由 | `backend/routers/daily_star.py:255` | `daily-star` | `contract-daily-star-api` |
| HTTP路由 | `backend/routers/daily_star.py:261` | `daily-star` | `contract-daily-star-api` |
| HTTP路由 | `backend/routers/daily_star.py:269` | `daily-star` | `contract-daily-star-api` |
| HTTP路由 | `backend/routers/daily_star.py:282` | `daily-star` | `contract-daily-star-api` |
| HTTP路由 | `backend/routers/admin/daily_star.py:76` | `daily-star` | `contract-daily-star-admin` |
| HTTP路由 | `backend/routers/admin/daily_star.py:87` | `daily-star` | `contract-daily-star-admin` |
| HTTP路由 | `backend/routers/admin/daily_star.py:92` | `daily-star` | `contract-daily-star-admin` |
| HTTP路由 | `backend/routers/admin/daily_star.py:119` | `daily-star` | `contract-daily-star-admin` |
| HTTP路由 | `backend/routers/admin/daily_star.py:131` | `daily-star` | `contract-daily-star-admin` |
| HTTP路由 | `backend/routers/admin/daily_star.py:154` | `daily-star` | `contract-daily-star-admin` |
| HTTP路由 | `backend/routers/admin/daily_star.py:165` | `daily-star` | `contract-daily-star-admin` |
| HTTP路由 | `backend/routers/admin/daily_star.py:179` | `daily-star` | `contract-daily-star-admin` |
| HTTP路由 | `backend/routers/admin/daily_star.py:189` | `daily-star` | `contract-daily-star-admin` |
| HTTP路由 | `backend/routers/admin/daily_star.py:196` | `daily-star` | `contract-daily-star-admin` |
| HTTP路由 | `backend/routers/admin/daily_star.py:203` | `daily-star` | `contract-daily-star-admin` |
| HTTP路由 | `backend/routers/admin/daily_star.py:210` | `daily-star` | `contract-daily-star-admin` |
| HTTP路由 | `backend/routers/admin/daily_star.py:222` | `daily-star` | `contract-daily-star-admin` |
| HTTP路由 | `backend/routers/admin/daily_star.py:242` | `daily-star` | `contract-daily-star-admin` |
| HTTP路由 | `backend/routers/admin/daily_star.py:254` | `daily-star` | `contract-daily-star-admin` |
| HTTP路由 | `backend/routers/admin/daily_star.py:278` | `daily-star` | `contract-daily-star-admin` |
| HTTP路由 | `backend/routers/admin/daily_star.py:307` | `daily-star` | `contract-daily-star-admin` |
| HTTP路由 | `backend/routers/admin/daily_star.py:314` | `daily-star` | `contract-daily-star-admin` |
| HTTP路由 | `backend/routers/admin/daily_star.py:330` | `daily-star` | `contract-daily-star-admin` |
| HTTP路由 | `backend/routers/admin/daily_star.py:343` | `daily-star` | `contract-daily-star-admin` |
| 模型 | `backend/models/daily_star.py:19` | `daily-star` | `contract-daily-star-data` |
| 模型 | `backend/models/daily_star.py:36` | `daily-star` | `contract-daily-star-data` |
| 模型 | `backend/models/daily_star.py:46` | `daily-star` | `contract-daily-star-data` |
| 模型 | `backend/models/daily_star.py:55` | `daily-star` | `contract-daily-star-data` |
| 模型 | `backend/models/daily_star.py:72` | `daily-star` | `contract-daily-star-data` |
| 模型 | `backend/models/daily_star.py:90` | `daily-star` | `contract-daily-star-data` |
| 模型 | `backend/models/daily_star.py:110` | `daily-star` | `contract-daily-star-data` |
| 模型 | `backend/models/daily_star.py:121` | `daily-star` | `contract-daily-star-data` |
| 模型 | `backend/models/daily_star.py:135` | `daily-star` | `contract-daily-star-data` |
| 模型 | `backend/models/daily_star.py:148` | `daily-star` | `contract-daily-star-data` |
| 模型 | `backend/models/daily_star.py:167` | `daily-star` | `contract-daily-star-data` |
| 模型 | `backend/models/daily_star.py:185` | `daily-star` | `contract-daily-star-data` |
| 模型 | `backend/models/daily_star_private.py:17` | `daily-star` | `contract-daily-star-data` |
| 模型 | `backend/models/daily_star_private.py:25` | `daily-star` | `contract-daily-star-data` |
| 模型 | `backend/models/daily_star_private.py:34` | `daily-star` | `contract-daily-star-data` |
| 模型 | `backend/models/daily_star_private.py:50` | `daily-star` | `contract-daily-star-data` |
| 模型 | `backend/models/daily_star_private.py:69` | `daily-star` | `contract-daily-star-data` |
| 模型 | `backend/models/daily_star_private.py:79` | `daily-star` | `contract-daily-star-data` |
| 模型 | `backend/models/daily_star_private.py:102` | `daily-star` | `contract-daily-star-data` |
| 模型 | `backend/models/daily_star_private.py:117` | `daily-star` | `contract-daily-star-data` |
| 模型 | `backend/models/daily_star_private.py:128` | `daily-star` | `contract-daily-star-data` |
| 模型 | `backend/models/daily_star_private.py:138` | `daily-star` | `contract-daily-star-data` |
| 模型 | `backend/models/daily_star_private.py:148` | `daily-star` | `contract-daily-star-data` |
| 后台页面 | `admin/pages/daily-star.html:1` | `daily-star` | `contract-daily-star-admin` |
| H5页面 | `frontend/pages/xingyu.html:1` | `daily-star` | `contract-daily-star-api` |
| HTTP路由 | `backend/routers/admin/feed_mgmt.py:163` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/feed_mgmt.py:189` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/feed_mgmt.py:194` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/feed_mgmt.py:624` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/feed_mgmt.py:637` | `life-feed` | `contract-life-feed-api` |
| 模型 | `backend/models/feed_image_trace.py:16` | `life-feed` | `contract-life-feed-data` |
| 模型 | `backend/models/feed_image_trace.py:28` | `life-feed` | `contract-life-feed-data` |
| 模型 | `backend/models/feed_image_trace.py:49` | `life-feed` | `contract-life-feed-data` |
| 模型 | `backend/models/feed_image_trace.py:62` | `life-feed` | `contract-life-feed-data` |
| 模型 | `backend/models/feed_image_trace.py:78` | `life-feed` | `contract-life-feed-data` |
| 模型 | `backend/models/feed_image_trace.py:94` | `life-feed` | `contract-life-feed-data` |
| HTTP路由 | `backend/routers/admin/feed_mgmt.py:239` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/feed_mgmt.py:296` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/feed_mgmt.py:302` | `life-feed` | `contract-life-feed-api` |
| HTTP路由 | `backend/routers/admin/feed_mgmt.py:308` | `life-feed` | `contract-life-feed-api` |
| 后台页面 | `admin/pages/feed-image-request.html:1` | `life-feed` | `contract-life-feed-admin` |
| 后台页面 | `admin/pages/feed-image-env-single.html:1` | `life-feed` | `contract-life-feed-admin` |
| 后台页面 | `admin/pages/feed-image-route.html:1` | `life-feed` | `contract-life-feed-admin` |
| 后台页面 | `admin/pages/feed-image-env-group.html:1` | `life-feed` | `contract-life-feed-admin` |
| 后台页面 | `admin/pages/feed-image-person-single.html:1` | `life-feed` | `contract-life-feed-admin` |
| 后台页面 | `admin/pages/feed-image-person-group.html:1` | `life-feed` | `contract-life-feed-admin` |
| 后台页面 | `admin/pages/chat-voice.html:1` | `chat-emotion` | `contract-chat-emotion-admin` |
| 模型 | `backend/models/chat_group.py:9` | `chat-emotion` | `contract-chat-emotion-data` |
| 模型 | `backend/models/chat_send.py:12` | `chat-emotion` | `contract-chat-emotion-data` |
| 模型 | `backend/models/chat_voice.py:11`、`backend/models/chat_voice.py:54` | `chat-emotion` | `contract-chat-emotion-data` |
| 模型 | `backend/models/chat_voice_access.py:9`、`backend/models/chat_voice_access.py:23` | `chat-emotion` | `contract-chat-emotion-data` |
| 模型 | `backend/models/chat_voice_alert.py:9` | `chat-emotion` | `contract-chat-emotion-data` |
| 模型 | `backend/models/chat_voice_cleanup.py:9` | `chat-emotion` | `contract-chat-emotion-data` |
| 模型 | `backend/models/chat_voice_draft.py:14` | `chat-emotion` | `contract-chat-emotion-data` |
| 模型 | `backend/models/chat_voice_usage.py:9` | `chat-emotion` | `contract-chat-emotion-data` |
| HTTP路由 | `backend/routers/admin/chat_prompt_lab.py:60`、`backend/routers/admin/chat_prompt_lab.py:82`、`backend/routers/admin/chat_prompt_lab.py:95`、`backend/routers/admin/chat_prompt_lab.py:103` | `persona-prompt-world-state` | `contract-persona-api` |
| HTTP路由 | `backend/routers/admin/chat_voice.py:36`、`backend/routers/admin/chat_voice.py:44`、`backend/routers/admin/chat_voice.py:61`、`backend/routers/admin/chat_voice.py:69`、`backend/routers/admin/chat_voice.py:84` | `chat-emotion` | `contract-chat-emotion-admin` |
| HTTP路由 | `backend/routers/admin/chat_voice_ops.py:37`、`backend/routers/admin/chat_voice_ops.py:42`、`backend/routers/admin/chat_voice_ops.py:47`、`backend/routers/admin/chat_voice_ops.py:52`、`backend/routers/admin/chat_voice_ops.py:58` | `chat-emotion` | `contract-chat-emotion-admin` |
| HTTP路由 | `backend/routers/admin/chat_voice_ops.py:63`、`backend/routers/admin/chat_voice_ops.py:68`、`backend/routers/admin/chat_voice_ops.py:73`、`backend/routers/admin/chat_voice_ops.py:78`、`backend/routers/admin/chat_voice_ops.py:83` | `chat-emotion` | `contract-chat-emotion-admin` |
| HTTP路由 | `backend/routers/admin/chat_voice_ops.py:89`、`backend/routers/admin/chat_voice_ops.py:95`、`backend/routers/admin/chat_voice_ops.py:100`、`backend/routers/admin/chat_voice_ops.py:105` | `chat-emotion` | `contract-chat-emotion-admin` |
| HTTP路由 | `backend/routers/chat_voice.py:30`、`backend/routers/chat_voice.py:41`、`backend/routers/chat_voice.py:50`、`backend/routers/chat_voice.py:59` | `chat-emotion` | `contract-chat-emotion-api` |
| HTTP路由 | `backend/routers/chat_voice_media.py:68`、`backend/routers/chat_voice_media.py:94`、`backend/routers/chat_voice_media.py:112`、`backend/routers/chat_voice_media.py:118`、`backend/routers/chat_voice_media.py:126` | `chat-emotion` | `contract-chat-emotion-api` |
| HTTP路由 | `backend/routers/chat_voice_media.py:138`、`backend/routers/chat_voice_media.py:151` | `chat-emotion` | `contract-chat-emotion-api` |
