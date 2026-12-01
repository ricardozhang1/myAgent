"""审批快照 SQL；状态决策和事务由会话 Service 管理。"""

from uuid import UUID

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from app.models.approval import Approval

FIELDS = (
    "a.id, a.turn_id, a.interrupt_id, a.tool_call_id, a.action, a.execution_context, "
    "a.document_id, a.status, a.expires_at, a.decided_by"
)


class ApprovalRepo:
    async def create(self, conn: AsyncConnection, approval: Approval) -> None:
        await conn.execute(
            "INSERT INTO knowledge_approvals (id,turn_id,interrupt_id,tool_call_id,action,"
            "execution_context,document_id,expires_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                approval.id,
                approval.turn_id,
                approval.interrupt_id,
                approval.tool_call_id,
                Jsonb(approval.action),
                Jsonb(approval.execution_context),
                approval.document_id,
                approval.expires_at,
            ),
        )

    async def get(
        self, conn: AsyncConnection, session_id: UUID, id: UUID | None = None
    ) -> Approval | None:
        query = (
            f"SELECT {FIELDS} FROM knowledge_approvals a JOIN turns t ON t.id = a.turn_id "
            "WHERE t.session_id = %s"
        )
        values = (session_id,)
        if id is not None:
            query += " AND a.id = %s"
            values += (id,)
        query += " ORDER BY a.created_at DESC LIMIT 1"
        row = await (await conn.execute(query, values)).fetchone()
        return Approval(**row) if row else None

    async def decide(
        self, conn: AsyncConnection, id: UUID, status: str, owner_id: UUID | None
    ) -> bool:
        cursor = await conn.execute(
            "UPDATE knowledge_approvals SET status=%s, decided_by=%s, decided_at=now() "
            "WHERE id=%s AND status='pending'",
            (status, owner_id, id),
        )
        return cursor.rowcount == 1
