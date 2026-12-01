"""M6.2 知识入库审批。降级丢弃审批记录，暂停轮次转为失败。"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE sessions DROP CONSTRAINT sessions_status_check")
    op.execute(
        "ALTER TABLE sessions ADD CONSTRAINT sessions_status_check "
        "CHECK (status IN ('active','needs_recovery','awaiting_approval'))"
    )
    op.execute("ALTER TABLE turns DROP CONSTRAINT turns_status_check")
    op.execute(
        "ALTER TABLE turns ADD CONSTRAINT turns_status_check "
        "CHECK (status IN ('running','awaiting_approval','completed','failed'))"
    )
    op.execute("ALTER TABLE turns DROP CONSTRAINT turns_check")
    op.execute("""ALTER TABLE turns ADD CONSTRAINT turns_check CHECK (
        (status IN ('running','awaiting_approval') AND finished_at IS NULL
            AND answer IS NULL AND error_code IS NULL)
        OR (status = 'completed' AND finished_at IS NOT NULL AND answer IS NOT NULL
            AND error_code IS NULL)
        OR (status = 'failed' AND finished_at IS NOT NULL AND answer IS NULL
            AND error_code IS NOT NULL))""")
    op.execute("""CREATE TABLE knowledge_approvals (
        id UUID PRIMARY KEY,
        turn_id UUID NOT NULL UNIQUE REFERENCES turns(id),
        interrupt_id TEXT NOT NULL,
        tool_call_id TEXT NOT NULL,
        action JSONB NOT NULL CHECK (jsonb_typeof(action) = 'object'),
        execution_context JSONB NOT NULL CHECK (jsonb_typeof(execution_context) = 'object'),
        document_id UUID NOT NULL UNIQUE,
        status TEXT NOT NULL DEFAULT 'pending'
            CHECK (status IN ('pending','approved','rejected','expired')),
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        expires_at TIMESTAMPTZ NOT NULL,
        decided_at TIMESTAMPTZ,
        decided_by UUID,
        CHECK (expires_at > created_at),
        CHECK ((status = 'pending' AND decided_at IS NULL AND decided_by IS NULL)
            OR (status IN ('approved','rejected')
                AND decided_at IS NOT NULL AND decided_by IS NOT NULL)
            OR (status = 'expired' AND decided_at IS NOT NULL AND decided_by IS NULL))
    )""")


def downgrade() -> None:
    op.drop_table("knowledge_approvals")
    op.execute("UPDATE sessions SET status = 'needs_recovery' WHERE status = 'awaiting_approval'")
    op.execute(
        "UPDATE turns SET status = 'failed', error_code = 'approval_schema_downgraded', "
        "finished_at = now() WHERE status = 'awaiting_approval'"
    )
    op.execute("ALTER TABLE sessions DROP CONSTRAINT sessions_status_check")
    op.execute(
        "ALTER TABLE sessions ADD CONSTRAINT sessions_status_check "
        "CHECK (status IN ('active','needs_recovery'))"
    )
    op.execute("ALTER TABLE turns DROP CONSTRAINT turns_status_check")
    op.execute(
        "ALTER TABLE turns ADD CONSTRAINT turns_status_check "
        "CHECK (status IN ('running','completed','failed'))"
    )
    op.execute("ALTER TABLE turns DROP CONSTRAINT turns_check")
    op.execute("""ALTER TABLE turns ADD CONSTRAINT turns_check CHECK (
        (status = 'running' AND finished_at IS NULL AND answer IS NULL AND error_code IS NULL)
        OR (status = 'completed' AND finished_at IS NOT NULL AND answer IS NOT NULL
            AND error_code IS NULL)
        OR (status = 'failed' AND finished_at IS NOT NULL AND answer IS NULL
            AND error_code IS NOT NULL))""")
