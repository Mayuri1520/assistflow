import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import KBArticle, KBChunk
from core.exceptions import NotFoundError
from repositories.events.outbox_repo import add_outbox_event


def chunk_text(text: str, max_chars: int = 500, overlap: int = 50) -> list[str]:
    cleaned = " ".join(text.split())
    if not cleaned:
        return []
    if len(cleaned) <= max_chars:
        return [cleaned]
    chunks: list[str] = []
    start = 0
    while start < len(cleaned):
        end = min(len(cleaned), start + max_chars)
        chunks.append(cleaned[start:end])
        if end == len(cleaned):
            break
        start = max(start + 1, end - overlap)
    return chunks


class KBRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_article(
        self,
        *,
        org_id: uuid.UUID,
        created_by: uuid.UUID,
        title: str,
        content: str,
    ) -> KBArticle:
        now = datetime.now(UTC)
        article = KBArticle(
            id=uuid.uuid4(),
            org_id=org_id,
            title=title,
            content=content,
            status="indexing",
            chunk_count=0,
            created_by=created_by,
            created_at=now,
            updated_at=now,
        )
        self.session.add(article)
        add_outbox_event(
            self.session,
            org_id=org_id,
            event_type="kb.article_created",
            aggregate_type="kb_article",
            aggregate_id=article.id,
            payload={
                "article_id": str(article.id),
                "org_id": str(org_id),
                "title": title,
            },
        )
        await self.session.commit()
        await self.session.refresh(article)
        return article

    async def get_article(self, *, org_id: uuid.UUID, article_id: uuid.UUID) -> KBArticle:
        stmt = select(KBArticle).where(KBArticle.id == article_id, KBArticle.org_id == org_id)
        article = (await self.session.execute(stmt)).scalar_one_or_none()
        if article is None:
            raise NotFoundError("KB article not found", code="ARTICLE_NOT_FOUND")
        return article

    async def search_chunks(
        self,
        *,
        org_id: uuid.UUID,
        query_embedding: list[float],
        k: int = 5,
    ) -> list[dict[str, Any]]:
        distance_expr = KBChunk.embedding.cosine_distance(query_embedding)
        stmt = (
            select(
                KBChunk.id,
                KBChunk.article_id,
                KBChunk.content,
                distance_expr.label("distance"),
            )
            .where(KBChunk.org_id == org_id)
            .order_by(distance_expr.asc())
            .limit(k)
        )
        rows = (await self.session.execute(stmt)).all()
        results: list[dict[str, Any]] = []
        for row in rows:
            score = max(0.0, min(1.0, 1.0 - float(row.distance)))
            snippet = row.content[:240] + ("..." if len(row.content) > 240 else "")
            results.append(
                {
                    "article_id": str(row.article_id),
                    "chunk_id": str(row.id),
                    "score": round(score, 4),
                    "snippet": snippet,
                    "content": row.content,
                }
            )
        return results
