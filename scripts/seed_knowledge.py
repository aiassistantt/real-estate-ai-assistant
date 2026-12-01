#!/usr/bin/env python3
"""Seed the knowledge base from data/knowledge/seed.json."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db.session import SessionLocal  # noqa: E402
from app.domain.knowledge import ingest_document  # noqa: E402

SEED_PATH = Path(__file__).resolve().parent.parent / "data" / "knowledge" / "seed.json"


def main() -> int:
    if not SEED_PATH.exists():
        print("seed file not found:", SEED_PATH)
        return 1
    documents = json.loads(SEED_PATH.read_text(encoding="utf-8"))
    with SessionLocal() as session:
        for item in documents:
            valid_days = item.get("valid_days")
            valid_until = (
                datetime.now(UTC) + timedelta(days=int(valid_days))
                if valid_days
                else None
            )
            ingest_document(
                session,
                title=item["title"],
                content=item["content"],
                source_url=item.get("source_url"),
                doc_type=item.get("doc_type", "note"),
                language=item.get("language", "en"),
                extra=item.get("extra") or {},
                valid_until=valid_until,
            )
    print(f"seeded documents: {len(documents)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
