"""按正式语音记录首次主动展开。首次实际播放沿用 heard_at。"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "v11j_chat_view_001"
down_revision = "v11i_chat_delivery_001"
branch_labels = depends_on = None


def upgrade():
    instant = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql")
    op.add_column("chat_voice_message", sa.Column("transcript_viewed_at", instant, nullable=True))


def downgrade():
    if op.get_bind().scalar(sa.text(
            "SELECT 1 FROM chat_voice_message WHERE transcript_viewed_at IS NOT NULL LIMIT 1")):
        raise RuntimeError("已有主动查看记录，请保留历史")
    op.drop_column("chat_voice_message", "transcript_viewed_at")
