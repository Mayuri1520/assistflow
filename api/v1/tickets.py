import hashlib
import json
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, status
from fastapi.responses import JSONResponse, StreamingResponse
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from api.v1.deps import get_current_user, get_redis, require_roles
from api.v1.schemas import (
    CitationItem,
    CommentListResponse,
    CommentResponse,
    CreateCommentRequest,
    CreateTicketRequest,
    HistoryItemResponse,
    SuggestedReplyResponse,
    TicketHistoryResponse,
    TicketListResponse,
    TicketResponse,
    UpdateTicketRequest,
)
from app.db.session import get_db_session
from core.config import get_settings
from core.exceptions import BadRequestError, RateLimitExceededError
from core.metrics import llm_requests_total
from core.rate_limit import check_rate_limit
from core.security import TokenPayload
from repositories.ai.factory import get_embedding_provider, get_llm_provider
from repositories.kb_repo import KBRepository
from repositories.ticket_repo import TicketRepository, serialize_ticket

router = APIRouter(prefix="/api/v1/tickets", tags=["tickets"])


@router.post("", response_model=TicketResponse, status_code=status.HTTP_201_CREATED)
async def create_ticket(
    body: CreateTicketRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: TokenPayload = Depends(require_roles("customer")),
    session: AsyncSession = Depends(get_db_session),
) -> JSONResponse:
    if not idempotency_key or not idempotency_key.strip():
        raise BadRequestError("Idempotency-Key header is required", code="MISSING_IDEMPOTENCY_KEY")
    repo = TicketRepository(session)
    ticket_data = await repo.create_ticket_idempotent(
        org_id=user.org_id,
        customer_id=user.sub,
        idempotency_key=idempotency_key.strip(),
        subject=body.subject,
        body=body.body,
    )
    return JSONResponse(status_code=status.HTTP_201_CREATED, content=ticket_data)


