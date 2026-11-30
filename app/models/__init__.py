"""SQLAlchemy models.

Importing this package registers all tables on ``Base.metadata`` so Alembic
autogenerate and tests can see them.
"""

from app.models.contact import Contact
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.webhook_event import WebhookEvent

__all__ = ["Contact", "Conversation", "Message", "WebhookEvent"]
