"""有效代映射到稳定原组。历史代不反推已不存在的重试资格。"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "v11f_chat_group_001"
down_revision = "v11e_chat_intent_001"
branch_labels = depends_on = None


def upgrade():
    def a(size):
        return sa.String(size).with_variant(mysql.VARCHAR(size, charset="ascii", collation="ascii_bin"), "mysql")
    uid = sa.String(36).with_variant(mysql.CHAR(36, charset="ascii", collation="ascii_bin"), "mysql")
    op.create_table("chat_group_attempt",
        sa.Column("generation_id", uid, primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("group_id", uid, nullable=False),
        sa.Column("anchor_sort_seq", sa.BigInteger().with_variant(mysql.BIGINT(unsigned=True),"mysql"), nullable=False),
        sa.Column("operation", a(8), nullable=False),
        sa.Column("channel", a(12), nullable=False),
        sa.Column("trigger_message_id", sa.Integer),
        sa.Column("previous_generation_id", uid),
        sa.Column("closed_by_generation_id", uid),
        sa.Column("requirement", sa.JSON),
        sa.CheckConstraint("operation IN ('send','resend','legacy')", name="ck_chat_attempt_op"))
    op.create_index("ix_chat_attempt_group","chat_group_attempt",["user_id","group_id"])
    op.create_index("ix_chat_attempt_message","chat_group_attempt",["user_id","trigger_message_id"])
    # 旧库仅迁移可由当前指针与正式输入同时证明的组。保留原最小序号及其额度。
    op.execute("""
        INSERT INTO chat_group_attempt (generation_id, user_id, group_id, anchor_sort_seq, operation, channel)
        SELECT u.current_generation_id, u.user_id, u.current_generation_id, MIN(c.sort_seq), 'legacy', 'unknown'
        FROM chat_user_state u JOIN chat_message_state s
          ON s.user_id=u.user_id AND s.effective_generation_id=u.current_generation_id
        JOIN conversation_log c ON c.id=s.conversation_id AND c.user_id=s.user_id
        WHERE c.role='user' AND c.sort_seq IS NOT NULL
        GROUP BY u.current_generation_id,u.user_id
    """)


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT 1 FROM chat_group_attempt WHERE operation <> 'legacy' LIMIT 1")):
        raise RuntimeError("已有请求组归属，拒绝丢失原组身份")
    op.drop_table("chat_group_attempt")
