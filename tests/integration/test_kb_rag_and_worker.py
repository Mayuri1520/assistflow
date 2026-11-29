import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from redis.asyncio import Redis
from sqlalchemy import update

from app.db.models import Ticket
from app.db.session import get_session_factory
from core.config import get_settings
from tests.integration.conftest import login_as
from worker.worker.consumers.stream_consumer import (
    STREAM_KEY,
    ensure_consumer_group,
    process_stream_message,
)
from worker.worker.jobs.outbox_relay import relay_once
from worker.worker.jobs.sla_scanner import scan_sla_once


@pytest.mark.asyncio
async def test_kb_search_and_suggested_reply_and_streaming(client: AsyncClient) -> None:
    agent = await login_as(client, "agent1@acme.test")
    c1 = await login_as(client, "customer1@acme.test")

    search = await client.get(
        "/api/v1/kb/search?q=refund+duplicate+charge&k=3",
        headers={"Authorization": f"Bearer {agent['access_token']}"},
    )
    assert search.status_code == 200
    items = search.json()["items"]
    assert len(items) > 0

    t_resp = await client.post(
        "/api/v1/tickets",
        headers={
            "Authorization": f"Bearer {c1['access_token']}",
            "Idempotency-Key": f"rag-{uuid.uuid4()}",
        },
        json={"subject": "Urgent refund", "body": "I was charged twice on my invoice"},
    )
    assert t_resp.status_code == 201
    ticket_id = t_resp.json()["id"]

    reply = await client.post(
        f"/api/v1/tickets/{ticket_id}/suggested-reply",
        headers={"Authorization": f"Bearer {agent['access_token']}"},
    )
    assert reply.status_code == 200
    body = reply.json()
    assert len(body["citations"]) > 0
    assert body["model"] == "mock-assistflow-v1"

    stream_reply = await client.post(
        f"/api/v1/tickets/{ticket_id}/suggested-reply",
        headers={
            "Authorization": f"Bearer {agent['access_token']}",
            "Accept": "text/event-stream",
        },
    )
    assert stream_reply.status_code == 200
    assert "text/event-stream" in stream_reply.headers["content-type"]
    assert "event: done" in stream_reply.text


@pytest.mark.asyncio
async def test_worker_triage_and_sla_breach_exactly_once(client: AsyncClient) -> None:
    c1 = await login_as(client, "customer1@acme.test")
    agent = await login_as(client, "agent1@acme.test")

    t_resp = await client.post(
        "/api/v1/tickets",
        headers={
            "Authorization": f"Bearer {c1['access_token']}",
            "Idempotency-Key": f"triage-{uuid.uuid4()}",
        },
        json={"subject": "Urgent app crash", "body": "The app is not working and I am angry"},
    )
    assert t_resp.status_code == 201
    ticket_id = t_resp.json()["id"]

    settings = get_settings()
    redis = Redis.from_url(settings.redis_url, decode_responses=False)
    factory = get_session_factory()
    try:
        await ensure_consumer_group(redis)
        async with factory() as session:
            while await relay_once(session, redis) > 0:
                pass

        while True:
            entries = await redis.xreadgroup(
                groupname="workers",
                consumername="test-worker",
                streams={STREAM_KEY: ">"},
                count=50,
            )
            if not entries:
                break
            for _stream, messages in entries:
                for msg_id_raw, fields in messages:
                    msg_id = (
                        msg_id_raw.decode("utf-8") if isinstance(msg_id_raw, bytes) else msg_id_raw
                    )
                    async with factory() as session:
                        await process_stream_message(session, redis, msg_id, fields)

        # Verify ticket was triaged
        fetched = await client.get(
            f"/api/v1/tickets/{ticket_id}",
            headers={"Authorization": f"Bearer {agent['access_token']}"},
        )
        assert fetched.status_code == 200
        t_data = fetched.json()
        assert t_data["triage"]["status"] == "done"
        assert t_data["triage"]["category"] == "technical"
        assert t_data["triage"]["priority"] == "urgent"
        assert t_data["triage"]["sentiment"] == "negative"

        # Force SLA due_at into the past and verify scan_sla_once emits exactly once
        async with factory() as session:
            await session.execute(
                update(Ticket)
                .where(Ticket.id == uuid.UUID(ticket_id))
                .values(sla_due_at=datetime.now(UTC) - timedelta(minutes=5))
            )
            await session.commit()

        async with factory() as session:
            breached_first = await scan_sla_once(session)
            assert breached_first >= 1
        async with factory() as session:
            breached_second = await scan_sla_once(session)
            assert breached_second == 0
    finally:
        await redis.aclose()


@pytest.mark.asyncio
async def test_ai_rate_limiting(client: AsyncClient) -> None:
    agent = await login_as(client, "agent5@acme.test")
    c1 = await login_as(client, "customer1@acme.test")

    t_resp = await client.post(
        "/api/v1/tickets",
        headers={
            "Authorization": f"Bearer {c1['access_token']}",
            "Idempotency-Key": f"rl-{uuid.uuid4()}",
        },
        json={"subject": "Rate limit check", "body": "Need refund info"},
    )
    ticket_id = t_resp.json()["id"]

    settings = get_settings()
    got_429 = False
    for _ in range(settings.ai_rate_limit_per_minute + 2):
        r = await client.post(
            f"/api/v1/tickets/{ticket_id}/suggested-reply",
            headers={"Authorization": f"Bearer {agent['access_token']}"},
        )
        if r.status_code == 429:
            assert "Retry-After" in r.headers
            assert r.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
            got_429 = True
            break
    assert got_429 is True
