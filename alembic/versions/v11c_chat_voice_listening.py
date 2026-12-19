"""临时收听限制与动作、时间依据。"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "v11c_chat_listening_001"
down_revision = "v11b_chat_voice_001"
branch_labels = depends_on = None


def upgrade():
    def ascii_type(n):
        return sa.String(n).with_variant(mysql.VARCHAR(n, charset="ascii", collation="ascii_bin"), "mysql")

    instant = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql")
    op.create_table(
        "chat_voice_listening",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("group_ref", ascii_type(64), nullable=False),
        sa.Column("basis", ascii_type(64), nullable=False),
        sa.Column("action_id", sa.Integer(), nullable=False),
        sa.Column("time_id", sa.Integer()),
        sa.Column("action_order", sa.BigInteger(), nullable=False),
        sa.Column("basis_order", sa.BigInteger(), nullable=False),
        sa.Column("action_at", instant, nullable=False),
        sa.Column("time_at", instant),
        sa.Column("sources", sa.JSON(), nullable=False),
        sa.Column("action", ascii_type(12), nullable=False),
        sa.Column("time_kind", ascii_type(12), nullable=False),
        sa.Column("timezone_name", ascii_type(64), nullable=False),
        sa.Column("timezone_source", ascii_type(12), nullable=False),
        sa.Column("starts_at", instant, nullable=False),
        sa.Column("expires_at", instant),
        sa.Column("applied", sa.Boolean(), nullable=False),
        sa.Column("outcome", ascii_type(24), nullable=False),
        sa.Column("checked_at", instant, nullable=False),
        sa.ForeignKeyConstraint(["user_id", "action_id"], ["conversation_log.user_id", "conversation_log.id"],
                                name="fk_listening_action"),
        sa.ForeignKeyConstraint(["user_id", "time_id"], ["conversation_log.user_id", "conversation_log.id"],
                                name="fk_listening_time"),
        sa.UniqueConstraint("user_id", "basis", name="uq_listening_basis"),
        sa.CheckConstraint("action IN ('disable','restore')", name="ck_listening_action"),
        sa.CheckConstraint("time_kind IN ('duration','until','default','none')", name="ck_listening_kind"),
    )
    op.create_index("ix_listening_current", "chat_voice_listening", ["user_id", "applied", "id"])


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT 1 FROM chat_voice_listening LIMIT 1")):
        raise RuntimeError("仍有收听决定或去重记录，不能降级")
    op.drop_table("chat_voice_listening")
