"""首发窗口和语音去重依据。"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "v11e_chat_intent_001"
down_revision = "v11d_chat_draft_001"
branch_labels = depends_on = None


def upgrade():
    uid = sa.String(36).with_variant(mysql.CHAR(36, charset="ascii", collation="ascii_bin"), "mysql")
    instant = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql")
    digest = sa.String(64).with_variant(mysql.VARCHAR(64, charset="ascii", collation="ascii_bin"), "mysql")
    op.create_table(
        "chat_send_intent",
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("request_id", sa.LargeBinary(256).with_variant(mysql.VARBINARY(256),"mysql"), primary_key=True),
        sa.Column("draft_id", uid, unique=True),
        sa.Column("audio_digest", digest),
        sa.Column("prepared_at", instant),
        sa.Column("window_until", instant),
        sa.Column("expires_at", instant, nullable=False),
        sa.Column("accepted_generation_id", uid),
        sa.Column("conversation_id", sa.Integer),
        sa.Column("abandoned_at", instant),
        sa.CheckConstraint("(accepted_generation_id IS NULL) = (conversation_id IS NULL)", name="ck_send_ref"),
        sa.CheckConstraint("accepted_generation_id IS NULL OR abandoned_at IS NULL", name="ck_send_outcome"),
        sa.CheckConstraint("draft_id IS NULL OR accepted_generation_id IS NULL OR audio_digest IS NOT NULL",
                           name="ck_send_audio"),
    )


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT 1 FROM chat_send_intent LIMIT 1")):
        raise RuntimeError("仍有首发身份或受理判定")
    op.drop_table("chat_send_intent")
