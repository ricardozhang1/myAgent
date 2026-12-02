"""M6.6 长期记忆；降级删除记忆，历史/checkpoint/审批副本不变。"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE memories (
        id UUID PRIMARY KEY,
        owner_id UUID NOT NULL,
        content TEXT NOT NULL CHECK (char_length(content) BETWEEN 1 AND 1000),
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )""")
    op.execute("CREATE INDEX memories_owner_created ON memories(owner_id,created_at DESC,id DESC)")


def downgrade() -> None:
    op.drop_table("memories")
