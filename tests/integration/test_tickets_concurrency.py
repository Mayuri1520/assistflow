import asyncio
import uuid

import pytest
from httpx import AsyncClient

from tests.integration.conftest import login_as


@pytest.mark.asyncio
async def test_idempotent_ticket_creation_concurrency(client: AsyncClient) -> None:
    c1 = await login_as(client, "customer1@acme.test")
    idem_key = f"idem-concurrent-{uuid.uuid4()}"
    headers = {
        "Authorization": f"Bearer {c1['access_token']}",
        "Idempotency-Key": idem_key,
    }
    payload = {"subject": "Concurrent ticket", "body": "Testing idempotency under load"}

    responses = await asyncio.gather(
        *[client.post("/api/v1/tickets", headers=headers, json=payload) for _ in range(8)]
    )
    ticket_ids = {r.json()["id"] for r in responses if r.status_code == 201}
    assert len(ticket_ids) == 1
    assert all(r.status_code in (201, 409) for r in responses)

    # Different payload with same key -> 409
    conflict = await client.post(
        "/api/v1/tickets",
        headers=headers,
        json={"subject": "Different", "body": "Different body"},
    )
    assert conflict.status_code == 409


@pytest.mark.asyncio
async def test_claim_concurrency_and_agent_capacity(client: AsyncClient) -> None:
    c1 = await login_as(client, "customer1@acme.test")
    agents = [await login_as(client, f"agent{i}@acme.test") for i in range(1, 6)]

    # Create 1 ticket and have 5 agents race to claim it
    t_resp = await client.post(
        "/api/v1/tickets",
        headers={
            "Authorization": f"Bearer {c1['access_token']}",
            "Idempotency-Key": f"race-{uuid.uuid4()}",
        },
        json={"subject": "Claim race", "body": "Who gets this ticket?"},
    )
    assert t_resp.status_code == 201
    ticket_id = t_resp.json()["id"]

    claim_results = await asyncio.gather(
        *[
            client.post(
                f"/api/v1/tickets/{ticket_id}/claim",
                headers={"Authorization": f"Bearer {ag['access_token']}"},
            )
            for ag in agents
        ]
    )
    statuses = [r.status_code for r in claim_results]
    assert statuses.count(200) == 1
    assert statuses.count(409) == 4

    # Create 8 open tickets and have agent2 (or a fresh agent) claim all 8 concurrently
    # First resolve any ticket agent2 might have won above
    for r in claim_results:
        if r.status_code == 200 and r.json()["assignee_id"] is not None:
            # Find which agent won and resolve it so all agents start at 0 active
            winner_id = r.json()["assignee_id"]
            for ag in agents:
                me = (
                    await client.get(
                        "/api/v1/me",
                        headers={"Authorization": f"Bearer {ag['access_token']}"},
                    )
                ).json()
                if me["id"] == winner_id:
                    await client.patch(
                        f"/api/v1/tickets/{ticket_id}",
                        headers={"Authorization": f"Bearer {ag['access_token']}"},
                        json={"status": "resolved", "version": r.json()["version"]},
                    )

    # Ensure agents[0] starts with 0 active tickets even across repeated test runs
    agent1_me = (
        await client.get(
            "/api/v1/me",
            headers={"Authorization": f"Bearer {agents[0]['access_token']}"},
        )
    ).json()
    existing_active = (
        await client.get(
            f"/api/v1/tickets?assignee_id={agent1_me['id']}&status=in_progress&limit=100",
            headers={"Authorization": f"Bearer {agents[0]['access_token']}"},
        )
    ).json()["items"]
    for active_t in existing_active:
        await client.patch(
            f"/api/v1/tickets/{active_t['id']}",
            headers={"Authorization": f"Bearer {agents[0]['access_token']}"},
            json={"status": "resolved", "version": active_t["version"]},
        )

    eight_tickets = []
    for _ in range(8):
        tr = await client.post(
            "/api/v1/tickets",
            headers={
                "Authorization": f"Bearer {c1['access_token']}",
                "Idempotency-Key": f"cap-{uuid.uuid4()}",
            },
            json={"subject": "Capacity test", "body": "Testing max 5 active tickets"},
        )
        assert tr.status_code == 201
        eight_tickets.append(tr.json()["id"])

    cap_results = await asyncio.gather(
        *[
            client.post(
                f"/api/v1/tickets/{tid}/claim",
                headers={"Authorization": f"Bearer {agents[0]['access_token']}"},
            )
            for tid in eight_tickets
        ]
    )
    cap_statuses = [r.status_code for r in cap_results]
    assert cap_statuses.count(200) == 5
    assert cap_statuses.count(409) == 3


@pytest.mark.asyncio
async def test_optimistic_locking_transitions_and_pagination(client: AsyncClient) -> None:
    c1 = await login_as(client, "customer1@acme.test")
    agent = await login_as(client, "agent2@acme.test")
    admin = await login_as(client, "admin@acme.test")

    t_resp = await client.post(
        "/api/v1/tickets",
        headers={
            "Authorization": f"Bearer {c1['access_token']}",
            "Idempotency-Key": f"opt-{uuid.uuid4()}",
        },
        json={"subject": "State machine test", "body": "Testing transitions"},
    )
    assert t_resp.status_code == 201
    t = t_resp.json()

    # Invalid transition open -> resolved -> 422
    bad_tr = await client.patch(
        f"/api/v1/tickets/{t['id']}",
        headers={"Authorization": f"Bearer {admin['access_token']}"},
        json={"status": "resolved", "version": t["version"]},
    )
    assert bad_tr.status_code == 422

    # Admin cannot claim (agent only -> 403)
    admin_claim = await client.post(
        f"/api/v1/tickets/{t['id']}/claim",
        headers={"Authorization": f"Bearer {admin['access_token']}"},
    )
    assert admin_claim.status_code == 403

    # Agent claims -> in_progress (version becomes 2)
    claimed = await client.post(
        f"/api/v1/tickets/{t['id']}/claim",
        headers={"Authorization": f"Bearer {agent['access_token']}"},
    )
    assert claimed.status_code == 200
    assert claimed.json()["version"] == 2

    # Stale version 1 -> 409
    stale = await client.patch(
        f"/api/v1/tickets/{t['id']}",
        headers={"Authorization": f"Bearer {admin['access_token']}"},
        json={"status": "resolved", "version": 1},
    )
    assert stale.status_code == 409

    # Valid transition in_progress -> resolved with version 2 -> 200
    resolved = await client.patch(
        f"/api/v1/tickets/{t['id']}",
        headers={"Authorization": f"Bearer {admin['access_token']}"},
        json={"status": "resolved", "version": 2},
    )
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "resolved"

    # Keyset pagination
    page1 = await client.get(
        "/api/v1/tickets?limit=2",
        headers={"Authorization": f"Bearer {admin['access_token']}"},
    )
    assert page1.status_code == 200
    data1 = page1.json()
    assert len(data1["items"]) == 2
    assert data1["next_cursor"] is not None

    page2 = await client.get(
        f"/api/v1/tickets?limit=2&cursor={data1['next_cursor']}",
        headers={"Authorization": f"Bearer {admin['access_token']}"},
    )
    assert page2.status_code == 200
    ids1 = {x["id"] for x in data1["items"]}
    ids2 = {x["id"] for x in page2.json()["items"]}
    assert ids1.isdisjoint(ids2)
