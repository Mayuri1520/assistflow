import asyncio
import json
import logging
import random
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import ResponseError
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import KBArticle, KBChunk, ProcessedEvent, Ticket, TicketHistory
from core.config import get_settings
from core.metrics import events_consumer_lag, events_processed_total, llm_requests_total
from repositories.ai.factory import get_embedding_provider, get_llm_provider
from repositories.events.outbox_repo import add_outbox_event
from repositories.kb_repo import chunk_text
from worker.worker.jobs.outbox_relay import STREAM_KEY

logger = logging.getLogger(__name__)

CONSUMER_GROUP = "workers"
DLQ_STREAM_KEY = "assistflow:events:dlq"


async def ensure_consumer_group(redis: Redis) -> None:
    try:
        await redis.xgroup_create(STREAM_KEY, CONSUMER_GROUP, id="0", mkstream=True)
    except ResponseError as exc:
        if "BUSYGROUP" not in str(exc):
            raise


def _decode_fields(raw: dict[bytes | str, bytes | str]) -> dict[str, str]:
    decoded: dict[str, str] = {}
    for k, v in raw.items():
        ks = k.decode("utf-8") if isinstance(k, bytes) else k
        vs = v.decode("utf-8") if isinstance(v, bytes) else v
        decoded[ks] = vs
    return decoded


async def _handle_ticket_created(
    session: AsyncSession,
    org_id: uuid.UUID,
    payload: dict[str, Any],
) -> None:
    settings = get_settings()
    ticket_id = uuid.UUID(payload["ticket_id"])
    ticket = (
        await session.execute(
            select(Ticket).where(Ticket.id == ticket_id, Ticket.org_id == org_id).with_for_update()
        )
    ).scalar_one_or_none()
    if ticket is None:
        return

    llm = get_llm_provider()
    last_err: Exception | None = None
    triage_resp = None

    for attempt in range(3):
        try:
            triage_resp = await asyncio.wait_for(
                llm.triage_ticket(ticket.subject, ticket.body),
                timeout=settings.llm_timeout_seconds,
            )
            llm_requests_total.labels(
                provider=settings.llm_provider, operation="triage", outcome="ok"
            ).inc()
            break
        except Exception as exc:
            last_err = exc
            llm_requests_total.labels(
                provider=settings.llm_provider, operation="triage", outcome="error"
            ).inc()
            backoff = (0.1 * (2**attempt)) + random.uniform(0, 0.1)
            await asyncio.sleep(backoff)

    now = datetime.now(UTC)
    if triage_resp is None:
        logger.warning("Triage failed for ticket %s: %s", ticket_id, last_err)
        ticket.triage_status = "failed"
        ticket.updated_at = now
        session.add(
            TicketHistory(
                id=uuid.uuid4(),
                org_id=org_id,
                ticket_id=ticket.id,
                type="ticket.triage_failed",
                payload={"error": str(last_err)},
                created_at=now,
            )
        )
        return

    res = triage_resp.result
    ticket.triage_status = "done"
    ticket.triage_category = res.category
    ticket.triage_priority = res.priority
    ticket.triage_sentiment = res.sentiment
    ticket.triage_confidence = res.confidence
    ticket.triage_model = triage_resp.model
    ticket.triage_latency_ms = triage_resp.latency_ms
    ticket.triage_prompt_tokens = triage_resp.prompt_tokens
    ticket.triage_completion_tokens = triage_resp.completion_tokens
    ticket.priority = res.priority
    ticket.sla_due_at = ticket.created_at + timedelta(
        seconds=settings.get_sla_seconds(res.priority)
    )
    ticket.updated_at = now

    session.add(
        TicketHistory(
            id=uuid.uuid4(),
            org_id=org_id,
            ticket_id=ticket.id,
            type="ticket.triaged",
            payload={
                "category": res.category,
                "priority": res.priority,
                "sentiment": res.sentiment,
                "confidence": res.confidence,
                "model": triage_resp.model,
            },
            created_at=now,
        )
    )
    add_outbox_event(
        session,
        org_id=org_id,
        event_type="ticket.triaged",
        aggregate_type="ticket",
        aggregate_id=ticket.id,
        payload={
            "ticket_id": str(ticket.id),
            "org_id": str(org_id),
            "category": res.category,
            "priority": res.priority,
            "sentiment": res.sentiment,
            "confidence": res.confidence,
        },
    )


