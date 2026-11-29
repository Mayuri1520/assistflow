# AssistFlow — Architecture & Demo Walkthrough Diagrams

Use these diagrams for the **3-minute architecture walkthrough** in your demo video.

---

## 1. High-Level System Architecture

```mermaid
flowchart LR
    C["Clients\n(Customer / Agent / Admin)"]
    FE["frontend\nReact + Nginx (:3000)\nproxies /api/* + SSE"]
    API["api (N replicas)\nFastAPI · Stateless\nAsync HTTP + SSE (:8000)"]
    PG["PostgreSQL 16 + pgvector\ntickets · comments · history\noutbox_events · idempotency_keys\nkb_chunks (HNSW 384-dim)"]
    RD["Redis 7\nStreams (assistflow:events)\nPub/Sub (org_events:org_id)\nLua Rate Limit · Cache"]
    WK["worker (N replicas)\n1. Outbox Relay (SKIP LOCKED)\n2. Stream Consumer (Triage + KB)\n3. SLA Scanner (SKIP LOCKED)\nMetrics (:9100)"]
    LLM["LLM & Embeddings\nmock (default, offline)\nOR Gemini / OpenAI"]

    C -->|"HTTP / SSE"| FE
    FE -->|"Proxy /api/*"| API
    C -.->|"Direct API /docs"| API
    API -->|"Same TX: data + outbox"| PG
    API -->|"Rate limit · Cache · Pub/Sub"| RD
    WK -->|"Poll outbox & SLA"| PG
    WK -->|"XADD · XREADGROUP · PUBLISH"| RD
    RD -->|"Pub/Sub fan-out"| API
    WK -->|"Triage / Embed"| LLM
    API -->|"RAG Suggested Reply"| LLM
```

### 3-Minute Talking Points for Diagram 1
1. **Entry (`frontend` → `api`):** Stateless FastAPI (`asyncpg` + SQLAlchemy 2.0 async), so we can scale `api` horizontally without sticky sessions.
2. **Never block on AI (`api` → `PG`):** Creating a ticket commits the `tickets` row + `outbox_events` row in **one ACID transaction** and returns `201` immediately.
3. **Why Outbox (`PG` → `worker` → `RD`):** We never publish directly to Redis inside an HTTP handler—if Redis is down or the DB rolls back, events would be lost or ghosted.
4. **3 Worker Loops (`worker`):** Outbox relay (`SKIP LOCKED`), Stream consumer (idempotent via `processed_events`, retries + DLQ), and SLA scanner (`SKIP LOCKED`, emits `ticket.sla_breached` once even with 3 workers).
5. **Real-Time Fan-Out (`RD` Pub/Sub → `api` → `C`):** Worker publishes to `org_events:{org_id}`, so all `api` replicas push live SSE updates to connected agents in that org.

---

## 2. End-to-End Request Path: Ticket Create → Triage → Live SSE

```mermaid
sequenceDiagram
    participant Cust as Customer
    participant API as api (FastAPI)
    participant PG as PostgreSQL 16
    participant Relay as worker: Outbox Relay
    participant RD as Redis 7 (Streams + Pub/Sub)
    participant Cons as worker: Stream Consumer
    participant LLM as LLM (Mock / Gemini)
    participant Ag as Agent (SSE Live)

    Cust->>API: POST /api/v1/tickets (Idempotency-Key)
    API->>PG: BEGIN TX
    API->>PG: INSERT idempotency_keys (ON CONFLICT DO NOTHING)
    API->>PG: INSERT tickets + ticket_history
    API->>PG: INSERT outbox_events (ticket.created)
    API->>PG: COMMIT
    API-->>Cust: 201 Created (instant, no LLM wait)

    Relay->>PG: SELECT outbox WHERE published_at IS NULL FOR UPDATE SKIP LOCKED
    Relay->>RD: XADD assistflow:events (ticket.created)
    Relay->>RD: PUBLISH org_events:{org_id}
    Relay->>PG: UPDATE outbox_events SET published_at = now()
    RD-->>API: Pub/Sub push
    API-->>Ag: SSE event: ticket.created

    Cons->>RD: XREADGROUP assistflow:events
    Cons->>PG: INSERT processed_events (idempotency guard)
    Cons->>LLM: triage_ticket(subject, body)
    LLM-->>Cons: {category, priority, sentiment, confidence}
    Cons->>PG: UPDATE ticket + sla_due_at + INSERT outbox (ticket.triaged)
    Cons->>RD: XACK

    Relay->>RD: XADD + PUBLISH (ticket.triaged)
    RD-->>API: Pub/Sub push
    API-->>Ag: SSE event: ticket.triaged
```

---

## 3. Claim Concurrency & Agent Capacity (≤ 5 Active Tickets)

```mermaid
sequenceDiagram
    participant A1 as Agent 1
    participant A2 as Agent 2
    participant API as api
    participant PG as PostgreSQL

    A1->>API: POST /tickets/{id}/claim
    A2->>API: POST /tickets/{id}/claim

    API->>PG: BEGIN TX (A1)
    API->>PG: pg_advisory_xact_lock(hashtext(agent_id))
    API->>PG: SELECT ticket FOR UPDATE (A1) -> status=open
    API->>PG: COUNT active tickets for A1 (< 5)
    API->>PG: UPDATE ticket SET status=in_progress, assignee=A1, version=v+1
    API->>PG: COMMIT (releases locks)
    API-->>A1: 200 OK

    Note over PG: A2 now acquires row lock
    API->>PG: SELECT ticket FOR UPDATE (A2) -> already in_progress
    API->>PG: ROLLBACK
    API-->>A2: 409 TICKET_ALREADY_CLAIMED
```
