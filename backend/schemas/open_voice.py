"""Public voice protocol. Keep configuration, transcripts and provider identifiers private."""
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, Field


def _check_cursor_range(value: str) -> str:
    if int(value) > 2**63 - 1:
        raise ValueError("游标超出通话序号范围")
    return value


# Keep the wire type a string even in generated clients with 53-bit numbers.
CallCursor = Annotated[str, Field(pattern=r"^[1-9][0-9]{0,18}$"), AfterValidator(_check_cursor_range)]


CallState = Literal[
    "deciding", "ringing", "connected", "reconnecting", "ending",
    "ended", "missed", "failed", "cancelled",
]


class VoiceQuota(BaseModel):
    remaining_seconds: int


class CreatedCall(BaseModel):
    call_id: UUID
    status: CallState
    call_ticket: str | None = Field(description="首连单次票据。重放时票据已使用或过期则为 null。")


class CallBlocked(BaseModel):
    block_reason: str


class InvalidCallRequest(BaseModel):
    detail: list[dict]


class CrisisResource(BaseModel):
    banner: str
    resource: str
    expires_at: str


class CallStatus(BaseModel):
    call_id: UUID
    status: CallState
    end_reason: str | None
    has_connected: bool
    duration_seconds: int
    end_message: str
    show_end_page: bool
    crisis: CrisisResource | None


class CallEnd(BaseModel):
    call_id: UUID
    changed: bool
    cleanup_pending: bool


class ReconnectTicket(BaseModel):
    call_id: UUID
    call_ticket: str
    expires_ms: int = Field(description="重连票据的过期时间，Unix 毫秒。")


class CallCard(BaseModel):
    call_id: UUID
    sort_seq: str = Field(description="与聊天共用的十进制序号，按整数比较。")
    created_at: str | None
    call_status: Literal["ended", "missed"]
    duration_seconds: int
    summary_status: Literal["pending", "ready", "failed", "not_applicable"]
    call_summary: str | None
    crisis_resource: CrisisResource | None


class CallPage(BaseModel):
    items: list[CallCard]
    next_cursor: str | None
    has_more: bool
