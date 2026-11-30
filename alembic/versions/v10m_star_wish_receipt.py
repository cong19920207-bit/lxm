"""心愿操作的最小幂等回执，同账号清理时移除。"""
from alembic import op
import sqlalchemy as sa

revision = "v10m_star_wish_receipt_001"
down_revision = "v10l_star_fence_001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("star_wish_receipt",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("generation", sa.Integer(), primary_key=True),
        sa.Column("request_id", sa.String(64), primary_key=True),
        sa.Column("action", sa.String(16), nullable=False), sa.Column("wish_id", sa.Integer(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(), nullable=False), sa.Column("business_date",sa.Date(),nullable=False),
        sa.Column("counted",sa.Boolean(),nullable=False,server_default="0"),
        mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin")


def downgrade():
    op.drop_table("star_wish_receipt")
