"""Placeholder migration (Day 1 skeleton).

No tables are created yet. The first real migration (stock_basic,
agent_task, analysis_report, tool_call_log, agent_execution,
admin_user per PRD V1.1 section 11.2) lands with the Day 3 models.
This file only proves the Alembic wiring compiles and is discoverable.
"""

from typing import Sequence, Union

revision: str = "001_placeholder"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
