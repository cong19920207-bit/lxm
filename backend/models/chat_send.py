"""首发身份。保留原受理依据，无正文、转写或可播放地址。"""
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base
from backend.models.chat_voice_draft import REQUEST
from backend.models.memory_control import UUID, INSTANT, ascii_string


class ChatSendIntent(Base):
    __tablename__ = "chat_send_intent"
    __table_args__ = (
        CheckConstraint("(accepted_generation_id IS NULL) = (conversation_id IS NULL)", name="ck_send_ref"),
        CheckConstraint("accepted_generation_id IS NULL OR abandoned_at IS NULL", name="ck_send_outcome"),
        CheckConstraint("draft_id IS NULL OR accepted_generation_id IS NULL OR audio_digest IS NOT NULL",
                        name="ck_send_audio"),
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    request_id: Mapped[bytes] = mapped_column(REQUEST, primary_key=True)
    draft_id: Mapped[str | None] = mapped_column(UUID, unique=True)
    audio_digest: Mapped[str | None] = mapped_column(ascii_string(64))
    prepared_at: Mapped[datetime | None] = mapped_column(INSTANT)
    window_until: Mapped[datetime | None] = mapped_column(INSTANT)
    expires_at: Mapped[datetime] = mapped_column(INSTANT)
    accepted_generation_id: Mapped[str | None] = mapped_column(UUID)
    conversation_id: Mapped[int | None]
    abandoned_at: Mapped[datetime | None] = mapped_column(INSTANT)
    abandon_requested_at: Mapped[datetime | None] = mapped_column(INSTANT)
