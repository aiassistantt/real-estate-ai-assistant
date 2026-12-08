"""Store the last agent result set for photo requests.

Revision ID: 0004_agent_last_results
Revises: 0003_agent_search
Create Date: 2026-12-03

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_agent_last_results"
down_revision: str | None = "0003_agent_search"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "agent_search_sessions",
        sa.Column(
            "last_results",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("agent_search_sessions", "last_results")
