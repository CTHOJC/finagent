"""Day 3: agent_task + agent_task_event (PRD V1.1 section 11.2).

First real migration. Types are MySQL-compatible (String / JSON /
DateTime with timezone) and also run on SQLite, which the test
suite uses in place of MySQL until Docker verification (Day 9).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "002_agent_task"
down_revision: Union[str, Sequence[str], None] = "001_placeholder"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "agent_task",
        sa.Column("task_id", sa.String(36), primary_key=True),
        sa.Column("symbol", sa.String(20), nullable=False),
        sa.Column("task_type", sa.String(32), nullable=False, server_default="comprehensive"),
        sa.Column("modules", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="PENDING"),
        sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("current_step", sa.String(64), nullable=True),
        sa.Column("steps", sa.JSON(), nullable=True),
        sa.Column("idempotency_key", sa.String(64), nullable=True, unique=True),
        sa.Column("celery_task_id", sa.String(64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "agent_task_event",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("task_id", sa.String(36), nullable=False),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("step", sa.String(64), nullable=True),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["task_id"], ["agent_task.task_id"]),
    )
    op.create_index("ix_agent_task_event_task_id", "agent_task_event", ["task_id"])


def downgrade() -> None:
    op.drop_index("ix_agent_task_event_task_id", table_name="agent_task_event")
    op.drop_table("agent_task_event")
    op.drop_table("agent_task")
