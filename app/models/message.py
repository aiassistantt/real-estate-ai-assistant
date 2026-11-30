"""Inbound and outbound WhatsApp messages."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    String,
    Text,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import UUIDPrimaryKeyMixin


class Message(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint(
            "direction in ('inbound', 'outbound')",
            name="ck_messages_direction",
        ),
    )

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("conversations.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    direction: Mapped[str] = mapped_column(String(16), nullable=False)
    wa_message_id: Mapped[str | None] = mapped_column(
        String(128), unique=True
    )
    idempotency_key: Mapped[str | None] = mapped_column(
        String(255), unique=True
    )
    msg_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="text"
    )
    text: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="received"
    )
    error_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
