"""Agent search session table.

Revision ID: 0003_agent_search
Revises: 0002_qualification_kb
Create Date: 2026-12-01

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_agent_search"
down_revision: str | None = "0002_qualification_kb"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "agent_search_sessions",
        sa.Column(
            "id",
            sa.Uuid(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("chat_id", sa.String(length=64), nullable=False),
        sa.Column(
            "criteria",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("chat_id", name="uq_agent_search_sessions_chat_id"),
    )
    op.create_index(
        "ix_agent_search_sessions_chat_id",
        "agent_search_sessions",
        ["chat_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_agent_search_sessions_chat_id",
        table_name="agent_search_sessions",
    )
    op.drop_table("agent_search_sessions")
