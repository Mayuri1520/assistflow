import pytest

from core.exceptions import ValidationDomainError
from domain.ticket_state_machine import TicketStatus, can_transition, validate_transition


@pytest.mark.parametrize(
    ("src", "dst"),
    [
        (TicketStatus.OPEN, TicketStatus.IN_PROGRESS),
        (TicketStatus.IN_PROGRESS, TicketStatus.WAITING_ON_CUSTOMER),
        (TicketStatus.WAITING_ON_CUSTOMER, TicketStatus.IN_PROGRESS),
        (TicketStatus.IN_PROGRESS, TicketStatus.RESOLVED),
        (TicketStatus.WAITING_ON_CUSTOMER, TicketStatus.RESOLVED),
        (TicketStatus.RESOLVED, TicketStatus.IN_PROGRESS),
        (TicketStatus.RESOLVED, TicketStatus.CLOSED),
    ],
)
def test_allowed_transitions(src: TicketStatus, dst: TicketStatus) -> None:
    assert can_transition(src, dst) is True
    assert validate_transition(src, dst) == dst


@pytest.mark.parametrize(
    ("src", "dst"),
    [
        (TicketStatus.OPEN, TicketStatus.RESOLVED),
        (TicketStatus.OPEN, TicketStatus.CLOSED),
        (TicketStatus.OPEN, TicketStatus.WAITING_ON_CUSTOMER),
        (TicketStatus.IN_PROGRESS, TicketStatus.OPEN),
        (TicketStatus.IN_PROGRESS, TicketStatus.CLOSED),
        (TicketStatus.CLOSED, TicketStatus.OPEN),
        (TicketStatus.CLOSED, TicketStatus.IN_PROGRESS),
        ("open", "nonexistent"),
    ],
)
def test_disallowed_transitions(src: str, dst: str) -> None:
    assert can_transition(src, dst) is False
    with pytest.raises(ValidationDomainError) as exc_info:
        validate_transition(src, dst)
    assert exc_info.value.status_code == 422
    assert exc_info.value.code == "INVALID_TRANSITION"
