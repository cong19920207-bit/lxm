"""后台逐条试听。名单、专属审计与通话、用户回放、功能测试均隔离。"""
from datetime import datetime
from sqlalchemy import String, Index
from sqlalchemy.orm import Mapped, mapped_column
from backend.database import Base
from backend.models.memory_control import INSTANT, UUID, DIGEST


class VoiceGrant(Base):
    __tablename__ = "chat_voice_admin_grant"
    environment: Mapped[str] = mapped_column(String(40), primary_key=True)
    admin_id: Mapped[int] = mapped_column(primary_key=True)
    revision: Mapped[str] = mapped_column(UUID)
    granted_by: Mapped[int]
    granted_at: Mapped[datetime] = mapped_column(INSTANT)
    reason: Mapped[str] = mapped_column(String(96))
    revoked_at: Mapped[datetime | None] = mapped_column(INSTANT)
    revoked_by: Mapped[int | None]
    revoke_reason: Mapped[str | None] = mapped_column(String(96))
    pending_audit: Mapped[bool] = mapped_column(default=False)


class VoiceAudit(Base):
    __tablename__ = "chat_voice_admin_audit"
    __table_args__ = (Index("ix_voice_audit_env_at","environment","at"),)
    id: Mapped[str] = mapped_column(UUID, primary_key=True)
    environment: Mapped[str] = mapped_column(String(40))
    at: Mapped[datetime] = mapped_column(INSTANT)
    actor: Mapped[int]
    action: Mapped[str] = mapped_column(String(24))
    object_ref: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(String(96))
    result: Mapped[str] = mapped_column(String(24))
    revision: Mapped[str | None] = mapped_column(UUID)
    ticket_digest: Mapped[bytes | None] = mapped_column(DIGEST, unique=True)
    session_digest: Mapped[bytes | None] = mapped_column(DIGEST)
    expires_at: Mapped[datetime | None] = mapped_column(INSTANT)
