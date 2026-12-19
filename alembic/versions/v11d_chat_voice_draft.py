"""聊天语音单次上传、临时草稿和清理定位。"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "v11d_chat_draft_001"
down_revision = "v11c_chat_listening_001"
branch_labels = depends_on = None


def upgrade():
    def a(size):
        return sa.String(size).with_variant(mysql.VARCHAR(size, charset="ascii", collation="ascii_bin"), "mysql")

    uid = sa.String(36).with_variant(mysql.CHAR(36, charset="ascii", collation="ascii_bin"), "mysql")
    instant = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql")
    digest = sa.LargeBinary(32).with_variant(mysql.BINARY(32), "mysql")
    op.create_table(
        "chat_voice_draft",
        sa.Column("draft_id", uid, primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("request_id", sa.LargeBinary(256).with_variant(mysql.VARBINARY(256),"mysql"), nullable=False),
        sa.Column("terminal", a(24), nullable=False),
        sa.Column("environment", a(40), nullable=False),
        sa.Column("asr_ref", a(16), nullable=False),
        sa.Column("asr_revision", digest, nullable=False),
        sa.Column("config_version", sa.Integer, nullable=False),
        sa.Column("ticket_hash", digest),
        sa.Column("ticket_expires_at", instant, nullable=False),
        sa.Column("created_at", instant, nullable=False),
        sa.Column("expires_at", instant, nullable=False),
        sa.Column("state", a(16), nullable=False),
        sa.Column("samples", sa.Integer, nullable=False),
        sa.Column("pcm_hash", digest),
        sa.Column("transcript", sa.Text),
        sa.Column("cues", sa.JSON),
        sa.Column("audio_id", uid, unique=True),
        sa.Column("object_key", a(192)),
        sa.Column("sha256", a(64)),
        sa.Column("byte_size", sa.Integer),
        sa.Column("bound_message_id", sa.Integer, unique=True),
        sa.Column("usage", sa.JSON),
        sa.Column("cleanup_due", instant),
        sa.CheckConstraint("state IN ('receiving','recognizing','retryable','ready','rerecord','cancelled','expired','bound')",
                           name="ck_voice_draft_state"),
    )
    op.create_index("ix_voice_draft_owner", "chat_voice_draft", ["user_id","created_at"])
    op.create_index("ix_voice_draft_expiry", "chat_voice_draft", ["state","expires_at"])


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT 1 FROM chat_voice_draft LIMIT 1")):
        raise RuntimeError("仍有草稿或待清理记录")
    op.drop_table("chat_voice_draft")