@router.get("", response_model=TicketListResponse)
async def list_tickets(
    status_filter: str | None = Query(default=None, alias="status"),
    priority: str | None = Query(default=None),
    assignee_id: UUID | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    cursor: str | None = Query(default=None),
    user: TokenPayload = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> TicketListResponse:
    repo = TicketRepository(session)
    rows, next_cursor = await repo.list_tickets(
        org_id=user.org_id,
        user_id=user.sub,
        role=user.role,
        status=status_filter,
        priority=priority,
        assignee_id=assignee_id,
        limit=limit,
        cursor=cursor,
    )
    return TicketListResponse(
        items=[TicketResponse(**serialize_ticket(t)) for t in rows],
        next_cursor=next_cursor,
    )


@router.get("/{ticket_id}", response_model=TicketResponse)
async def get_ticket(
    ticket_id: UUID,
    user: TokenPayload = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> TicketResponse:
    repo = TicketRepository(session)
    ticket = await repo.get_ticket(
        org_id=user.org_id,
        ticket_id=ticket_id,
        user_id=user.sub,
        role=user.role,
    )
    return TicketResponse(**serialize_ticket(ticket))


@router.patch("/{ticket_id}", response_model=TicketResponse)
async def update_ticket(
    ticket_id: UUID,
    body: UpdateTicketRequest,
    user: TokenPayload = Depends(require_roles("agent", "admin")),
    session: AsyncSession = Depends(get_db_session),
) -> TicketResponse:
    repo = TicketRepository(session)
    ticket = await repo.update_ticket_status(
        org_id=user.org_id,
        ticket_id=ticket_id,
        actor_id=user.sub,
        actor_role=user.role,
        target_status=body.status,
        expected_version=body.version,
    )
    return TicketResponse(**serialize_ticket(ticket))


@router.post("/{ticket_id}/claim", response_model=TicketResponse)
async def claim_ticket(
    ticket_id: UUID,
    user: TokenPayload = Depends(require_roles("agent")),
    session: AsyncSession = Depends(get_db_session),
) -> TicketResponse:
    repo = TicketRepository(session)
    ticket = await repo.claim_ticket(
        org_id=user.org_id,
        ticket_id=ticket_id,
        agent_id=user.sub,
    )
    return TicketResponse(**serialize_ticket(ticket))


@router.post(
    "/{ticket_id}/comments", response_model=CommentResponse, status_code=status.HTTP_201_CREATED
)
async def add_comment(
    ticket_id: UUID,
    body: CreateCommentRequest,
    user: TokenPayload = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> CommentResponse:
    repo = TicketRepository(session)
    comment = await repo.add_comment(
        org_id=user.org_id,
        ticket_id=ticket_id,
        author_id=user.sub,
        author_role=user.role,
        body=body.body,
    )
    return CommentResponse(
        id=comment.id,
        ticket_id=comment.ticket_id,
        author_id=comment.author_id,
        body=comment.body,
        created_at=comment.created_at,
    )


@router.get("/{ticket_id}/comments", response_model=CommentListResponse)
async def list_comments(
    ticket_id: UUID,
    user: TokenPayload = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> CommentListResponse:
    repo = TicketRepository(session)
    comments = await repo.list_comments(
        org_id=user.org_id,
        ticket_id=ticket_id,
        user_id=user.sub,
        role=user.role,
    )
    return CommentListResponse(
        items=[
            CommentResponse(
                id=c.id,
                ticket_id=c.ticket_id,
                author_id=c.author_id,
                body=c.body,
                created_at=c.created_at,
            )
            for c in comments
        ]
    )


@router.get("/{ticket_id}/history", response_model=TicketHistoryResponse)
async def get_history(
    ticket_id: UUID,
    user: TokenPayload = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> TicketHistoryResponse:
    repo = TicketRepository(session)
    items = await repo.get_history(
        org_id=user.org_id,
        ticket_id=ticket_id,
        user_id=user.sub,
        role=user.role,
    )
    return TicketHistoryResponse(
        items=[
            HistoryItemResponse(type=h.type, payload=h.payload, created_at=h.created_at)
            for h in items
        ]
    )


@router.post("/{ticket_id}/suggested-reply", response_model=SuggestedReplyResponse)
async def suggested_reply(
    ticket_id: UUID,
    request: Request,
    user: TokenPayload = Depends(require_roles("agent", "admin")),
    session: AsyncSession = Depends(get_db_session),
    redis: Redis = Depends(get_redis),
) -> Any:
    settings = get_settings()
    allowed, retry_after = await check_rate_limit(
        redis=redis,
        scope="ai_suggested_reply",
        user_id=str(user.sub),
        limit=settings.ai_rate_limit_per_minute,
        window_seconds=60,
    )
    if not allowed:
        raise RateLimitExceededError(retry_after=retry_after, message="AI rate limit exceeded")

    ticket_repo = TicketRepository(session)
    ticket = await ticket_repo.get_ticket(
        org_id=user.org_id,
        ticket_id=ticket_id,
        user_id=user.sub,
        role=user.role,
    )

    embedder = get_embedding_provider()
    llm = get_llm_provider()
    kb_repo = KBRepository(session)

    query_text = f"{ticket.subject} {ticket.body}"
    query_hash = hashlib.sha256(query_text.encode("utf-8")).hexdigest()[:16]
    cache_key = f"rag:chunks:{user.org_id}:{query_hash}"

    cached_chunks = await redis.get(cache_key)
    if cached_chunks:
        chunks = json.loads(cached_chunks)
    else:
        q_emb = await embedder.embed(query_text)
        chunks = await kb_repo.search_chunks(org_id=user.org_id, query_embedding=q_emb, k=3)
        await redis.setex(cache_key, 300, json.dumps(chunks))

    citations = [{"article_id": c["article_id"], "chunk_id": c["chunk_id"]} for c in chunks]

    accept_header = request.headers.get("accept", "")
    if "text/event-stream" in accept_header:

        async def _sse_gen() -> AsyncIterator[str]:
            try:
                async for token in llm.stream_reply(ticket.subject, ticket.body, chunks):
                    yield f"data: {json.dumps({'token': token})}\n\n"
                llm_requests_total.labels(
                    provider=settings.llm_provider, operation="suggested_reply_stream", outcome="ok"
                ).inc()
                final_payload = {
                    "citations": citations,
                    "model": getattr(llm, "model_name", settings.openai_model),
                    "latency_ms": 1,
                }
                yield f"event: done\ndata: {json.dumps(final_payload)}\n\n"
            except Exception:
                llm_requests_total.labels(
                    provider=settings.llm_provider,
                    operation="suggested_reply_stream",
                    outcome="error",
                ).inc()
                raise

        return StreamingResponse(_sse_gen(), media_type="text/event-stream")

    reply_cache_key = f"rag:reply:{user.org_id}:{ticket.id}:{ticket.version}"
    cached_reply = await redis.get(reply_cache_key)
    if cached_reply:
        return SuggestedReplyResponse(**json.loads(cached_reply))

    try:
        llm_resp = await llm.generate_reply(ticket.subject, ticket.body, chunks)
        llm_requests_total.labels(
            provider=settings.llm_provider, operation="suggested_reply", outcome="ok"
        ).inc()
    except Exception:
        llm_requests_total.labels(
            provider=settings.llm_provider, operation="suggested_reply", outcome="error"
        ).inc()
        raise

    response_obj = SuggestedReplyResponse(
        reply=llm_resp.text,
        citations=[CitationItem(**c) for c in citations],
        model=llm_resp.model,
        latency_ms=llm_resp.latency_ms,
    )
    await redis.setex(reply_cache_key, 300, response_obj.model_dump_json())
    return response_obj
