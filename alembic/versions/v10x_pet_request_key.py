"""Keep trailing spaces significant in pet interaction lookups and the unique index."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "v10x_pet_request_key_001"
down_revision = "v10w_feed_image_001"
branch_labels = depends_on = None


def _change_collation(collation):
    op.alter_column(
        "pet_interaction", "request_key",
        type_=mysql.VARCHAR(96, charset="utf8mb4", collation=collation),
        existing_type=sa.String(96), existing_nullable=False,
    )


def upgrade():
    if op.get_bind().dialect.name == "mysql":
        _change_collation("utf8mb4_0900_bin")


def downgrade():
    conn = op.get_bind()
    if conn.dialect.name != "mysql":
        return
    # Never merge or delete previously accepted actions during rollback.
    conflict = conn.scalar(sa.text(
        "SELECT 1 FROM pet_interaction "
        "GROUP BY pet_id, request_key COLLATE utf8mb4_bin HAVING COUNT(*) > 1 LIMIT 1"
    ))
    if conflict:
        raise RuntimeError("pet_interaction.request_key conflicts under utf8mb4_bin, downgrade refused")
    _change_collation("utf8mb4_bin")
