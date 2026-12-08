"""Track how many agent results were already shown.

Revision ID: 0005_agent_last_shown
Revises: 0004_agent_last_results
Create Date: 2026-12-08

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_agent_last_shown"
down_revision: str | None = "0004_agent_last_results"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "agent_search_sessions",
        sa.Column(
            "last_shown",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("agent_search_sessions", "last_shown")
