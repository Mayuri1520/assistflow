import uuid

import pytest
from httpx import AsyncClient

from tests.integration.conftest import login_as


@pytest.mark.asyncio
async def test_health_and_metrics(client: AsyncClient) -> None:
    live = await client.get("/health/live")
    assert live.status_code == 200

    ready = await client.get("/health/ready")
    assert ready.status_code == 200

    metrics = await client.get("/metrics")
    assert metrics.status_code == 200
    assert "http_request_duration_seconds" in metrics.text


@pytest.mark.asyncio
async def test_auth_login_refresh_rotation_and_reuse(client: AsyncClient) -> None:
    bad = await client.post(
        "/api/v1/auth/login",
        json={"email": "customer1@acme.test", "password": "wrong"},
    )
    assert bad.status_code == 401
    assert bad.json()["error"]["code"] == "INVALID_CREDENTIALS"

    tokens = await login_as(client, "customer1@acme.test")
    me = await client.get(
        "/api/v1/me",
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
    )
    assert me.status_code == 200
    assert me.json()["email"] == "customer1@acme.test"

    refreshed = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": tokens["refresh_token"]},
    )
    assert refreshed.status_code == 200
    new_tokens = refreshed.json()
    assert new_tokens["refresh_token"] != tokens["refresh_token"]

    # Reusing old refresh token must fail with 401
    reused = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": tokens["refresh_token"]},
    )
    assert reused.status_code == 401


@pytest.mark.asyncio
async def test_tenant_and_role_isolation(client: AsyncClient) -> None:
    c1_acme = await login_as(client, "customer1@acme.test")
    c2_acme = await login_as(client, "customer2@acme.test")
    agent_globex = await login_as(client, "agent1@globex.test")
    agent_acme = await login_as(client, "agent1@acme.test")

    created = await client.post(
        "/api/v1/tickets",
        headers={
            "Authorization": f"Bearer {c1_acme['access_token']}",
            "Idempotency-Key": f"iso-{uuid.uuid4()}",
        },
        json={"subject": "Isolation test", "body": "My billing invoice has an issue"},
    )
    assert created.status_code == 201
    ticket_id = created.json()["id"]

    # Customer 2 in same org -> 404
    r_c2 = await client.get(
        f"/api/v1/tickets/{ticket_id}",
        headers={"Authorization": f"Bearer {c2_acme['access_token']}"},
    )
    assert r_c2.status_code == 404

    # Agent in different org (globex) -> 404
    r_globex = await client.get(
        f"/api/v1/tickets/{ticket_id}",
        headers={"Authorization": f"Bearer {agent_globex['access_token']}"},
    )
    assert r_globex.status_code == 404

    # Customer calling /claim -> 403
    r_claim = await client.post(
        f"/api/v1/tickets/{ticket_id}/claim",
        headers={"Authorization": f"Bearer {c1_acme['access_token']}"},
    )
    assert r_claim.status_code == 403

    # Agent in same org can read -> 200
    r_agent = await client.get(
        f"/api/v1/tickets/{ticket_id}",
        headers={"Authorization": f"Bearer {agent_acme['access_token']}"},
    )
    assert r_agent.status_code == 200
