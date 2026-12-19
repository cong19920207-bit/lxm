"""聊天语音正式资源，保留旧文字消息及原有时间线。"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "v11b_chat_voice_001"
down_revision = "v11a_entry_seed_001"
branch_labels = depends_on = None


def _ascii(size):
    return sa.String(size).with_variant(mysql.VARCHAR(size, charset="ascii", collation="ascii_bin"), "mysql")


def upgrade():
    # 历史库可能使用与新表不同的字符集，外键的角色列需与原列一致。
    role = sa.String(20)
    if op.get_bind().dialect.name == "mysql":
        charset, collation = op.get_bind().execute(sa.text(
            "SELECT CHARACTER_SET_NAME, COLLATION_NAME FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='conversation_log' AND COLUMN_NAME='role'"
        )).one()
        role = mysql.VARCHAR(20, charset=charset, collation=collation)
    with op.batch_alter_table("conversation_log") as batch:
        batch.add_column(sa.Column("message_type", _ascii(8), nullable=False, server_default="text"))
        batch.create_check_constraint("ck_conversation_message_type", "message_type IN ('text','voice')")
        batch.create_index("uq_conversation_voice_owner", ["user_id", "id", "role", "message_type"], unique=True)
    instant = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql")
    op.create_table(
        "chat_voice_message",
        sa.Column("audio_id", sa.String(36).with_variant(
            mysql.CHAR(36, charset="ascii", collation="ascii_bin"), "mysql"), primary_key=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("conversation_id", sa.Integer(), nullable=False),
        sa.Column("role", role, nullable=False),
        sa.Column("message_type", _ascii(8), nullable=False, server_default="voice"),
        sa.Column("object_key", _ascii(192), nullable=False),
        sa.Column("format", _ascii(8), nullable=False, server_default="mp3"),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("sha256", _ascii(64), nullable=False),
        sa.Column("availability", _ascii(12), nullable=False, server_default="available"),
        sa.Column("cleanup_status", _ascii(12), nullable=False, server_default="none"),
        sa.Column("heard_at", instant),
        sa.Column("source", _ascii(96), nullable=False),
        sa.Column("voice_version", sa.String(128)),
        sa.Column("created_at", instant, nullable=False),
        sa.UniqueConstraint("conversation_id", name="uq_chat_voice_conversation"),
        sa.UniqueConstraint("object_key", name="uq_chat_voice_object"),
        sa.ForeignKeyConstraint(["user_id", "conversation_id", "role", "message_type"],
                                ["conversation_log.user_id", "conversation_log.id",
                                 "conversation_log.role", "conversation_log.message_type"],
                                name="fk_chat_voice_owner"),
        sa.CheckConstraint("message_type = 'voice'", name="ck_chat_voice_type"),
        sa.CheckConstraint("format = 'mp3' AND byte_size > 0 AND duration_ms > 0 AND length(sha256) = 64",
                           name="ck_chat_voice_media"),
        sa.CheckConstraint("(role = 'user' AND heard_at IS NULL AND voice_version IS NULL) "
                           "OR (role = 'assistant' AND voice_version IS NOT NULL)", name="ck_chat_voice_role"),
        sa.CheckConstraint("(availability = 'available' AND cleanup_status = 'none') OR "
                           "(availability = 'revoked' AND cleanup_status IN ('pending','failed','deleted'))",
                           name="ck_chat_voice_state"),
    )
    op.create_index("ix_chat_voice_cleanup", "chat_voice_message", ["cleanup_status", "created_at"])


def downgrade():
    conn = op.get_bind()
    if (conn.scalar(sa.text("SELECT 1 FROM chat_voice_message LIMIT 1"))
            or conn.scalar(sa.text("SELECT 1 FROM conversation_log WHERE message_type='voice' LIMIT 1"))):
        raise RuntimeError("仍有语音消息或音频引用，请只关闭新增并保留历史读取和清理")
    op.drop_table("chat_voice_message")
    with op.batch_alter_table("conversation_log") as batch:
        batch.drop_index("uq_conversation_voice_owner")
        batch.drop_constraint("ck_conversation_message_type", type_="check")
        batch.drop_column("message_type")
