"""星语管理动作的可查询回执。"""
from alembic import op
import sqlalchemy as sa

revision = "v10o_star_admin_receipt_001"
down_revision = "v10n_star_activity_001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("star_admin_receipt", sa.Column("operation_id", sa.String(64),
                    sa.ForeignKey("star_operation.id"), primary_key=True),
                    sa.Column("result", sa.JSON(), nullable=False), mysql_engine="InnoDB",
                    mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin")


def downgrade():
    op.drop_table("star_admin_receipt")
