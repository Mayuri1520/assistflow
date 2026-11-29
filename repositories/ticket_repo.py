import asyncio
import base64
import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, delete, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import IdempotencyKey, Ticket, TicketComment, TicketHistory
from core.config import get_settings
from core.exceptions import ConflictError, ForbiddenError, NotFoundError
from domain.ticket_state_machine import TicketStatus, validate_transition
from repositories.events.outbox_repo import add_outbox_event


def _hash_payload(subject: str, body: str) -> str:
    canonical = json.dumps(
        {"subject": subject, "body": body}, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def encode_cursor(created_at: datetime, ticket_id: uuid.UUID) -> str:
    raw = json.dumps({"ts": created_at.isoformat(), "id": str(ticket_id)})
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8")
        data = json.loads(raw)
        return datetime.fromisoformat(data["ts"]), uuid.UUID(data["id"])
    except Exception as exc:
        raise ConflictError("Invalid pagination cursor", code="INVALID_CURSOR") from exc


def serialize_ticket(t: Ticket) -> dict[str, Any]:
    return {
        "id": str(t.id),
        "org_id": str(t.org_id),
        "customer_id": str(t.customer_id),
        "assignee_id": str(t.assignee_id) if t.assignee_id else None,
        "subject": t.subject,
        "body": t.body,
        "status": t.status,
        "priority": t.priority,
        "version": t.version,
        "sla_due_at": t.sla_due_at.isoformat(),
        "sla_breached_at": t.sla_breached_at.isoformat() if t.sla_breached_at else None,
        "triage": {
            "status": t.triage_status,
            "category": t.triage_category,
            "priority": t.triage_priority,
            "sentiment": t.triage_sentiment,
            "confidence": t.triage_confidence,
        },
        "created_at": t.created_at.isoformat(),
        "updated_at": t.updated_at.isoformat(),
    }


class TicketRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_ticket_idempotent(
        self,
        *,
        org_id: uuid.UUID,
        customer_id: uuid.UUID,
        idempotency_key: str,
        subject: str,
        body: str,
    ) -> dict[str, Any]:
        settings = get_settings()
        payload_hash = _hash_payload(subject, body)
        now = datetime.now(UTC)
        expires_at = now + timedelta(seconds=settings.idempotency_ttl_seconds)

        # Clean up expired idempotency key for this (user_id, key) if any
        await self.session.execute(
            delete(IdempotencyKey).where(
                IdempotencyKey.user_id == customer_id,
                IdempotencyKey.key == idempotency_key,
                IdempotencyKey.expires_at <= now,
            )
        )

        insert_stmt = (
            pg_insert(IdempotencyKey)
            .values(
                id=uuid.uuid4(),
                user_id=customer_id,
                key=idempotency_key,
                payload_hash=payload_hash,
                status="in_progress",
                expires_at=expires_at,
                created_at=now,
            )
            .on_conflict_do_nothing(index_elements=["user_id", "key"])
            .returning(IdempotencyKey.id)
        )
        inserted_id = (await self.session.execute(insert_stmt)).scalar_one_or_none()
        await self.session.commit()

        if inserted_id is None:
            # Another request already holds or completed this key.
            for _ in range(40):
                existing = (
                    await self.session.execute(
                        select(IdempotencyKey).where(
                            IdempotencyKey.user_id == customer_id,
                            IdempotencyKey.key == idempotency_key,
                        )
                    )
                ).scalar_one_or_none()
                if existing is None:
                    raise ConflictError("Idempotency key conflict", code="IDEMPOTENCY_CONFLICT")
                if existing.payload_hash != payload_hash:
                    raise ConflictError(
                        "Idempotency-Key reused with different payload",
                        code="IDEMPOTENCY_CONFLICT",
                    )
                if existing.status == "completed" and existing.response_body is not None:
                    return existing.response_body
                await self.session.rollback()
                await asyncio.sleep(0.05)

            raise ConflictError(
                "Request with this Idempotency-Key is still in progress",
                code="IDEMPOTENCY_IN_PROGRESS",
            )

        # We own the idempotency lock: create ticket + history + outbox in one transaction.
        sla_due = now + timedelta(seconds=settings.get_sla_seconds("medium"))
        ticket = Ticket(
            id=uuid.uuid4(),
            org_id=org_id,
            customer_id=customer_id,
            subject=subject,
            body=body,
            status=TicketStatus.OPEN.value,
            priority="medium",
            version=1,
            sla_due_at=sla_due,
            triage_status="pending",
            created_at=now,
            updated_at=now,
        )
        self.session.add(ticket)
        self.session.add(
            TicketHistory(
                id=uuid.uuid4(),
                org_id=org_id,
                ticket_id=ticket.id,
                type="ticket.created",
                payload={"customer_id": str(customer_id), "subject": subject},
                created_at=now,
            )
        )
        add_outbox_event(
            self.session,
            org_id=org_id,
            event_type="ticket.created",
            aggregate_type="ticket",
            aggregate_id=ticket.id,
            payload={
                "ticket_id": str(ticket.id),
                "org_id": str(org_id),
                "customer_id": str(customer_id),
                "subject": subject,
                "body": body,
            },
        )
        serialized = serialize_ticket(ticket)
        idem_row = (
            await self.session.execute(
                select(IdempotencyKey).where(IdempotencyKey.id == inserted_id)
            )
        ).scalar_one()
        idem_row.status = "completed"
        idem_row.response_status = 201
        idem_row.response_body = serialized
        idem_row.ticket_id = ticket.id

        await self.session.commit()
        return serialized

    async def get_ticket(
        self,
        *,
        org_id: uuid.UUID,
        ticket_id: uuid.UUID,
        user_id: uuid.UUID,
        role: str,
    ) -> Ticket:
        stmt = select(Ticket).where(Ticket.id == ticket_id, Ticket.org_id == org_id)
        if role == "customer":
            stmt = stmt.where(Ticket.customer_id == user_id)
        ticket = (await self.session.execute(stmt)).scalar_one_or_none()
        if ticket is None:
            raise NotFoundError("Ticket not found", code="TICKET_NOT_FOUND")
        return ticket

    async def list_tickets(
        self,
        *,
        org_id: uuid.UUID,
        user_id: uuid.UUID,
        role: str,
        status: str | None = None,
        priority: str | None = None,
        assignee_id: uuid.UUID | None = None,
        limit: int = 20,
        cursor: str | None = None,
    ) -> tuple[list[Ticket], str | None]:
        stmt = select(Ticket).where(Ticket.org_id == org_id)
        if role == "customer":
            stmt = stmt.where(Ticket.customer_id == user_id)
        if status is not None:
            stmt = stmt.where(Ticket.status == status)
        if priority is not None:
            stmt = stmt.where(Ticket.priority == priority)
        if assignee_id is not None:
            stmt = stmt.where(Ticket.assignee_id == assignee_id)

        if cursor is not None:
            cur_ts, cur_id = decode_cursor(cursor)
            stmt = stmt.where(
                or_(
                    Ticket.created_at < cur_ts,
                    and_(Ticket.created_at == cur_ts, Ticket.id < cur_id),
                )
            )

        stmt = stmt.order_by(Ticket.created_at.desc(), Ticket.id.desc()).limit(limit + 1)
        rows = list((await self.session.execute(stmt)).scalars().all())
        next_cursor: str | None = None
        if len(rows) > limit:
            rows = rows[:limit]
            last = rows[-1]
            next_cursor = encode_cursor(last.created_at, last.id)
        return rows, next_cursor

    async def claim_ticket(
        self,
        *,
        org_id: uuid.UUID,
        ticket_id: uuid.UUID,
        agent_id: uuid.UUID,
    ) -> Ticket:
        settings = get_settings()

        # Advisory transaction lock per agent to serialize concurrent capacity checks
        await self.session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:agent_key))"),
            {"agent_key": str(agent_id)},
        )

        # Row lock on ticket scoped to org_id
        stmt = (
            select(Ticket).where(Ticket.id == ticket_id, Ticket.org_id == org_id).with_for_update()
        )
        ticket = (await self.session.execute(stmt)).scalar_one_or_none()
        if ticket is None:
            raise NotFoundError("Ticket not found", code="TICKET_NOT_FOUND")

        if ticket.assignee_id is not None or ticket.status != TicketStatus.OPEN.value:
            raise ConflictError("Ticket is already claimed", code="TICKET_ALREADY_CLAIMED")

        active_count = (
            await self.session.execute(
                select(func.count(Ticket.id)).where(
                    Ticket.org_id == org_id,
                    Ticket.assignee_id == agent_id,
                    Ticket.status.in_(
                        [TicketStatus.IN_PROGRESS.value, TicketStatus.WAITING_ON_CUSTOMER.value]
                    ),
                )
            )
        ).scalar_one()

        if active_count >= settings.max_active_tickets_per_agent:
            raise ConflictError(
                "Agent has reached maximum active ticket capacity",
                code="AGENT_AT_CAPACITY",
            )

        now = datetime.now(UTC)
        ticket.assignee_id = agent_id
        ticket.status = TicketStatus.IN_PROGRESS.value
        ticket.version += 1
        ticket.updated_at = now

        self.session.add(
            TicketHistory(
                id=uuid.uuid4(),
                org_id=org_id,
                ticket_id=ticket.id,
                type="ticket.claimed",
                payload={"assignee_id": str(agent_id)},
                created_at=now,
            )
        )
        add_outbox_event(
            self.session,
            org_id=org_id,
            event_type="ticket.claimed",
            aggregate_type="ticket",
            aggregate_id=ticket.id,
            payload={
                "ticket_id": str(ticket.id),
                "org_id": str(org_id),
                "assignee_id": str(agent_id),
                "status": ticket.status,
            },
        )
        await self.session.commit()
        await self.session.refresh(ticket)
        return ticket

    async def update_ticket_status(
        self,
        *,
        org_id: uuid.UUID,
        ticket_id: uuid.UUID,
        actor_id: uuid.UUID,
        actor_role: str,
        target_status: str,
        expected_version: int,
    ) -> Ticket:
        stmt = (
            select(Ticket).where(Ticket.id == ticket_id, Ticket.org_id == org_id).with_for_update()
        )
        ticket = (await self.session.execute(stmt)).scalar_one_or_none()
        if ticket is None:
            raise NotFoundError("Ticket not found", code="TICKET_NOT_FOUND")

        if actor_role == "agent" and ticket.assignee_id != actor_id:
            raise ForbiddenError(
                "Agents can only change status of tickets assigned to them",
                code="FORBIDDEN",
            )

        if ticket.version != expected_version:
            raise ConflictError("Ticket version conflict", code="VERSION_CONFLICT")

        validated_target = validate_transition(ticket.status, target_status)
        old_status = ticket.status
        now = datetime.now(UTC)
        ticket.status = validated_target.value
        ticket.version += 1
        ticket.updated_at = now

        self.session.add(
            TicketHistory(
                id=uuid.uuid4(),
                org_id=org_id,
                ticket_id=ticket.id,
                type="ticket.status_changed",
                payload={
                    "from_status": old_status,
                    "to_status": validated_target.value,
                    "actor_id": str(actor_id),
                },
                created_at=now,
            )
        )
        add_outbox_event(
            self.session,
            org_id=org_id,
            event_type="ticket.status_changed",
            aggregate_type="ticket",
            aggregate_id=ticket.id,
            payload={
                "ticket_id": str(ticket.id),
                "org_id": str(org_id),
                "from_status": old_status,
                "to_status": validated_target.value,
            },
        )
        await self.session.commit()
        await self.session.refresh(ticket)
        return ticket

    async def add_comment(
        self,
        *,
        org_id: uuid.UUID,
        ticket_id: uuid.UUID,
        author_id: uuid.UUID,
        author_role: str,
        body: str,
    ) -> TicketComment:
        ticket = await self.get_ticket(
            org_id=org_id,
            ticket_id=ticket_id,
            user_id=author_id,
            role=author_role,
        )
        now = datetime.now(UTC)
        comment = TicketComment(
            id=uuid.uuid4(),
            org_id=org_id,
            ticket_id=ticket.id,
            author_id=author_id,
            body=body,
            created_at=now,
        )
        self.session.add(comment)
        self.session.add(
            TicketHistory(
                id=uuid.uuid4(),
                org_id=org_id,
                ticket_id=ticket.id,
                type="ticket.comment_added",
                payload={"comment_id": str(comment.id), "author_id": str(author_id)},
                created_at=now,
            )
        )
        add_outbox_event(
            self.session,
            org_id=org_id,
            event_type="ticket.comment_added",
            aggregate_type="ticket",
            aggregate_id=ticket.id,
            payload={
                "ticket_id": str(ticket.id),
                "org_id": str(org_id),
                "comment_id": str(comment.id),
                "author_id": str(author_id),
            },
        )
        await self.session.commit()
        await self.session.refresh(comment)
        return comment

    async def list_comments(
        self,
        *,
        org_id: uuid.UUID,
        ticket_id: uuid.UUID,
        user_id: uuid.UUID,
        role: str,
    ) -> list[TicketComment]:
        await self.get_ticket(
            org_id=org_id,
            ticket_id=ticket_id,
            user_id=user_id,
            role=role,
        )
        stmt = (
            select(TicketComment)
            .where(TicketComment.org_id == org_id, TicketComment.ticket_id == ticket_id)
            .order_by(TicketComment.created_at.asc(), TicketComment.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def get_history(
        self,
        *,
        org_id: uuid.UUID,
        ticket_id: uuid.UUID,
        user_id: uuid.UUID,
        role: str,
    ) -> list[TicketHistory]:
        await self.get_ticket(
            org_id=org_id,
            ticket_id=ticket_id,
            user_id=user_id,
            role=role,
        )
        stmt = (
            select(TicketHistory)
            .where(TicketHistory.org_id == org_id, TicketHistory.ticket_id == ticket_id)
            .order_by(TicketHistory.created_at.asc(), TicketHistory.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())
