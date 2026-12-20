# -*- coding: utf-8 -*-
# SQLAlchemy 数据模型包，导出所有表模型

from backend.models.admin_config import AdminConfig
from backend.models.memory_config import MemoryConfigHead, MemoryConfigPublish
from backend.models.memory_maintenance import MemoryMaintenanceEvent
from backend.models.memory_control import (
    MemoryRuntimeFence, MemoryIdentity, MemoryOperation, MemoryIndexTask,
    MemoryUseClaim, MemoryUseItem,
)
from backend.models.admin_operation_log import AdminOperationLog
from backend.models.admin_user import AdminUser
from backend.models.agent_aware_queue import AgentAwareQueue
from backend.models.agent_message import AgentMessage, TriggerType
from backend.models.future_consumption import FutureConsumption
from backend.models.ai_diary import AiDiary
from backend.models.conversation_log import ConversationLog
from backend.models.chat_voice import ChatVoiceListening, ChatVoiceMessage
from backend.models.chat_voice_draft import VoiceDraft
from backend.models.chat_group import ChatGroupAttempt
from backend.models.chat_send import ChatSendIntent
from backend.models.emotion_log import EmotionLog
from backend.models.entry_copy import EntryCopyGroup
from backend.models.feed_comment import FeedComment
from backend.models.feed_like import FeedLike
from backend.models.feed_post import FeedPost
from backend.models import feed_image_trace, feed_video, feed_video_upload
from backend.models import visitor
from backend.models import daily_star_private, daily_star
from backend.models.life_plan import LifePlan
from backend.models.life_plan_outline import LifePlanOutline
from backend.models.login_log import LoginLog
from backend.models.memory import Memory
from backend.models.relationship import Relationship
from backend.models.relationship_change_history import RelationshipChangeHistory
from backend.models.relationship_growth_log import RelationshipGrowthLog
from backend.models.relationship_level_history import RelationshipLevelHistory
from backend.models.realtime_voice import (
    VOICE_TABLE_NAMES,
    VoiceCall,
    VoiceCallCreateIdempotency,
    VoiceCallTurn,
    VoiceCapabilityEvidence,
    VoiceCrisisRecord,
    VoiceFollowupJob,
    VoiceMemoryJob,
    VoiceMemoryTrace,
    VoiceMetricDaily,
    VoicePostprocessJob,
    VoiceQuotaAccount,
    VoiceUsageLedger,
)
from backend.models.user import User
from backend.models.user_api_key import UserApiKey
from backend.models.user_short_term_emotion import UserShortTermEmotion
from backend.models.user_timeline_seq import UserTimelineSeq
from backend.models.world_state import WorldState
from backend.models.worldview_event import WorldviewEvent
from backend.models.worldview_snapshot import WorldviewSnapshot

__all__ = [
    "User",
    "UserApiKey",
    "UserShortTermEmotion",
    "ConversationLog",
    "ChatVoiceMessage",
    "ChatVoiceListening",
    "VoiceDraft",
    "ChatGroupAttempt",
    "ChatSendIntent",
    "Memory",
    "EmotionLog",
    "EntryCopyGroup",
    "Relationship",
    "RelationshipChangeHistory",
    "RelationshipLevelHistory",
    "RelationshipGrowthLog",
    "VOICE_TABLE_NAMES",
    "VoiceCall",
    "VoiceCallCreateIdempotency",
    "VoiceCallTurn",
    "VoiceQuotaAccount",
    "VoiceUsageLedger",
    "VoiceMemoryJob",
    "VoicePostprocessJob",
    "VoiceFollowupJob",
    "VoiceMemoryTrace",
    "VoiceCapabilityEvidence",
    "VoiceCrisisRecord",
    "VoiceMetricDaily",
    "AiDiary",
    "AgentMessage",
    "TriggerType",
    "WorldState",
    "AdminConfig",
    "AdminUser",
    "AdminOperationLog",
    "LoginLog",
    "UserTimelineSeq",
    # ── 生活流（M1 STEP-001 新增）──
    "LifePlanOutline",
    "LifePlan",
    "WorldviewSnapshot",
    "WorldviewEvent",
    "FeedPost",
    "FeedLike",
    "FeedComment",
    "AgentAwareQueue",
]

