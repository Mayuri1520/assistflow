# ADR 0001 — Transactional Outbox Pattern for Event Publishing

**Date:** 2024-01-01  
**Status:** Accepted

---

## Context

AssistFlow must emit domain events (e.g. `ticket.created`, `ticket.triaged`, `ticket.sla_breached`) reliably. These events drive the AI triage pipeline, KB indexing, SLA scanning, and real-time SSE notifications.

The naive approach would be to publish to Redis Streams directly inside the HTTP request handler, after the database write. This is tempting because it is simple.

---

## Decision

We use the **transactional outbox pattern**:

1. The state change (e.g. INSERT ticket) and an `outbox_events` row are written **in the same database transaction**.
2. A separate `outbox_relay` job (running in the worker) polls for unpublished outbox rows using `SELECT … FOR UPDATE SKIP LOCKED`, XADDs them to Redis Streams, and marks them `published_at = now()`.

---

## Why Not Publish Directly to Redis in the Request?

If we write to Postgres and then publish to Redis in a request handler:

| Failure point | Result |
|---|---|
| Redis down / network error | Event lost. Ticket is created but never triaged. |
| App crash between DB commit and Redis publish | Same: event lost silently. |
| Transaction rolls back after Redis publish | Event published for a ticket that was never created → ghost event. |

None of these failures are recoverable without the outbox pattern.

The outbox guarantees: **if the ticket exists in the DB, its `ticket.created` event will eventually be published to Redis** (at-least-once). The relay is idempotent because we check `published_at IS NULL`.

---

## Consequences

- **Pro**: Events are never lost, even if Redis is temporarily down.
- **Pro**: The API request handler is fast (no Redis call in the hot path).
- **Con**: Events are delivered with a small lag (relay poll interval, default 1 s).
- **Con**: Extra table (`outbox_events`) and background job complexity.

This trade-off is acceptable. Eventual delivery within seconds is fine for support ticket workflows.
