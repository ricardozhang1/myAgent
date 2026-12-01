"""创建 M2 会话和轮次。降级会删除全部会话与公开结果，不删除官方 checkpoint。"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE sessions (
            id UUID PRIMARY KEY,
            thread_id TEXT NOT NULL UNIQUE,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'needs_recovery')),
            knowledge_base_ids UUID[] NOT NULL DEFAULT '{}',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE TABLE turns (
            id UUID PRIMARY KEY,
            session_id UUID NOT NULL REFERENCES sessions(id),
            turn_no INTEGER NOT NULL CHECK (turn_no > 0),
            status TEXT NOT NULL CHECK (status IN ('running', 'completed', 'failed')),
            user_content TEXT NOT NULL,
            answer TEXT,
            citations JSONB NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(citations) = 'array'),
            error_code TEXT,
            started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            finished_at TIMESTAMPTZ,
            UNIQUE(session_id, turn_no),
            CHECK (
                (status = 'running' AND finished_at IS NULL AND answer IS NULL
                    AND error_code IS NULL)
                OR (status = 'completed' AND finished_at IS NOT NULL AND answer IS NOT NULL
                    AND error_code IS NULL)
                OR (status = 'failed' AND finished_at IS NOT NULL AND answer IS NULL
                    AND error_code IS NOT NULL)
            )
        )
    """)


def downgrade() -> None:
    op.drop_table("turns")
    op.drop_table("sessions")
