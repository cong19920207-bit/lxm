"""每日星语的公共版本、配置、运行记录及模块自有审计。"""
from datetime import date, datetime
from uuid import uuid4

from sqlalchemy import (
    JSON, Boolean, Date, DateTime, ForeignKey, ForeignKeyConstraint, Integer, String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base
from backend.models.daily_star_private import TABLE_OPTIONS


def new_id() -> str:
    return str(uuid4())


class StarOperation(Base):
    __tablename__ = "star_operation"
    __table_args__ = (TABLE_OPTIONS,)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    actor_kind: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[int | None] = mapped_column(Integer)
    actor_role: Mapped[str] = mapped_column(String(24))
    action: Mapped[str] = mapped_column(String(48))
    target_type: Mapped[str] = mapped_column(String(32))
    target_id: Mapped[str] = mapped_column(String(128))
    business_date: Mapped[date | None] = mapped_column(Date)
    source_version: Mapped[str | None] = mapped_column(String(64))
    target_version: Mapped[str | None] = mapped_column(String(64))
    request_digest: Mapped[str | None] = mapped_column(String(64))


class StarAudit(Base):
    __tablename__ = "star_audit"
    __table_args__ = (TABLE_OPTIONS,)

    operation_id: Mapped[str] = mapped_column(ForeignKey("star_operation.id", ondelete="RESTRICT"), primary_key=True)
    reason_code: Mapped[str] = mapped_column(String(48))
    outcome: Mapped[str] = mapped_column(String(32))
    recorded_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class StarAdminReceipt(Base):
    """与业务、审计同事务生成，不存私人内容。"""
    __tablename__ = "star_admin_receipt"
    __table_args__ = (TABLE_OPTIONS,)

    operation_id: Mapped[str] = mapped_column(ForeignKey("star_operation.id"), primary_key=True)
    result: Mapped[dict] = mapped_column(JSON)


class StarSkySnapshot(Base):
    __tablename__ = "star_sky_snapshot"
    __table_args__ = (UniqueConstraint("business_date", name="uq_star_sky_day"), TABLE_OPTIONS)

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    business_date: Mapped[date] = mapped_column(Date)
    reference_utc: Mapped[datetime] = mapped_column(DateTime)
    coordinates: Mapped[str] = mapped_column(String(128))
    library_version: Mapped[str] = mapped_column(String(64))
    rule_version: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(24))
    positions: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    aspects: Mapped[list | None] = mapped_column(JSON(none_as_null=True))
    moon_phase: Mapped[str | None] = mapped_column(String(32))
    error_code: Mapped[str | None] = mapped_column(String(48))