from backend.models.memory_backfill import MemoryResetRun, MemoryResetItem, MemoryBackfillRun, MemoryBackfillItem

# Register transaction guards for worker/CLI sessions as well as HTTP imports.
from backend.services import memory_business_guard as _memory_business_guard

from backend.models.chat_lifecycle import ChatUserState, ChatGeneration, ChatSubmission, ChatSubmissionMessage, ChatMessageState, ChatGenerationMessage, ChatResendQuota, ChatLifecycleEffect

from backend.models.memory_diagnostic import MemoryDiagnosticRun
from backend.models.bgm import BgmTrack, BgmCatalog, BgmOperation, BgmAsset, BgmProcessingSlot
from backend.models.pet import (
    PET_TABLE_NAMES, PetRuleSnapshot, PetProfile, PetState, PetFactEvent, PetSnapshot,
    PetDisplayEntry, PetFormalText, PetTextSource, PetTaskCandidate, PetDiagnosticPayload, PetFactRequest,
)
from backend.models.pet_admin import PetAdminOperation, PetAdminAudit, PET_ADMIN_TABLE_NAMES
from backend.models.pet_config import PetConfigHead, PetConfigVersion, PetResource, PET_CONFIG_TABLE_NAMES
from backend.models.pet_rule_job import PetRuleJob, PET_RULE_JOB_TABLE_NAMES
from backend.models.pet_interaction import PetInteraction, PET_INTERACTION_TABLE_NAMES
from backend.models.pet_photo import PetPhotoAsset,PetPhotoDeleteJob
PET_MANAGED_TABLE_NAMES = {'pet_photo_asset','pet_photo_delete_job'} | PET_TABLE_NAMES | PET_ADMIN_TABLE_NAMES | PET_CONFIG_TABLE_NAMES | PET_RULE_JOB_TABLE_NAMES | PET_INTERACTION_TABLE_NAMES

from backend.models.pet_activity import PetActivity, PetAbsence, PetViewSession, PET_ACTIVITY_TABLE_NAMES
PET_MANAGED_TABLE_NAMES = PET_MANAGED_TABLE_NAMES | PET_ACTIVITY_TABLE_NAMES
from backend.models.pet_budget import PetBudgetMutex, PetRequestAttempt, PetBudgetEntry, PET_BUDGET_TABLE_NAMES
PET_MANAGED_TABLE_NAMES = PET_MANAGED_TABLE_NAMES | PET_BUDGET_TABLE_NAMES

from backend.models.pet_generation import PetGenerationTask, PET_GENERATION_TABLE_NAMES
PET_MANAGED_TABLE_NAMES = PET_MANAGED_TABLE_NAMES | PET_GENERATION_TABLE_NAMES

from backend.models.pet_return import PetReturn, PET_RETURN_TABLE_NAMES
PET_MANAGED_TABLE_NAMES = PET_MANAGED_TABLE_NAMES | PET_RETURN_TABLE_NAMES

from backend.models.pet_lifecycle import PetAccountLifecycle, PET_LIFECYCLE_TABLE_NAMES
PET_MANAGED_TABLE_NAMES = PET_MANAGED_TABLE_NAMES | PET_LIFECYCLE_TABLE_NAMES
from backend.models.pet_health import PetJobHealth
PET_MANAGED_TABLE_NAMES = PET_MANAGED_TABLE_NAMES | {'pet_job_health'}
from backend.models.pet_text_visibility import PetTextVisibility
from backend.models.chat_voice_access import VoiceGrant, VoiceAudit
PET_MANAGED_TABLE_NAMES = PET_MANAGED_TABLE_NAMES | {'pet_text_visibility'}
from backend.models.chat_voice_usage import VoiceUsage
from backend.models.chat_voice_alert import VoiceAlert
from backend.models.chat_voice_cleanup import VoiceCleanup
