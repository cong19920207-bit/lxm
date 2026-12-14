"""Entry copy pairs. Installation and first import are separate revisions."""
from alembic import op
import sqlalchemy as sa

revision = "v10z_entry_copy_001"
down_revision = "v10y_star_wish_rate_001"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "entry_copy_group",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("first_text", sa.String(8), nullable=False),
        sa.Column("second_text", sa.String(10), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("deleted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.CheckConstraint("length(trim(first_text)) > 0", name="ck_entry_first_nonempty"),
        sa.CheckConstraint("length(trim(second_text)) > 0", name="ck_entry_second_nonempty"),
        sa.CheckConstraint("NOT (deleted AND enabled)", name="ck_entry_deleted_disabled"),
        mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin",
    )


def downgrade():
    op.drop_table("entry_copy_group")
