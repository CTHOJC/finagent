"""Day 12: RAG restricted edition storage (PRD 6.1 / 8.5).

Adds the ``rag_document`` management table (uploaded
announcement / financial-report documents; chunk vectors live
in Qdrant, originals in local/MinIO storage) and
``agent_task.rag_result_json`` so the RAG Agent result persists
like the other agent results. MySQL-compatible and runnable on
SQLite, which the test suite uses.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "007_rag_documents"
down_revision: Union[str, Sequence[str], None] = "006_cost_statistics"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "rag_document",
        sa.Column("document_id", sa.String(36), primary_key=True),
        sa.Column("symbol", sa.String(20), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("filename", sa.String(300), nullable=False),
        sa.Column("source_label", sa.String(32), nullable=False),
        sa.Column("storage_backend", sa.String(16), nullable=False),
        sa.Column("storage_key", sa.String(500), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("chunk_count", sa.Integer(), nullable=True),
        sa.Column("embedding_model", sa.String(200), nullable=False),
        sa.Column("embedding_kind", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_rag_document_symbol", "rag_document", ["symbol"]
    )
    op.add_column(
        "agent_task", sa.Column("rag_result_json", sa.JSON(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("agent_task", "rag_result_json")
    op.drop_index("ix_rag_document_symbol", table_name="rag_document")
    op.drop_table("rag_document")
