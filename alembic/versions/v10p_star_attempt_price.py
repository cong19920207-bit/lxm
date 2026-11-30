"""保留实际请求当时可核实的计价口径。"""
from alembic import op
import sqlalchemy as sa

revision="v10p_star_attempt_price_001"
down_revision="v10o_star_admin_receipt_001"
branch_labels=None
depends_on=None


def upgrade():
    op.add_column("star_task_attempt",sa.Column("price_receipt",sa.JSON(none_as_null=True),nullable=True))


def downgrade():
    op.drop_column("star_task_attempt","price_receipt")
