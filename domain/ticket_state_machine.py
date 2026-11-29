from enum import StrEnum

from core.exceptions import ValidationDomainError


class TicketStatus(StrEnum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    WAITING_ON_CUSTOMER = "waiting_on_customer"
    RESOLVED = "resolved"
    CLOSED = "closed"


ALLOWED_TRANSITIONS: dict[TicketStatus, frozenset[TicketStatus]] = {
    TicketStatus.OPEN: frozenset({TicketStatus.IN_PROGRESS}),
    TicketStatus.IN_PROGRESS: frozenset(
        {
            TicketStatus.WAITING_ON_CUSTOMER,
            TicketStatus.RESOLVED,
        }
    ),
    TicketStatus.WAITING_ON_CUSTOMER: frozenset(
        {
            TicketStatus.IN_PROGRESS,
            TicketStatus.RESOLVED,
        }
    ),
    TicketStatus.RESOLVED: frozenset(
        {
            TicketStatus.IN_PROGRESS,
            TicketStatus.CLOSED,
        }
    ),
    TicketStatus.CLOSED: frozenset(),
}


def can_transition(current: TicketStatus | str, target: TicketStatus | str) -> bool:
    try:
        cur = TicketStatus(current)
        tgt = TicketStatus(target)
    except ValueError:
        return False
    return tgt in ALLOWED_TRANSITIONS.get(cur, frozenset())


def validate_transition(current: TicketStatus | str, target: TicketStatus | str) -> TicketStatus:
    try:
        cur = TicketStatus(current)
    except ValueError as exc:
        raise ValidationDomainError(
            f"Unknown current status: {current}",
            code="INVALID_TRANSITION",
        ) from exc
    try:
        tgt = TicketStatus(target)
    except ValueError as exc:
        raise ValidationDomainError(
            f"Unknown target status: {target}",
            code="INVALID_TRANSITION",
        ) from exc

    if tgt not in ALLOWED_TRANSITIONS.get(cur, frozenset()):
        raise ValidationDomainError(
            f"Transition from '{cur.value}' to '{tgt.value}' is not allowed",
            code="INVALID_TRANSITION",
        )
    return tgt
