"""SQLAlchemy models.

Importing this package registers all tables on ``Base.metadata`` so Alembic
autogenerate and tests can see them.
"""

from app.models.agent_search_session import AgentSearchSession
from app.models.contact import Contact
from app.models.conversation import Conversation
from app.models.handoff import Handoff
from app.models.knowledge import KnowledgeChunk, KnowledgeDocument
from app.models.lead import Lead
from app.models.lead_slot import LeadSlot
from app.models.message import Message
from app.models.webhook_event import WebhookEvent

__all__ = [
    "AgentSearchSession",
    "Contact",
    "Conversation",
    "Handoff",
    "KnowledgeChunk",
    "KnowledgeDocument",
    "Lead",
    "LeadSlot",
    "Message",
    "WebhookEvent",
]
