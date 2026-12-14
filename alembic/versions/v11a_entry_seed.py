"""First release. Frozen system UUIDs also identify the corresponding H5 fallback pairs."""
from alembic import op
import sqlalchemy as sa

revision = "v11a_entry_seed_001"
down_revision = "v10z_entry_copy_001"
branch_labels = depends_on = None

GROUPS = (
    ("3e927091-688a-4f8e-bf29-d4a734a4bb27", "又是雨点？", "哦，是你敲的呀。"),
    ("3dd0a044-d7f6-488f-99e4-8023af116c56", "你好。", "你好呀！"),
    ("fa1d0a88-59b4-4ed5-af37-19d9c9370314", "我在思考。", "好吧，在发呆。"),
    ("6bdbc875-7b3f-4572-ae27-f6bea51ceaf5", "请说暗号。", "刚才那一敲就算啦。"),
    ("979b7ca8-89a6-4e16-96d0-d56ddd702967", "想坐哪儿？", "窗边还有个空位。"),
    ("aa6d3499-afc4-4382-846c-5e6dc7b83de8", "有个小问题。", "云会恐高吗？"),
    ("a54d80eb-3ab3-4dbd-9708-92a15e17189a", "你在吗？", "啊，问晚了。"),
    ("21d711d0-e03f-41de-ae64-ec6640b04c71", "欢迎光临。", "哎，我又没开店。"),
    ("7b8e6e21-9513-4f1d-a38b-51b547ff2676", "未来有多远？", "大概就隔一块屏幕。"),
    ("95c51341-5230-464b-8f52-5b9e416de260", "想好开场白了。", "……刚才还记得。"),
    ("56f852b7-8fab-48ee-b6cc-6dceb76ab8a5", "我这边在下雨。", "你那边呢？"),
    ("6f28d37d-5273-48da-ab7a-f496a512ca94", "聊点什么呢？", "先坐会儿也行。"),
)


def upgrade():
    # The migration version marks initialization. Never infer it from the visible count.
    for uid, first, second in GROUPS:
        op.execute(sa.text("""
            INSERT INTO entry_copy_group (id, first_text, second_text, enabled, deleted)
            SELECT :uid, :first, :second, 1, 0
            WHERE NOT EXISTS (SELECT 1 FROM entry_copy_group WHERE id = :uid)
        """).bindparams(uid=uid, first=first, second=second))


def downgrade():
    # Preserve edits, withdrawals and operator-created rows when rolling back only the seed.
    for uid, first, second in GROUPS:
        op.execute(sa.text("""
            DELETE FROM entry_copy_group
            WHERE id = :uid AND first_text = :first AND second_text = :second
              AND enabled = 1 AND deleted = 0
        """).bindparams(uid=uid, first=first, second=second))
