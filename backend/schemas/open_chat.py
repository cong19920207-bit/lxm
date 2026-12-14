# -*- coding: utf-8 -*-
# Open API v1 对话 Schema

from typing import Literal

from pydantic import BaseModel, Field


class OpenChatSendRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=2000)


class MessageRef(BaseModel):
    source: Literal["assistant", "agent"]
    id: int


class UnreadAnchor(MessageRef):
    sort_seq: str


class UnreadSummary(BaseModel):
    count: int
    first_unread: UnreadAnchor | None
    latest_unread: UnreadAnchor | None


class UnreadStatus(BaseModel):
    unread: list[MessageRef]


class InvalidMessageIds(BaseModel):
    # A count violation is a single message; invalid IDs use FastAPI's error list.
    detail: str | list[dict]


class MessageRead(MessageRef):
    is_read: Literal[True]


class AgentItem(BaseModel):
    id: int
    trigger_type: str
    content: str
    action_score: float
    created_at: str | None


class AgentUnread(BaseModel):
    count: int


class TimelineItem(BaseModel):
    source: Literal["user", "assistant", "agent"]
    sort_seq: int
    id: int
    content: str
    created_at: str | None
    emotion_label: str | None
    delivery_status: str | None
    skipped_in_prompt: bool | None
    is_read: bool | None
    trigger_type: str | None


class TimelinePage(BaseModel):
    items: list[TimelineItem]
    next_cursor: int | None
    has_more: bool


class ReplyBubble(BaseModel):
    id: int
    sort_seq: str
    type: Literal["text"]
    content: str
    is_read: bool


class ReplyEmotion(BaseModel):
    label: str
    confidence: float


class ChatRound(BaseModel):
    round_id: str
    messages: list[ReplyBubble]
    emotion: ReplyEmotion


class SubmittedMessage(BaseModel):
    source: Literal["user"]
    id: int
    sort_seq: str


class SubmissionStatus(BaseModel):
    operation: Literal["send", "resend"]
    request_id: str
    admission_state: Literal["accepted", "not_found", "expired", "unverified"]
    processing_state: Literal["pending", "success", "failed", "superseded", "unverified"] | None
    status_reason: str | None
    state_origin: Literal["lifecycle", "unavailable"] | None
    state_revision: str | None
    status_observed_at: str
    accepted_generation_id: str | None
    effective_generation_id: str | None
    accepted_at: str | None
    original_deadline_at: str | None
    effective_deadline_at: str | None
    reconcile_until: str | None
    dedupe_expires_at: str | None
    source_messages: list[SubmittedMessage]
    result: ChatRound | None
    can_resend: bool
