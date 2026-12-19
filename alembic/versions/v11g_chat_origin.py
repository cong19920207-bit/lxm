"""保存服务端核验的交互来源。旧记录缺少可验证的交互依据。"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "v11g_chat_origin_001"
down_revision = "v11f_chat_group_001"
branch_labels = depends_on = None


def upgrade():
    kind = sa.String(32).with_variant(mysql.VARCHAR(32, charset="ascii", collation="ascii_bin"), "mysql")
    op.add_column("chat_group_attempt", sa.Column("origin", kind, nullable=False, server_default="unverified"))


def downgrade():
    op.drop_column("chat_group_attempt", "origin")