class StarPublicVersion(Base):
    __tablename__ = "star_public_version"
    __table_args__ = (TABLE_OPTIONS,)

    business_date: Mapped[date] = mapped_column(Date, primary_key=True)
    sign: Mapped[str] = mapped_column(String(16), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(24))
    content: Mapped[dict] = mapped_column(JSON)
    snapshot_id: Mapped[str | None] = mapped_column(ForeignKey("star_sky_snapshot.id"))
    rule_version: Mapped[str | None] = mapped_column(String(64))
    model_version: Mapped[str | None] = mapped_column(String(128))
    prompt_version: Mapped[str | None] = mapped_column(String(64))
    operation_id: Mapped[str | None] = mapped_column(ForeignKey("star_operation.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class StarPublicDay(Base):
    """展示指针与草稿版本分开，复合外键绑定日期、星座和被选版本。"""

    __tablename__ = "star_public_day"
    __table_args__ = (
        ForeignKeyConstraint(["business_date", "sign", "active_version"],
                             ["star_public_version.business_date", "star_public_version.sign", "star_public_version.version"],
                             name="fk_star_public_day_active"),
        TABLE_OPTIONS,
    )
    business_date: Mapped[date] = mapped_column(Date, primary_key=True)
    sign: Mapped[str] = mapped_column(String(16), primary_key=True)
    active_version: Mapped[int | None] = mapped_column(Integer)
    revision: Mapped[int] = mapped_column(Integer, server_default="0")
    blocked: Mapped[bool] = mapped_column(Boolean, server_default="0")
    withdrawn: Mapped[bool] = mapped_column(Boolean, server_default="0")
    auto_replaced: Mapped[bool] = mapped_column(Boolean, server_default="0")
    switched_at: Mapped[datetime | None] = mapped_column(DateTime)


class StarTarotDeck(Base):
    __tablename__ = "star_tarot_deck"
    __table_args__ = (TABLE_OPTIONS,)

    version: Mapped[str] = mapped_column(String(64), primary_key=True)
    state: Mapped[str] = mapped_column(String(24))
    card_back: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    operation_id: Mapped[str | None] = mapped_column(ForeignKey("star_operation.id"))


class StarTarotCard(Base):
    __tablename__ = "star_tarot_card"
    __table_args__ = (UniqueConstraint("deck_version", "position", name="uq_star_deck_position"), TABLE_OPTIONS)

    deck_version: Mapped[str] = mapped_column(ForeignKey("star_tarot_deck.version"), primary_key=True)
    card_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    position: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(64))
    upright: Mapped[dict] = mapped_column(JSON)
    reversed: Mapped[dict] = mapped_column(JSON)
    asset: Mapped[dict] = mapped_column(JSON)
    state: Mapped[str] = mapped_column(String(24))


class StarConfigVersion(Base):
    __tablename__ = "star_config_version"
    __table_args__ = (TABLE_OPTIONS,)

    path: Mapped[str] = mapped_column(String(48), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    state: Mapped[str] = mapped_column(String(24))
    value: Mapped[dict] = mapped_column(JSON)
    updated_by: Mapped[int | None] = mapped_column(Integer)
    effective_at: Mapped[datetime | None] = mapped_column(DateTime)
    operation_id: Mapped[str | None] = mapped_column(ForeignKey("star_operation.id"))


class StarTrial(Base):
    __tablename__ = "star_trial"
    __table_args__ = (
        ForeignKeyConstraint(["path", "draft_version"], ["star_config_version.path", "star_config_version.version"],
                             name="fk_star_trial_draft"), TABLE_OPTIONS,
    )
    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    path: Mapped[str] = mapped_column(String(48))
    draft_version: Mapped[int] = mapped_column(Integer)
    sample_type: Mapped[str] = mapped_column(String(16))
    passed: Mapped[bool] = mapped_column(Boolean)
    elapsed_ms: Mapped[int] = mapped_column(Integer)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    error_code: Mapped[str | None] = mapped_column(String(48))
    operator_id: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class StarTask(Base):
    __tablename__ = "star_task"
    __table_args__ = (TABLE_OPTIONS,)

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    task_key: Mapped[str] = mapped_column(String(128), unique=True)
    kind: Mapped[str] = mapped_column(String(32))
    business_date: Mapped[date] = mapped_column(Date)
    sign: Mapped[str | None] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(24))
    versions: Mapped[dict] = mapped_column(JSON)
    retry_count: Mapped[int] = mapped_column(Integer, server_default="0")
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    error_code: Mapped[str | None] = mapped_column(String(48))
    operation_id: Mapped[str | None] = mapped_column(ForeignKey("star_operation.id"))


class StarTaskAttempt(Base):
    __tablename__ = "star_task_attempt"
    __table_args__ = (TABLE_OPTIONS,)

    task_id: Mapped[str] = mapped_column(ForeignKey("star_task.id"), primary_key=True)
    attempt: Mapped[int] = mapped_column(Integer, primary_key=True)
    status: Mapped[str] = mapped_column(String(24))
    started_at: Mapped[datetime] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    elapsed_ms: Mapped[int | None] = mapped_column(Integer)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    actual_model: Mapped[str | None] = mapped_column(String(128))
    provider_ok: Mapped[bool | None] = mapped_column(Boolean)
    price_receipt: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    error_code: Mapped[str | None] = mapped_column(String(48))


STAR_PUBLIC_TABLES = frozenset(model.__tablename__ for model in (
    StarSkySnapshot, StarPublicVersion, StarPublicDay, StarTarotDeck, StarTarotCard,
    StarConfigVersion, StarTrial, StarTask, StarTaskAttempt, StarOperation, StarAudit, StarAdminReceipt,
))
