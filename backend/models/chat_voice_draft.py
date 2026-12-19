"""临时录音。草稿归属与私有对象定位只在服务端可读。"""
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index, JSON, LargeBinary, Text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects import mysql

from backend.database import Base
from backend.models.memory_control import UUID, DIGEST, INSTANT, ascii_string

REQUEST = LargeBinary(256).with_variant(mysql.VARBINARY(256), "mysql")


class VoiceDraft(Base):
    __tablename__ = "chat_voice_draft"
    __table_args__ = (
        CheckConstraint("state IN ('receiving','recognizing','retryable','ready','rerecord','cancelled','expired','bound')",
                        name="ck_voice_draft_state"),
        Index("ix_voice_draft_owner", "user_id", "created_at"),
        Index("ix_voice_draft_expiry", "state", "expires_at"),
    )
    draft_id: Mapped[str] = mapped_column(UUID, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    request_id: Mapped[bytes] = mapped_column(REQUEST)
    terminal: Mapped[str] = mapped_column(ascii_string(24))
    environment: Mapped[str] = mapped_column(ascii_string(40))
    asr_ref: Mapped[str] = mapped_column(ascii_string(16))
    asr_revision: Mapped[bytes] = mapped_column(DIGEST)
    config_version: Mapped[int]
    ticket_hash: Mapped[bytes | None] = mapped_column(DIGEST)
    ticket_expires_at: Mapped[datetime] = mapped_column(INSTANT)
    created_at: Mapped[datetime] = mapped_column(INSTANT)
    expires_at: Mapped[datetime] = mapped_column(INSTANT)
    state: Mapped[str] = mapped_column(ascii_string(16))
    samples: Mapped[int]
    pcm_hash: Mapped[bytes | None] = mapped_column(DIGEST)
    transcript: Mapped[str | None] = mapped_column(Text)
    cues: Mapped[list | None] = mapped_column(JSON(none_as_null=True))
    audio_id: Mapped[str | None] = mapped_column(UUID, unique=True)
    object_key: Mapped[str | None] = mapped_column(ascii_string(192))
    sha256: Mapped[str | None] = mapped_column(ascii_string(64))
    byte_size: Mapped[int | None]
    bound_message_id: Mapped[int | None] = mapped_column(unique=True)
    usage: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    cleanup_due: Mapped[datetime | None] = mapped_column(INSTANT)
