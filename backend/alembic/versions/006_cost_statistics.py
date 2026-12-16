"""Day 7: persist per-task LLM cost on ``agent_task`` (PRD V1.1
Day 7 acceptance "单任务成本可量").

Adds the token counts and dollar cost the Worker persists from
the graph state's finalized ``token_usage`` / ``cost_usd``
(see ``app/agents/pricing.py`` for the price table and the
honest limitations: cache-miss rates, unknown model -> cost
NULL, never an invented price). All columns nullable -- tasks
that ran before Day 7 simply have no cost recorded. MySQL-
compatible and runnable on SQLite, which the test suite uses.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "006_cost_statistics"
down_revision: Union[str, Sequence[str], None] = "005_analysis_report"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("agent_task", sa.Column("prompt_tokens", sa.Integer(), nullable=True))
    op.add_column(
        "agent_task", sa.Column("completion_tokens", sa.Integer(), nullable=True)
    )
    op.add_column("agent_task", sa.Column("total_tokens", sa.Integer(), nullable=True))
    op.add_column("agent_task", sa.Column("cost_usd", sa.Float(), nullable=True))
    op.add_column("agent_task", sa.Column("cost_basis", sa.String(256), nullable=True))
    op.add_column("agent_task", sa.Column("llm_models_json", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("agent_task", "llm_models_json")
    op.drop_column("agent_task", "cost_basis")
    op.drop_column("agent_task", "cost_usd")
    op.drop_column("agent_task", "total_tokens")
    op.drop_column("agent_task", "completion_tokens")
    op.drop_column("agent_task", "prompt_tokens")
