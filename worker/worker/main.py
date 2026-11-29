import asyncio
import contextlib
import logging
import signal
import socket

from aiohttp import web
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from redis.asyncio import Redis

from app.db.session import dispose_engine, get_session_factory
from core.config import get_settings
from core.logging import configure_logging
from worker.worker.consumers.stream_consumer import (
    CONSUMER_GROUP,
    ensure_consumer_group,
    process_stream_message,
    update_consumer_lag,
)
from worker.worker.jobs.outbox_relay import STREAM_KEY, relay_once
from worker.worker.jobs.sla_scanner import scan_sla_once

logger = logging.getLogger(__name__)


async def _metrics_handler(_request: web.Request) -> web.Response:
    return web.Response(
        body=generate_latest(),
        headers={"Content-Type": CONTENT_TYPE_LATEST},
    )


async def _health_handler(_request: web.Request) -> web.Response:
    return web.json_response({"status": "ok"})


async def _outbox_loop(stop_event: asyncio.Event, redis: Redis) -> None:
    settings = get_settings()
    factory = get_session_factory()
    while not stop_event.is_set():
        try:
            async with factory() as session:
                count = await relay_once(session, redis)
            if count > 0:
                continue
        except Exception:
            logger.exception("Outbox relay iteration failed")
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop_event.wait(), timeout=settings.outbox_poll_interval_seconds)


async def _sla_loop(stop_event: asyncio.Event) -> None:
    settings = get_settings()
    factory = get_session_factory()
    while not stop_event.is_set():
        try:
            async with factory() as session:
                await scan_sla_once(session)
        except Exception:
            logger.exception("SLA scanner iteration failed")
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop_event.wait(), timeout=settings.sla_scan_interval_seconds)


async def _consumer_loop(stop_event: asyncio.Event, redis: Redis) -> None:
    factory = get_session_factory()
    consumer_name = f"{socket.gethostname()}-worker"
    await ensure_consumer_group(redis)

    while not stop_event.is_set():
        try:
            entries = await redis.xreadgroup(
                groupname=CONSUMER_GROUP,
                consumername=consumer_name,
                streams={STREAM_KEY: ">"},
                count=10,
                block=1000,
            )
            if entries:
                for _stream, messages in entries:
                    for msg_id_raw, fields in messages:
                        msg_id = (
                            msg_id_raw.decode("utf-8")
                            if isinstance(msg_id_raw, bytes)
                            else msg_id_raw
                        )
                        async with factory() as session:
                            await process_stream_message(session, redis, msg_id, fields)
            await update_consumer_lag(redis)
        except asyncio.CancelledError:
            break
        except Exception:
            logger.exception("Stream consumer iteration failed")
            await asyncio.sleep(1.0)


async def run_worker() -> None:
    settings = get_settings()
    configure_logging(service_name="worker", level=settings.log_level)

    redis = Redis.from_url(settings.redis_url, decode_responses=False)
    stop_event = asyncio.Event()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop_event.set)

    web_app = web.Application()
    web_app.router.add_get("/metrics", _metrics_handler)
    web_app.router.add_get("/health", _health_handler)
    runner = web.AppRunner(web_app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", settings.worker_metrics_port)
    await site.start()
    logger.info("Worker started; metrics listening on port %d", settings.worker_metrics_port)

    tasks = [
        asyncio.create_task(_outbox_loop(stop_event, redis)),
        asyncio.create_task(_sla_loop(stop_event)),
        asyncio.create_task(_consumer_loop(stop_event, redis)),
    ]

    await stop_event.wait()
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)

    await runner.cleanup()
    await redis.aclose()
    await dispose_engine()
    logger.info("Worker shut down cleanly")


if __name__ == "__main__":
    asyncio.run(run_worker())
