"""每日星语的私有记录、资格占用与心愿历史计数。"""

from alembic import op
import sqlalchemy as sa


revision = "v10h_star_private_001"
down_revision = "v10g_chat_unread_001"
branch_labels = None
depends_on = None

TABLES = (
    "star_account_sign", "star_personal_message", "star_tarot_draw",
    "star_tarot_day_use", "star_wish", "star_wish_day_actor", "star_wish_day_count",
)


def upgrade():
    existing = set() if op.get_context().as_sql else set(sa.inspect(op.get_bind()).get_table_names())

    def create(name, *fields):
        # MySQL 的 DDL 会自行提交，重试只补尚未创建的整表。
        if name not in existing:
            op.create_table(name, *fields, mysql_engine="InnoDB", mysql_charset="utf8mb4",
                            mysql_collate="utf8mb4_bin")

    def owner():
        return sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"),
                         nullable=False, autoincrement=False)

    def day():
        return sa.Column("business_date", sa.Date(), nullable=False)

    create("star_account_sign", owner(),
           sa.Column("sign", sa.String(16), nullable=False),
           sa.Column("updated_at", sa.DateTime(), nullable=False), sa.PrimaryKeyConstraint("user_id"))
    create("star_personal_message", owner(), day(),
           sa.Column("status", sa.String(24), nullable=False), sa.Column("body", sa.Text()),
           sa.Column("model_version", sa.String(128)), sa.Column("prompt_version", sa.String(64)),
           sa.Column("elapsed_ms", sa.Integer()), sa.Column("input_tokens", sa.Integer()),
           sa.Column("output_tokens", sa.Integer()), sa.Column("attempt_id", sa.String(64)),
           sa.PrimaryKeyConstraint("user_id", "business_date"))
    create("star_tarot_draw", owner(), day(),
           sa.Column("request_id", sa.String(64), nullable=False),
           sa.Column("card_id", sa.String(64), nullable=False),
           sa.Column("direction", sa.String(8), nullable=False),
           sa.Column("meaning_snapshot", sa.JSON(), nullable=False),
           sa.Column("deck_version", sa.String(64), nullable=False),
           sa.Column("asset_version", sa.String(64), nullable=False),
           sa.Column("created_at", sa.DateTime(), nullable=False),
           sa.PrimaryKeyConstraint("user_id", "business_date"),
           sa.UniqueConstraint("user_id", "request_id", name="uq_star_draw_request"),
           sa.CheckConstraint("direction IN ('upright','reversed')", name="ck_star_draw_direction"))
    create("star_tarot_day_use", day(), owner(), sa.PrimaryKeyConstraint("business_date", "user_id"))
    create("star_wish",
           sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True), owner(),
           sa.Column("request_id", sa.String(64), nullable=False),
           sa.Column("body", sa.Text(), nullable=False), sa.Column("category", sa.String(16)),
           sa.Column("expected_date", sa.Date()),
           sa.Column("status", sa.String(12), nullable=False, server_default="pending"),
           sa.Column("archived", sa.Boolean(), nullable=False, server_default="0"),
           sa.Column("created_at", sa.DateTime(), nullable=False),
           sa.Column("updated_at", sa.DateTime(), nullable=False), sa.Column("realized_at", sa.DateTime()),
           sa.Column("reflection", sa.Text()),
           sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
           sa.UniqueConstraint("user_id", "request_id", name="uq_star_wish_request"),
           sa.CheckConstraint("status IN ('pending','realized')", name="ck_star_wish_status"))
    create("star_wish_day_actor", day(), sa.Column("event_type", sa.String(16), nullable=False), owner(),
           sa.PrimaryKeyConstraint("business_date", "event_type", "user_id"))
    create("star_wish_day_count", day(), sa.Column("event_type", sa.String(16), nullable=False),
           sa.Column("event_count", sa.BigInteger(), nullable=False, server_default="0"),
           sa.Column("participant_count", sa.BigInteger(), nullable=False, server_default="0"),
           sa.PrimaryKeyConstraint("business_date", "event_type"))


def downgrade():
    existing = None if op.get_context().as_sql else set(sa.inspect(op.get_bind()).get_table_names())
    for name in reversed(TABLES):
        if existing is None or name in existing:
            op.drop_table(name)
