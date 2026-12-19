# -*- coding: utf-8 -*-
# 对话模块的 Pydantic 请求/响应模型

from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, model_validator
from backend.services.chat_voice_capabilities import Terminal


class VoiceClient(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    terminal: Terminal
    can_play: bool


class VoiceCapability(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: int = Field(ge=1, le=1)
    can_play: bool


class PlaybackDeclaration(BaseModel):
    voice_capability: VoiceCapability | None = None
    voice_client: VoiceClient | None = None

    @model_validator(mode="after")
    def single_declaration(self):
        if self.voice_capability and self.voice_client:
            raise ValueError("只接受一份播放能力声明")
        return self


class PrepareSendRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    voice_draft_id: str | None = Field(None, pattern=r"^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$")


class ChatVisitorReference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: UUID
    visitor_id: UUID


class ChatSendRequest(PrepareSendRequest, PlaybackDeclaration):
    """发送消息请求体"""
    content: str | None = Field(None, min_length=1, max_length=2000, description="用户消息内容")
    visitor_reference: ChatVisitorReference | None = None
    client_message_id: str | None = Field(
        default=None,
        max_length=64,
        description="客户端幂等键（UUID 等）；可选，后续与 Idempotency-Key 对齐",
    )

    @model_validator(mode="after")
    def validate_input(self):
        if (self.content is None) == (self.voice_draft_id is None):
            raise ValueError("文字与录音草稿须二选一")
        if self.voice_draft_id and not (self.client_message_id or "").strip():
            raise ValueError("录音须提供原请求标识")
        return self


class ChatResendRequest(PlaybackDeclaration):
    """H5 绑定点击时的失败组和版本。旧请求重放先核对原 ID。"""
    group_id: str | None = Field(None, max_length=36)
    group_version: str | None = Field(None, max_length=20)
    client_resend_id: str | None = Field(
        default=None,
        max_length=128,
        description="客户端重发幂等键，可选",
    )


class EmotionData(BaseModel):
    """情绪数据"""
    label: str = Field(default="平静", description="情绪标签")
    confidence: float = Field(default=1.0, ge=0.0, le=1.0, description="置信度")


class ChatDeltaEvent(BaseModel):
    """SSE 流式增量事件"""
    type: str = "delta"
    content: str = ""


class ChatDoneEvent(BaseModel):
    """SSE 流式结束事件"""
    type: str = "done"
    emotion: EmotionData = Field(default_factory=EmotionData)
