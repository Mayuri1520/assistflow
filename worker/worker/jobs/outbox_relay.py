import json
import logging
from datetime import UTC, datetime

from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import OutboxEvent
from core.metrics import outbox_pending_events

logger = logging.getLogger(__name__)

STREAM_KEY = "assistflow:events"


async def relay_once(session: AsyncSession, redis: Redis, batch_size: int = 50) -> int:
    stmt = (
        select(OutboxEvent)
        .where(OutboxEvent.published_at.is_(None))
        .order_by(OutboxEvent.created_at.asc())
        .limit(batch_size)
        .with_for_update(skip_locked=True)
    )
    events = list((await session.execute(stmt)).scalars().all())
    if not events:
        pending = (
            await session.execute(
                select(func.count(OutboxEvent.id)).where(OutboxEvent.published_at.is_(None))
            )
        ).scalar_one()
        outbox_pending_events.set(pending)
        return 0

    now = datetime.now(UTC)
    for ev in events:
        fields = {
            "event_id": str(ev.id),
            "org_id": str(ev.org_id),
            "event_type": ev.event_type,
            "aggregate_type": ev.aggregate_type,
            "aggregate_id": str(ev.aggregate_id),
            "payload": json.dumps(ev.payload),
        }
        await redis.xadd(STREAM_KEY, fields)  # type: ignore[arg-type]

        pubsub_msg = json.dumps(
            {
                "event_id": str(ev.id),
                "event_type": ev.event_type,
                "org_id": str(ev.org_id),
                "payload": ev.payload,
            }
        )
        await redis.publish(f"org_events:{ev.org_id}", pubsub_msg)
        ev.published_at = now

    await session.commit()
    pending = (
        await session.execute(
            select(func.count(OutboxEvent.id)).where(OutboxEvent.published_at.is_(None))
        )
    ).scalar_one()
    outbox_pending_events.set(pending)
    return len(events)
