"""账号星语写入与整组清理共享代次。"""
from alembic import op
import sqlalchemy as sa

revision = "v10l_star_fence_001"
down_revision = "v10k_star_attempt_usage_001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("star_account_fence",
                    sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, autoincrement=False),
                    sa.Column("generation", sa.Integer(), server_default="0", nullable=False),
                    mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin")


def downgrade():
    op.drop_table("star_account_fence")
