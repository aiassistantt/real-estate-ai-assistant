"""Small PostgreSQL full-text knowledge base with chunking."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from sqlalchemy import delete, or_, select, text
from sqlalchemy.orm import Session

from app.models import KnowledgeChunk, KnowledgeDocument

MAX_CHUNK_CHARS = 900
CHUNK_OVERLAP = 100


def chunk_text(content: str, max_chars: int = MAX_CHUNK_CHARS) -> list[str]:
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", content) if p.strip()]
    chunks: list[str] = []
    current = ""
    for paragraph in paragraphs:
        if len(paragraph) > max_chars:
            sentences = re.split(r"(?<=[.!?])\s+", paragraph)
            for sentence in sentences:
                if len(current) + len(sentence) + 1 > max_chars and current:
                    chunks.append(current.strip())
                    current = current[-CHUNK_OVERLAP:]
                current = (current + " " + sentence).strip()
        elif len(current) + len(paragraph) + 2 > max_chars and current:
            chunks.append(current.strip())
            current = current[-CHUNK_OVERLAP:]
            current = (current + "\n\n" + paragraph).strip()
        else:
            current = (current + "\n\n" + paragraph).strip()
    if current.strip():
        chunks.append(current.strip())
    return chunks or [content.strip()]


def ingest_document(
    session: Session,
    *,
    title: str,
    content: str,
    source_url: str | None = None,
    doc_type: str = "note",
    language: str = "en",
    extra: dict[str, Any] | None = None,
    valid_from: datetime | None = None,
    valid_until: datetime | None = None,
) -> KnowledgeDocument:
    document = None
    if source_url:
        document = session.scalar(
            select(KnowledgeDocument).where(
                KnowledgeDocument.source_url == source_url
            )
        )
    if document is None:
        document = KnowledgeDocument(
            title=title,
            source_url=source_url,
            doc_type=doc_type,
            language=language,
            content=content,
            extra=extra or {},
            valid_from=valid_from,
            valid_until=valid_until,
        )
        session.add(document)
        session.flush()
    else:
        document.title = title
        document.content = content
        document.doc_type = doc_type
        document.language = language
        document.extra = extra or {}
        document.valid_from = valid_from
        document.valid_until = valid_until
        session.execute(
            delete(KnowledgeChunk).where(
                KnowledgeChunk.document_id == document.id
            )
        )

    for index, chunk in enumerate(chunk_text(content)):
        session.add(
            KnowledgeChunk(
                document_id=document.id,
                chunk_index=index,
                content=chunk,
                extra=extra or {},
            )
        )
    session.commit()
    return document


def search(session: Session, query: str, limit: int = 5) -> list[dict[str, Any]]:
    query = (query or "").strip()
    if not query:
        return []

    rows = session.execute(
        text(
            """
            SELECT kc.content, kd.title, kd.source_url,
                   ts_rank(
                       to_tsvector('simple', kc.content),
                       websearch_to_tsquery('simple', :q)
                   ) AS rank
            FROM knowledge_chunks kc
            JOIN knowledge_documents kd ON kd.id = kc.document_id
            WHERE to_tsvector('simple', kc.content)
                  @@ websearch_to_tsquery('simple', :q)
              AND (kd.valid_until IS NULL OR kd.valid_until > now())
            ORDER BY rank DESC
            LIMIT :limit
            """
        ),
        {"q": query, "limit": limit},
    ).mappings().all()

    if rows:
        return [dict(row) for row in rows]

    words = [w for w in re.findall(r"[\w\-]{3,}", query.lower())][:6]
    if not words:
        return []
    filters = [
        KnowledgeChunk.content.ilike(f"%{word}%") for word in words
    ]
    fallback = session.scalars(
        select(KnowledgeChunk)
        .join(KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.document_id)
        .where(
            or_(*filters),
            (KnowledgeDocument.valid_until.is_(None))
            | (KnowledgeDocument.valid_until > datetime.now().astimezone()),
        )
        .limit(limit)
    ).all()
    result = []
    for chunk in fallback:
        document = session.get(KnowledgeDocument, chunk.document_id)
        if document is None:
            continue
        result.append(
            {
                "content": chunk.content,
                "title": document.title,
                "source_url": document.source_url,
                "rank": 0.0,
            }
        )
    return result
