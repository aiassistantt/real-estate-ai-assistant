#!/usr/bin/env python3
"""List and resolve human handoffs.

Usage:
    python scripts/handoff_admin.py list
    python scripts/handoff_admin.py resume <conversation_id>
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from app.db.session import SessionLocal  # noqa: E402
from app.models import Contact, Conversation, Handoff, Lead  # noqa: E402


def list_handoffs() -> int:
    with SessionLocal() as session:
        rows = session.execute(
            select(Handoff, Conversation, Lead, Contact)
            .join(Conversation, Conversation.id == Handoff.conversation_id)
            .join(Contact, Contact.id == Conversation.contact_id)
            .outerjoin(Lead, Lead.id == Handoff.lead_id)
            .where(Handoff.status == "pending")
            .order_by(Handoff.created_at.desc())
        ).all()
        if not rows:
            print("no pending handoffs")
            return 0
        for handoff, conversation, lead, contact in rows:
            print(
                f"{conversation.id} | {contact.wa_id} | "
                f"{lead.temperature if lead else 'unknown'} "
                f"{lead.score if lead else 0} | {handoff.reason_code} | "
                f"{handoff.assigned_to or 'unassigned'} | {handoff.created_at}"
            )
    return 0


def resume(conversation_id: str) -> int:
    try:
        identifier = UUID(conversation_id)
    except ValueError:
        print("invalid conversation id")
        return 1
    with SessionLocal() as session:
        conversation = session.get(Conversation, identifier)
        if conversation is None:
            print("conversation not found")
            return 1
        conversation.bot_enabled = True
        conversation.status = "active"
        pending = session.scalar(
            select(Handoff).where(
                Handoff.conversation_id == conversation.id,
                Handoff.status == "pending",
            )
        )
        if pending is not None:
            pending.status = "resolved"
            pending.resolved_at = datetime.now(UTC)
        session.commit()
    print("bot resumed for", conversation_id)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    resume_parser = sub.add_parser("resume")
    resume_parser.add_argument("conversation_id")
    args = parser.parse_args()
    if args.command == "list":
        return list_handoffs()
    return resume(args.conversation_id)


if __name__ == "__main__":
    sys.exit(main())
