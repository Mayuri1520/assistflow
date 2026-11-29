from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import Depends, Header, Request
from redis.asyncio import Redis

from core.config import get_settings
from core.exceptions import ForbiddenError, RateLimitExceededError, UnauthorizedError
from core.rate_limit import check_rate_limit
from core.security import TokenPayload, decode_access_token


def get_redis(request: Request) -> Redis:
    return request.app.state.redis  # type: ignore[no-any-return]


async def get_current_user(
    authorization: str | None = Header(default=None),
    redis: Redis = Depends(get_redis),
) -> TokenPayload:
    if not authorization or not authorization.startswith("Bearer "):
        raise UnauthorizedError("Missing or invalid Authorization header", code="UNAUTHORIZED")
    token = authorization.removeprefix("Bearer ").strip()
    user = decode_access_token(token)

    settings = get_settings()
    allowed, retry_after = await check_rate_limit(
        redis=redis,
        scope="api",
        user_id=str(user.sub),
        limit=settings.api_rate_limit_per_minute,
        window_seconds=60,
    )
    if not allowed:
        raise RateLimitExceededError(retry_after=retry_after)
    return user


def require_roles(*roles: str) -> Callable[..., Coroutine[Any, Any, TokenPayload]]:
    async def _dependency(user: TokenPayload = Depends(get_current_user)) -> TokenPayload:
        if user.role not in roles:
            raise ForbiddenError("Insufficient permissions for this action", code="FORBIDDEN")
        return user

    return _dependency
