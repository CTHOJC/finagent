"""Day 6: persist the assembled report (PRD V1.1 sections 9.2,
11.2, Day 6 acceptance "报告可查询").

Creates the ``analysis_report`` table (one report per task --
``task_id`` unique, so a worker re-delivery cannot create a
second report for the same task). ``content_json`` holds the
full report dict as the Report Agent assembled it; ``title`` /
``summary`` are columns for listing, ``review_json`` keeps the
deterministic + LLM review that produced it. MySQL-compatible
and runnable on SQLite, which the test suite uses.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "005_analysis_report"
down_revision: Union[str, Sequence[str], None] = "004_financial_news_result"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "analysis_report",
        sa.Column("report_id", sa.String(36), primary_key=True),
        sa.Column("task_id", sa.String(36), nullable=False, unique=True),
        sa.Column("symbol", sa.String(20), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("content_json", sa.JSON(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("warnings_json", sa.JSON(), nullable=True),
        sa.Column("review_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("analysis_report")
