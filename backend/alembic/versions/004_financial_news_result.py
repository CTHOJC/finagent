"""Day 5: persist the LangGraph Financial / News Agent results on
agent_task (PRD V1.1 section 8.3, Day 5 acceptance "并行三路可运
行，不可用时明确标记 unavailable").

Adds the nullable ``financial_result_json`` and
``news_result_json`` JSON columns; existing rows keep NULL until
those steps run. MySQL-compatible and runnable on SQLite, which
the test suite uses.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "004_financial_news_result"
down_revision: Union[str, Sequence[str], None] = "003_market_result"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "agent_task", sa.Column("financial_result_json", sa.JSON(), nullable=True)
    )
    op.add_column(
        "agent_task", sa.Column("news_result_json", sa.JSON(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("agent_task", "news_result_json")
    op.drop_column("agent_task", "financial_result_json")
