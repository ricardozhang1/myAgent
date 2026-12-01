"""M6 资源归属。旧数据保持未归属；降级移除全部归属信息。"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE sessions ADD COLUMN owner_id UUID")
    op.execute("ALTER TABLE knowledge_bases ADD COLUMN owner_id UUID")


def downgrade() -> None:
    op.drop_column("knowledge_bases", "owner_id")
    op.drop_column("sessions", "owner_id")
