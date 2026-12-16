"""Day 4: persist the LangGraph Market Agent result on agent_task
(PRD V1.1 section 8.3, Day 4 acceptance "Market 结果可持久化").

Adds the nullable ``market_result_json`` JSON column; existing
rows keep NULL until their market step runs. MySQL-compatible
and runnable on SQLite, which the test suite uses.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "003_market_result"
down_revision: Union[str, Sequence[str], None] = "002_agent_task"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "agent_task", sa.Column("market_result_json", sa.JSON(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("agent_task", "market_result_json")
