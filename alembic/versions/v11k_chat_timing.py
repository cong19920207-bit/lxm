"""独立保存每次生成的观测数据，不改提交身份、生成状态或结果快照。"""
from alembic import op
import sqlalchemy as sa

revision = "v11k_chat_timing_001"
down_revision = "v11j_chat_view_001"
branch_labels = depends_on = None


def upgrade():
    op.add_column("chat_group_attempt", sa.Column("timing", sa.JSON(), nullable=True))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT 1 FROM chat_group_attempt WHERE timing IS NOT NULL LIMIT 1")):
        raise RuntimeError("已有计时记录，不能直接移除")
    op.drop_column("chat_group_attempt", "timing")
