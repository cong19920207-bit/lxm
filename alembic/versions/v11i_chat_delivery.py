"""记录每个有效代的语音选择、审查和交付许可。"""
from alembic import op
import sqlalchemy as sa

revision = "v11i_chat_delivery_001"
down_revision = "v11h_chat_playback_001"
branch_labels = depends_on = None


def upgrade():
    op.add_column("chat_group_attempt", sa.Column("delivery", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("chat_group_attempt", "delivery")
