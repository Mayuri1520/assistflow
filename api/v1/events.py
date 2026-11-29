import asyncio
import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from redis.asyncio import Redis

from api.v1.deps import get_redis, require_roles
from core.security import TokenPayload

router = APIRouter(prefix="/api/v1/events", tags=["events"])


@router.get("/stream")
async def stream_events(
    request: Request,
    user: TokenPayload = Depends(require_roles("agent", "admin")),
    redis: Redis = Depends(get_redis),
) -> StreamingResponse:
    channel = f"org_events:{user.org_id}"

    async def event_generator() -> AsyncIterator[str]:
        pubsub = redis.pubsub()
        await pubsub.subscribe(channel)
        try:
            yield ": connected\n\n"
            loop = asyncio.get_running_loop()
            last_heartbeat = loop.time()

            while True:
                if await request.is_disconnected():
                    break
                msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
                if msg is not None and msg.get("type") == "message":
                    raw_data = msg["data"]
                    if isinstance(raw_data, bytes):
                        raw_data = raw_data.decode("utf-8")
                    parsed = json.loads(raw_data)
                    event_type = parsed.get("event_type", "domain.event")
                    payload = parsed.get("payload", parsed)
                    yield f"event: {event_type}\ndata: {json.dumps(payload)}\n\n"
                    last_heartbeat = loop.time()
                elif loop.time() - last_heartbeat >= 10.0:
                    yield ": heartbeat\n\n"
                    last_heartbeat = loop.time()
        except asyncio.CancelledError:
            pass
        finally:
            await pubsub.unsubscribe(channel)
            await pubsub.aclose()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
