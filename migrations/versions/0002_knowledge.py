"""M3 知识表；降级删除所有知识原文与元数据，不清理 Milvus 派生向量。"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE knowledge_bases (
            id UUID PRIMARY KEY,
            name VARCHAR(200) NOT NULL CHECK (length(trim(name)) > 0),
            embedding_identity JSONB NOT NULL CHECK (jsonb_typeof(embedding_identity) = 'object'),
            embedding_dimension INTEGER NOT NULL CHECK (embedding_dimension > 0),
            chunking_config JSONB NOT NULL CHECK (jsonb_typeof(chunking_config) = 'object'),
            index_config JSONB NOT NULL CHECK (jsonb_typeof(index_config) = 'object'),
            index_version INTEGER NOT NULL CHECK (index_version > 0),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE TABLE documents (
            id UUID PRIMARY KEY,
            knowledge_base_id UUID NOT NULL REFERENCES knowledge_bases(id),
            title VARCHAR(200) NOT NULL CHECK (length(trim(title)) > 0),
            source VARCHAR(200) NOT NULL,
            content TEXT NOT NULL CHECK (length(trim(content)) > 0),
            status TEXT NOT NULL CHECK (status IN
                ('indexing', 'ready', 'failed', 'deleting', 'delete_failed', 'deleted')),
            index_version INTEGER NOT NULL CHECK (index_version > 0),
            error_code TEXT,
            error_message TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.create_index("ix_documents_knowledge_base_id", "documents", ["knowledge_base_id"])
    op.execute("""
        CREATE TABLE chunks (
            id UUID PRIMARY KEY,
            document_id UUID NOT NULL REFERENCES documents(id),
            chunk_index INTEGER NOT NULL CHECK (chunk_index >= 0),
            content TEXT NOT NULL CHECK (length(content) > 0),
            index_version INTEGER NOT NULL CHECK (index_version > 0),
            UNIQUE (document_id, chunk_index)
        )
    """)


def downgrade() -> None:
    op.drop_table("chunks")
    op.drop_table("documents")
    op.drop_table("knowledge_bases")
