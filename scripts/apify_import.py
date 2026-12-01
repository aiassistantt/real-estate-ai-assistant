#!/usr/bin/env python3
"""Import Apify dataset items into the agency knowledge base.

Examples:
    python scripts/apify_import.py --dataset-id <id> --limit 20 --dry-run
    python scripts/apify_import.py --actor-id user~actor --input '{"startUrls":[...]}'
    python scripts/apify_import.py --task-id <id>
    python scripts/apify_import.py --items-file /tmp/items.json

Only property facts are stored. Broker/agent contacts and full descriptions are
dropped. Price and availability are marked as requiring confirmation.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from dotenv import dotenv_values

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db.session import SessionLocal  # noqa: E402
from app.domain.knowledge import ingest_document  # noqa: E402
from app.integrations.apify import (  # noqa: E402
    ApifyClient,
    ApifyError,
    listing_content,
    listing_extra,
    normalize_item,
)

ENV_PATH = Path("/app/.env")


def _env(name: str) -> str:
    if os.environ.get(name):
        return os.environ[name]
    if ENV_PATH.exists():
        return (dotenv_values(ENV_PATH).get(name) or "").strip()
    local = Path(".env")
    if local.exists():
        return (dotenv_values(local).get(name) or "").strip()
    return ""


def _load_items_file(path: str) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict) and isinstance(data.get("items"), list):
        return [item for item in data["items"] if isinstance(item, dict)]
    return []


def _parse_input(value: str | None) -> dict:
    if not value:
        return {}
    if value.startswith("@"):
        return json.loads(Path(value[1:]).read_text(encoding="utf-8"))
    return json.loads(value)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset-id")
    parser.add_argument("--actor-id")
    parser.add_argument("--task-id")
    parser.add_argument("--input", help="JSON string or @file")
    parser.add_argument("--items-file", help="Local JSON array of Apify items")
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--valid-days", type=int, default=7)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    token = _env("APIFY_API_TOKEN")
    items: list[dict] = []
    dataset_id = args.dataset_id

    if args.items_file:
        items = _load_items_file(args.items_file)
    else:
        if not token:
            print("APIFY_API_TOKEN is missing")
            return 1
        client = ApifyClient(token)
        try:
            if args.dataset_id:
                items = client.fetch_dataset_items(args.dataset_id, limit=args.limit)
            elif args.actor_id:
                items = client.run_actor(
                    args.actor_id,
                    _parse_input(args.input),
                    limit=args.limit,
                )
            elif args.task_id:
                items = client.run_task(
                    args.task_id,
                    _parse_input(args.input),
                    limit=args.limit,
                )
            else:
                print("Specify --dataset-id, --actor-id, --task-id or --items-file")
                return 1
        except ApifyError as exc:
            print("Apify error:", exc.code, "status:", exc.status_code)
            return 2
        finally:
            client.close()

    valid_until = datetime.now(UTC) + timedelta(days=args.valid_days)
    source = "local_json" if args.items_file else "apify"
    imported = 0
    skipped = 0

    with SessionLocal() as session:
        for item in items[: args.limit]:
            listing = normalize_item(item)
            if listing is None:
                skipped += 1
                continue
            if args.dry_run:
                print(
                    f"{listing.title[:80]} | {listing.price} {listing.currency or ''} | "
                    f"{listing.city or '?'} | {listing.deal_type or '?'} | "
                    f"{listing.source_url[:100]}"
                )
                imported += 1
                continue
            ingest_document(
                session,
                title=listing.title[:255],
                content=listing_content(listing),
                source_url=listing.source_url,
                doc_type="listing",
                language="en",
                extra=listing_extra(
                    listing, dataset_id=dataset_id, source=source
                ),
                valid_until=valid_until,
            )
            imported += 1

    print(f"imported: {imported}, skipped: {skipped}, dry_run: {args.dry_run}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
