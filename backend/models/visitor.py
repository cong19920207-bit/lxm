"""H5 analytics. All stored times are naive UTC, all day keys are Beijing dates."""
from datetime import date, datetime

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Date, DateTime, Index, JSON, String
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base


TIME = DateTime().with_variant(DATETIME(fsp=6), "mysql")
SNAPSHOT = JSON(none_as_null=True)


class VisitorActivation(Base):
    __tablename__ = "h5_visitor_activation"
    __table_args__ = (CheckConstraint("id = 1", name="ck_h5_visitor_activation_one"),)
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    enabled_at: Mapped[datetime] = mapped_column(TIME)


class VisitorDay(Base):
    __tablename__ = "h5_visitor_day"
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    visitors: Mapped[int] = mapped_column(BigInteger, server_default="0")
    visits: Mapped[int] = mapped_column(BigInteger, server_default="0")
    opens: Mapped[int] = mapped_column(BigInteger, server_default="0")
    unidentified_opens: Mapped[int] = mapped_column(BigInteger, server_default="0")


class VisitorDevice(Base):
    __tablename__ = "h5_visitor_device"
    __table_args__ = (Index("ix_h5_device_recent", "last_at", "visitor_id"),)
    visitor_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    first_at: Mapped[datetime] = mapped_column(TIME)
    last_at: Mapped[datetime] = mapped_column(TIME)
    last_event_id: Mapped[str] = mapped_column(String(36))
    identity: Mapped[str] = mapped_column(String(32))
    network: Mapped[dict | None] = mapped_column(SNAPSHOT)
    profile: Mapped[dict | None] = mapped_column(SNAPSHOT)
    profile_at: Mapped[datetime | None] = mapped_column(TIME)
    cohort_origin_known: Mapped[bool] = mapped_column(Boolean, server_default="0")
    main_first_day: Mapped[date | None] = mapped_column(Date)
    main_days_mask: Mapped[int] = mapped_column(BigInteger, server_default="0")
    visits: Mapped[int] = mapped_column(BigInteger, server_default="0")
    opens: Mapped[int] = mapped_column(BigInteger, server_default="0")


class VisitorVisit(Base):
    __tablename__ = "h5_visitor_visit"
    __table_args__ = (Index("ix_h5_visit_day_device", "day", "visitor_id", "started_at"),
                      Index("ix_h5_visit_expiry", "last_activity"),)
    # The first foreground event owns the visit id and its immutable start snapshot.
    visit_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    day: Mapped[date] = mapped_column(Date)
    visitor_id: Mapped[str] = mapped_column(String(36))
    started_at: Mapped[datetime] = mapped_column(TIME)
    last_activity: Mapped[datetime] = mapped_column(TIME)
    opens: Mapped[int] = mapped_column(BigInteger, server_default="0")


class VisitorEvent(Base):
    __tablename__ = "h5_visitor_event"
    __table_args__ = (Index("ix_h5_event_device_day", "visitor_id", "day", "occurred_at"),
                      Index("ix_h5_event_visit", "visit_id", "occurred_at"),
                      Index("ix_h5_event_expiry", "occurred_at"),)
    event_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    visitor_id: Mapped[str | None] = mapped_column(String(36))
    visit_id: Mapped[str | None] = mapped_column(String(36))
    day: Mapped[date] = mapped_column(Date)
    kind: Mapped[str] = mapped_column(String(16))
    action: Mapped[str | None] = mapped_column(String(32))
    parent_event_id: Mapped[str | None] = mapped_column(String(36))
    interval_start: Mapped[datetime | None] = mapped_column(TIME)
    subject_id: Mapped[int | None] = mapped_column(BigInteger)
    entry: Mapped[str] = mapped_column(String(32))
    occurred_at: Mapped[datetime] = mapped_column(TIME)
    received_at: Mapped[datetime] = mapped_column(TIME)
    identity: Mapped[str] = mapped_column(String(32))
    identity_source: Mapped[str] = mapped_column(String(16))
    network: Mapped[dict | None] = mapped_column(SNAPSHOT)
    delayed: Mapped[bool] = mapped_column(Boolean, server_default="0")


class VisitorCoverage(Base):
    """A bounded interval supported by evidence in this database's environment."""
    __tablename__ = "h5_visitor_coverage"
    __table_args__ = (CheckConstraint("ends_at > starts_at", name="ck_h5_coverage_interval"),)
    source: Mapped[str] = mapped_column(String(64), primary_key=True)
    starts_at: Mapped[datetime] = mapped_column(TIME, primary_key=True)
    ends_at: Mapped[datetime] = mapped_column(TIME)
    evidence: Mapped[str] = mapped_column(String(120))


class VisitorCohortDay(Base):
    __tablename__ = "h5_visitor_cohort_day"
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    firsts: Mapped[int] = mapped_column(BigInteger, server_default="0")
    uncertain: Mapped[int] = mapped_column(BigInteger, server_default="0")
    d1: Mapped[int] = mapped_column(BigInteger, server_default="0")
    d7: Mapped[int] = mapped_column(BigInteger, server_default="0")
    d14: Mapped[int] = mapped_column(BigInteger, server_default="0")
    d30: Mapped[int] = mapped_column(BigInteger, server_default="0")


class VisitorChatFact(Base):
    __tablename__ = "h5_visitor_chat_fact"
    __table_args__ = (Index("ix_h5_chat_accepted", "accepted_at"),)
    conversation_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    event_id: Mapped[str] = mapped_column(String(36), unique=True)
    visitor_id: Mapped[str] = mapped_column(String(36))
    user_id: Mapped[int] = mapped_column()
    accepted_at: Mapped[datetime] = mapped_column(TIME)
    round_id: Mapped[str | None] = mapped_column(String(36))


class VisitorTarotGate(Base):
    __tablename__ = "h5_tarot_gate"
    stream: Mapped[str] = mapped_column(String(12), primary_key=True)
    effective_at: Mapped[datetime] = mapped_column(TIME, primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean)


class VisitorStarAction(Base):
    __tablename__ = "h5_star_action"
    __table_args__ = (Index("ix_h5_star_action_time", "action", "occurred_at"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    action: Mapped[str] = mapped_column(String(24))
    occurred_at: Mapped[datetime] = mapped_column(TIME)
    member: Mapped[str] = mapped_column(String(64))


VISITOR_TABLE_NAMES = {model.__tablename__ for model in (
    VisitorActivation, VisitorDay, VisitorDevice, VisitorVisit, VisitorEvent, VisitorCoverage, VisitorCohortDay, VisitorChatFact, VisitorTarotGate, VisitorStarAction,
)}
