"""WhatsApp contact."""

from __future__ import annotations

from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin


class Contact(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "contacts"

    wa_id: Mapped[str] = mapped_column(
        String(64), unique=True, index=True, nullable=False
    )
    profile_name: Mapped[str | None] = mapped_column(String(255))
