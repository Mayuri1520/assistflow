import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Ticket, TicketHistory
from repositories.events.outbox_repo import add_outbox_event


async def scan_sla_once(session: AsyncSession, batch_size: int = 100) -> int:
    now = datetime.now(UTC)
    stmt = (
        select(Ticket)
        .where(
            Ticket.sla_breached_at.is_(None),
            Ticket.sla_due_at < now,
            Ticket.status.notin_(["resolved", "closed"]),
        )
        .order_by(Ticket.sla_due_at.asc())
        .limit(batch_size)
        .with_for_update(skip_locked=True)
    )
    tickets = list((await session.execute(stmt)).scalars().all())
    if not tickets:
        return 0

    for ticket in tickets:
        ticket.sla_breached_at = now
        session.add(
            TicketHistory(
                id=uuid.uuid4(),
                org_id=ticket.org_id,
                ticket_id=ticket.id,
                type="ticket.sla_breached",
                payload={"sla_due_at": ticket.sla_due_at.isoformat()},
                created_at=now,
            )
        )
        add_outbox_event(
            session,
            org_id=ticket.org_id,
            event_type="ticket.sla_breached",
            aggregate_type="ticket",
            aggregate_id=ticket.id,
            payload={
                "ticket_id": str(ticket.id),
                "org_id": str(ticket.org_id),
                "sla_due_at": ticket.sla_due_at.isoformat(),
                "breached_at": now.isoformat(),
            },
        )

    await session.commit()
    return len(tickets)
