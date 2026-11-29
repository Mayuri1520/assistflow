import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import OutboxEvent


def add_outbox_event(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    event_type: str,
    aggregate_type: str,
    aggregate_id: uuid.UUID,
    payload: dict[str, Any],
) -> OutboxEvent:
    event = OutboxEvent(
        id=uuid.uuid4(),
        org_id=org_id,
        event_type=event_type,
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        payload=payload,
    )
    session.add(event)
    return event
