"""完整文案对。文案可变，轮换及撤回只认系统分配的 ID。"""
from uuid import uuid4

from sqlalchemy import Boolean, CheckConstraint, String, false
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base


class EntryCopyGroup(Base):
    __tablename__ = "entry_copy_group"
    __table_args__ = (
        CheckConstraint("length(trim(first_text)) > 0", name="ck_entry_first_nonempty"),
        CheckConstraint("length(trim(second_text)) > 0", name="ck_entry_second_nonempty"),
        CheckConstraint("NOT (deleted AND enabled)", name="ck_entry_deleted_disabled"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_bin"},
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    first_text: Mapped[str] = mapped_column(String(8))
    second_text: Mapped[str] = mapped_column(String(10))
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=false(), default=False)
    deleted: Mapped[bool] = mapped_column(Boolean, server_default=false(), default=False)
