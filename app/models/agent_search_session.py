"""Last search criteria per Telegram agent."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import UUIDPrimaryKeyMixin


class AgentSearchSession(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "agent_search_sessions"

    chat_id: Mapped[str] = mapped_column(
        String(64), unique=True, index=True, nullable=False
    )
    criteria: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    last_results: Mapped[list[dict] | None] = mapped_column(JSONB, nullable=True)
    last_shown: Mapped[int] = mapped_column(
        nullable=False, default=0, server_default="0"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
