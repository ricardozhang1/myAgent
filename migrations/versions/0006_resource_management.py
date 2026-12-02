"""M7 资源管理。降级撤销名称/删除标记，已删除资源会重新可见，不能用于生产恢复。"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE sessions ADD COLUMN name VARCHAR(200) NOT NULL DEFAULT ''")
    op.execute("ALTER TABLE sessions DROP CONSTRAINT sessions_status_check")
    op.execute(
        "ALTER TABLE sessions ADD CONSTRAINT sessions_status_check CHECK (status IN "
        "('active','needs_recovery','awaiting_approval','deleted'))"
    )
    op.execute(
        "ALTER TABLE knowledge_bases ADD COLUMN status TEXT NOT NULL DEFAULT "
        "'active' CHECK (status IN ('active','deleting','delete_failed','deleted'))"
    )
    op.create_index("ix_sessions_owner_created", "sessions", ["owner_id", "created_at", "id"])
    op.create_index(
        "ix_knowledge_bases_owner_created", "knowledge_bases", ["owner_id", "created_at", "id"]
    )


def downgrade() -> None:
    op.drop_index("ix_knowledge_bases_owner_created")
    op.drop_index("ix_sessions_owner_created")
    op.execute("ALTER TABLE knowledge_bases DROP COLUMN status")
    op.execute("UPDATE sessions SET status='needs_recovery' WHERE status='deleted'")
    op.execute("ALTER TABLE sessions DROP CONSTRAINT sessions_status_check")
    op.execute(
        "ALTER TABLE sessions ADD CONSTRAINT sessions_status_check CHECK (status IN "
        "('active','needs_recovery','awaiting_approval'))"
    )
    op.execute("ALTER TABLE sessions DROP COLUMN name")
