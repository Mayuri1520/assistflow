from collections.abc import AsyncIterator

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis

from app.db.session import dispose_engine
from app.main import app
from core.config import get_settings


@pytest_asyncio.fixture
async def client() -> AsyncIterator[AsyncClient]:
    settings = get_settings()
    redis = Redis.from_url(settings.redis_url, decode_responses=False)
    app.state.redis = redis
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as ac:
            yield ac
    finally:
        await redis.aclose()
        await dispose_engine()


async def login_as(client: AsyncClient, email: str, password: str = "Passw0rd!") -> dict[str, str]:
    resp = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return resp.json()  # type: ignore[no-any-return]