async def _handle_kb_article_created(
    session: AsyncSession,
    org_id: uuid.UUID,
    payload: dict[str, Any],
) -> None:
    article_id = uuid.UUID(payload["article_id"])
    article = (
        await session.execute(
            select(KBArticle)
            .where(KBArticle.id == article_id, KBArticle.org_id == org_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if article is None:
        return

    embedder = get_embedding_provider()
    chunks = chunk_text(f"{article.title}\n\n{article.content}")
    embeddings = await embedder.embed_batch(chunks) if chunks else []

    await session.execute(delete(KBChunk).where(KBChunk.article_id == article.id))
    now = datetime.now(UTC)
    for idx, (chunk_str, emb) in enumerate(zip(chunks, embeddings, strict=True)):
        session.add(
            KBChunk(
                id=uuid.uuid4(),
                org_id=org_id,
                article_id=article.id,
                chunk_index=idx,
                content=chunk_str,
                embedding=emb,
                created_at=now,
            )
        )

    article.status = "indexed"
    article.chunk_count = len(chunks)
    article.updated_at = now
    add_outbox_event(
        session,
        org_id=org_id,
        event_type="kb.article_indexed",
        aggregate_type="kb_article",
        aggregate_id=article.id,
        payload={
            "article_id": str(article.id),
            "org_id": str(org_id),
            "chunk_count": len(chunks),
        },
    )


async def process_stream_message(
    session: AsyncSession,
    redis: Redis,
    msg_id: str,
    raw_fields: dict[bytes | str, bytes | str],
) -> None:
    settings = get_settings()
    fields = _decode_fields(raw_fields)
    event_id = uuid.UUID(fields["event_id"])
    org_id = uuid.UUID(fields["org_id"])
    event_type = fields["event_type"]
    payload = json.loads(fields["payload"])

    already = (
        await session.execute(
            select(ProcessedEvent).where(
                ProcessedEvent.event_id == event_id,
                ProcessedEvent.consumer_group == CONSUMER_GROUP,
            )
        )
    ).scalar_one_or_none()
    if already is not None:
        await redis.xack(STREAM_KEY, CONSUMER_GROUP, msg_id)
        events_processed_total.labels(event_type=event_type, outcome="duplicate").inc()
        return

    retry_key = f"stream:retries:{msg_id}"
    try:
        if event_type == "ticket.created":
            await _handle_ticket_created(session, org_id, payload)
        elif event_type == "kb.article_created":
            await _handle_kb_article_created(session, org_id, payload)

        await session.execute(
            pg_insert(ProcessedEvent)
            .values(
                event_id=event_id,
                consumer_group=CONSUMER_GROUP,
                processed_at=datetime.now(UTC),
            )
            .on_conflict_do_nothing()
        )
        await session.commit()
        await redis.xack(STREAM_KEY, CONSUMER_GROUP, msg_id)
        await redis.delete(retry_key)
        events_processed_total.labels(event_type=event_type, outcome="ok").inc()
    except Exception as exc:
        await session.rollback()
        attempts = await redis.incr(retry_key)
        await redis.expire(retry_key, 3600)
        logger.exception("Error processing event %s (attempt %d): %s", event_id, attempts, exc)
        if attempts >= settings.event_max_attempts:
            dlq_fields = dict(fields)
            dlq_fields["error"] = str(exc)
            dlq_fields["original_msg_id"] = msg_id
            await redis.xadd(DLQ_STREAM_KEY, dlq_fields)  # type: ignore[arg-type]
            await redis.xack(STREAM_KEY, CONSUMER_GROUP, msg_id)
            await redis.delete(retry_key)
            events_processed_total.labels(event_type=event_type, outcome="dlq").inc()
        else:
            backoff = min(5.0, (0.2 * (2 ** (attempts - 1))) + random.uniform(0, 0.2))
            await asyncio.sleep(backoff)
            events_processed_total.labels(event_type=event_type, outcome="retry").inc()


async def update_consumer_lag(redis: Redis) -> None:
    try:
        pending_info = await redis.xpending(STREAM_KEY, CONSUMER_GROUP)
        pending_count = int(pending_info.get("pending", 0)) if isinstance(pending_info, dict) else 0
        events_consumer_lag.labels(consumer_group=CONSUMER_GROUP).set(pending_count)
    except Exception:
        pass
