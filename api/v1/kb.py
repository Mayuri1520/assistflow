import hashlib
import json
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from api.v1.deps import get_redis, require_roles
from api.v1.schemas import (
    CreateKBArticleRequest,
    CreateKBArticleResponse,
    KBArticleResponse,
    KBSearchItem,
    KBSearchResponse,
)
from app.db.session import get_db_session
from core.security import TokenPayload
from repositories.ai.factory import get_embedding_provider
from repositories.kb_repo import KBRepository

router = APIRouter(prefix="/api/v1/kb", tags=["kb"])


@router.post(
    "/articles", response_model=CreateKBArticleResponse, status_code=status.HTTP_202_ACCEPTED
)
async def create_article(
    body: CreateKBArticleRequest,
    user: TokenPayload = Depends(require_roles("admin")),
    session: AsyncSession = Depends(get_db_session),
) -> CreateKBArticleResponse:
    repo = KBRepository(session)
    article = await repo.create_article(
        org_id=user.org_id,
        created_by=user.sub,
        title=body.title,
        content=body.content,
    )
    return CreateKBArticleResponse(id=article.id, status=article.status)


@router.get("/articles/{article_id}", response_model=KBArticleResponse)
async def get_article(
    article_id: UUID,
    user: TokenPayload = Depends(require_roles("agent", "admin")),
    session: AsyncSession = Depends(get_db_session),
) -> KBArticleResponse:
    repo = KBRepository(session)
    article = await repo.get_article(org_id=user.org_id, article_id=article_id)
    return KBArticleResponse(
        id=article.id,
        title=article.title,
        status=article.status,
        chunk_count=article.chunk_count,
    )


@router.get("/search", response_model=KBSearchResponse)
async def search_kb(
    q: str = Query(min_length=1),
    k: int = Query(default=5, ge=1, le=20),
    user: TokenPayload = Depends(require_roles("agent", "admin")),
    session: AsyncSession = Depends(get_db_session),
    redis: Redis = Depends(get_redis),
) -> KBSearchResponse:
    q_hash = hashlib.sha256(f"{q}:{k}".encode()).hexdigest()[:16]
    cache_key = f"kb:search:{user.org_id}:{q_hash}"
    cached = await redis.get(cache_key)
    if cached:
        items = json.loads(cached)
        return KBSearchResponse(items=[KBSearchItem(**item) for item in items])

    embedder = get_embedding_provider()
    q_emb = await embedder.embed(q)
    repo = KBRepository(session)
    results = await repo.search_chunks(org_id=user.org_id, query_embedding=q_emb, k=k)
    items_payload = [
        {
            "article_id": r["article_id"],
            "chunk_id": r["chunk_id"],
            "score": r["score"],
            "snippet": r["snippet"],
        }
        for r in results
    ]
    await redis.setex(cache_key, 120, json.dumps(items_payload))
    return KBSearchResponse(items=[KBSearchItem(**item) for item in items_payload])
