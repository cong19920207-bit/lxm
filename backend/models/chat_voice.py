"""聊天语音资源。正式正文仍只写在 conversation_log。"""
from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, ForeignKeyConstraint, Index, JSON, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base
from backend.models.memory_control import INSTANT, UUID, ascii_string


class ChatVoiceMessage(Base):
    __tablename__ = "chat_voice_message"
    __table_args__ = (
        UniqueConstraint("conversation_id", name="uq_chat_voice_conversation"),
        UniqueConstraint("object_key", name="uq_chat_voice_object"),
        # 不级联删除。清理任务确认对象已删除后，才可移除最后一份定位依据。
        ForeignKeyConstraint(
            ["user_id", "conversation_id", "role", "message_type"],
            ["conversation_log.user_id", "conversation_log.id", "conversation_log.role",
             "conversation_log.message_type"], name="fk_chat_voice_owner",
        ),
        CheckConstraint("message_type = 'voice'", name="ck_chat_voice_type"),
        CheckConstraint("format = 'mp3' AND byte_size > 0 AND duration_ms > 0 "
                        "AND length(sha256) = 64", name="ck_chat_voice_media"),
        CheckConstraint("(role = 'user' AND heard_at IS NULL AND voice_version IS NULL) "
                        "OR (role = 'assistant' AND voice_version IS NOT NULL)",
                        name="ck_chat_voice_role"),
        CheckConstraint("(availability = 'available' AND cleanup_status = 'none') OR "
                        "(availability = 'revoked' AND cleanup_status IN ('pending','failed','deleted'))",
                        name="ck_chat_voice_state"),
        Index("ix_chat_voice_cleanup", "cleanup_status", "created_at"),
    )

    audio_id: Mapped[str] = mapped_column(UUID, primary_key=True)
    user_id: Mapped[int]
    conversation_id: Mapped[int]
    role: Mapped[str] = mapped_column(String(20))
    message_type: Mapped[str] = mapped_column(ascii_string(8), server_default="voice")
    object_key: Mapped[str] = mapped_column(ascii_string(192))
    format: Mapped[str] = mapped_column(ascii_string(8), server_default="mp3")
    byte_size: Mapped[int]
    duration_ms: Mapped[int]
    sha256: Mapped[str] = mapped_column(ascii_string(64))
    availability: Mapped[str] = mapped_column(ascii_string(12), server_default="available")
    cleanup_status: Mapped[str] = mapped_column(ascii_string(12), server_default="none")
    heard_at: Mapped[datetime | None] = mapped_column(INSTANT)
    transcript_viewed_at: Mapped[datetime | None] = mapped_column(INSTANT)
    # 用户侧为识别来源，助手侧为合成模型及音色版本。
    source: Mapped[str] = mapped_column(ascii_string(96))
    voice_version: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(INSTANT, default=datetime.utcnow)


class ChatVoiceListening(Base):
    """每组有效依据仅处理一次。未采纳的事件不覆盖已生效的决定。"""
    __tablename__ = "chat_voice_listening"
    __table_args__ = (
        ForeignKeyConstraint(["user_id", "action_id"], ["conversation_log.user_id", "conversation_log.id"],
                             name="fk_listening_action"),
        ForeignKeyConstraint(["user_id", "time_id"], ["conversation_log.user_id", "conversation_log.id"],
                             name="fk_listening_time"),
        UniqueConstraint("user_id", "basis", name="uq_listening_basis"),
        Index("ix_listening_current", "user_id", "applied", "id"),
        CheckConstraint("action IN ('disable','restore')", name="ck_listening_action"),
        CheckConstraint("time_kind IN ('duration','until','default','none')", name="ck_listening_kind"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int]
    group_ref: Mapped[str] = mapped_column(ascii_string(64))
    basis: Mapped[str] = mapped_column(ascii_string(64))
    action_id: Mapped[int]
    time_id: Mapped[int | None]
    action_order: Mapped[int] = mapped_column(BigInteger)
    basis_order: Mapped[int] = mapped_column(BigInteger)
    action_at: Mapped[datetime] = mapped_column(INSTANT)
    time_at: Mapped[datetime | None] = mapped_column(INSTANT)
    sources: Mapped[dict] = mapped_column(JSON)
    action: Mapped[str] = mapped_column(ascii_string(12))
    time_kind: Mapped[str] = mapped_column(ascii_string(12))
    timezone_name: Mapped[str] = mapped_column(ascii_string(64))
    timezone_source: Mapped[str] = mapped_column(ascii_string(12))
    starts_at: Mapped[datetime] = mapped_column(INSTANT)
    expires_at: Mapped[datetime | None] = mapped_column(INSTANT)
    applied: Mapped[bool]
    outcome: Mapped[str] = mapped_column(ascii_string(24))
    checked_at: Mapped[datetime] = mapped_column(INSTANT)
