"""保留星语每次实际请求的模型与服务商响应状态。"""
from alembic import op
import sqlalchemy as sa

revision = "v10k_star_attempt_usage_001"
down_revision = "v10j_star_defaults_001"
branch_labels = None
depends_on = None


def upgrade():
    existing = set() if op.get_context().as_sql else {
        c["name"] for c in sa.inspect(op.get_bind()).get_columns("star_task_attempt")}
    for name, kind in (("actual_model", sa.String(128)), ("provider_ok", sa.Boolean())):
        if name not in existing:
            op.add_column("star_task_attempt", sa.Column(name, kind, nullable=True))


def downgrade():
    op.drop_column("star_task_attempt", "provider_ok")
    op.drop_column("star_task_attempt", "actual_model")
