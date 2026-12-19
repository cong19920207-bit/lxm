"""记录本代的播放能力声明。旧客户端无声明时不开放。"""
from alembic import op
import sqlalchemy as sa

revision = "v11h_chat_playback_001"
down_revision = "v11g_chat_origin_001"
branch_labels = depends_on = None


def upgrade():
    op.add_column("chat_group_attempt", sa.Column("playback", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("chat_group_attempt", "playback")
