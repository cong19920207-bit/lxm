"""每个生成尝试的原始组归属。组首消息的 sort_seq 是稳定的额度键。"""
from sqlalchemy import CheckConstraint, ForeignKey, Index, JSON
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base
from backend.models.memory_control import U64, UUID, ascii_string


class ChatGroupAttempt(Base):
    __tablename__ = "chat_group_attempt"
    __table_args__ = (
        CheckConstraint("operation IN ('send','resend','legacy')", name="ck_chat_attempt_op"),
        Index("ix_chat_attempt_group", "user_id", "group_id"),
        Index("ix_chat_attempt_message", "user_id", "trigger_message_id"),
    )
    generation_id: Mapped[str] = mapped_column(UUID, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    group_id: Mapped[str] = mapped_column(UUID)
    anchor_sort_seq: Mapped[int] = mapped_column(U64)
    operation: Mapped[str] = mapped_column(ascii_string(8))
    channel: Mapped[str] = mapped_column(ascii_string(12))
    origin: Mapped[str] = mapped_column(ascii_string(32), server_default="unverified")
    trigger_message_id: Mapped[int | None]
    previous_generation_id: Mapped[str | None] = mapped_column(UUID)
    closed_by_generation_id: Mapped[str | None] = mapped_column(UUID)
    requirement: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    playback: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    delivery: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    timing: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
