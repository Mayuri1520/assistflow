# AssistFlow

> **Video demo:** _[link to be added before submission]_

AI-powered, multi-tenant B2C customer support backend (plus a bonus React live-queue dashboard) built with **FastAPI**, **SQLAlchemy 2.0 async**, **PostgreSQL 16 + `pgvector` (HNSW)**, **Redis 7**, and **Docker Compose**.

---

## Quick Start (Zero Config, Zero API Keys)

```bash
git clone <your-repo-url>
cd assistflow
docker compose up --build
```

- **React Dashboard (Bonus):** `http://localhost:3000`
- **API & OpenAPI Docs:** `http://localhost:8000/docs`
- **Health & Metrics:** `http://localhost:8000/health/ready` | `http://localhost:8000/metrics`

No `.env` file is required. All environment variables have safe defaults via `${VAR:-default}` and are documented in [`.env.example`](.env.example).

---

## Demo Credentials

Password for all seeded users: **`Passw0rd!`**

| Org | Email | Role |
|---|---|---|
| `acme` | `admin@acme.test` | `admin` |
| `acme` | `agent1@acme.test` … `agent5@acme.test` | `agent` |
| `acme` | `customer1@acme.test`, `customer2@acme.test` | `customer` |
| `globex` | `admin@globex.test` | `admin` |
| `globex` | `agent1@globex.test` | `agent` |
| `globex` | `customer1@globex.test` | `customer` |

Startup automatically seeds **10 indexed KB articles** for `acme`, **2 indexed KB articles** for `globex`, and open unassigned sample tickets idempotently.

---

## Running Tests & Quality Checks

```bash
# Run full unit + integration test suite (real Postgres + Redis, with coverage)
docker compose run --rm tests
```

Development hot-reload mode:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build
```

---

## Switching to a Real LLM Provider

By default, AssistFlow runs offline with `LLM_PROVIDER=mock` and `EMBEDDING_PROVIDER=mock` (deterministic keyword triage + 384-dim feature-hash embeddings).

### Google Gemini (OpenAI-compatible endpoint)

Create a local `.env` (git-ignored) or pass env vars:

```env
LLM_PROVIDER=openai
EMBEDDING_PROVIDER=mock
OPENAI_API_KEY=your_gemini_api_key
OPENAI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai
OPENAI_MODEL=gemini-flash-lite-latest
```

*(Note: Keep `EMBEDDING_PROVIDER=mock` unless re-indexing the DB, because `kb_chunks.embedding` is `Vector(384)` and seeded articles are indexed with 384-dim vectors.)*

### OpenAI / Local Ollama

```bash
# OpenAI
LLM_PROVIDER=openai OPENAI_API_KEY=sk-... OPENAI_MODEL=gpt-4o-mini docker compose up --build

# Local Ollama
LLM_PROVIDER=openai OPENAI_API_KEY=ollama \
  OPENAI_BASE_URL=http://host.docker.internal:11434/v1 \
  OPENAI_MODEL=llama3.2 docker compose up --build
```

---

## Architecture Summary

See [`docs/diagrams/architecture.md`](docs/diagrams/architecture.md) for the full system & sequence diagrams, [`DESIGN.md`](DESIGN.md) for production-scale architecture, and [`docs/adr/`](docs/adr) for Architecture Decision Records.

- **Independently deployable services:**
  - `api` (`app/main.py`) — Stateless async FastAPI server (HTTP + SSE). Never blocks on LLM calls during ticket intake.
  - `worker` (`worker/worker/main.py`) — Runs 3 async loops (outbox relay, Redis Streams consumer for AI triage & KB indexing, and SLA scanner) plus internal `/metrics` & `/health` on port `9100`.
  - `migrate` — One-shot Alembic migration + idempotent `app.seed`.
  - `frontend` — React + Vite dashboard served via unprivileged Nginx (proxies `/api/` and SSE to `api:8000`).
- **Transactional Outbox:** State changes and `outbox_events` rows are committed in the **same Postgres transaction**. The worker's `outbox_relay` (`FOR UPDATE SKIP LOCKED`) publishes to Redis Streams (`assistflow:events`) and Redis Pub/Sub (`org_events:{org_id}`). See [ADR 0001](docs/adr/0001-transactional-outbox.md).
- **Tenant Isolation:** Every query is scoped by `org_id` extracted from the verified JWT. Wrong-tenant or unauthorized-customer reads return `404`; forbidden role actions return `403`.

---

## Concurrency & Reliability Guarantees

| Mechanism | Implementation |
|---|---|
| **Idempotent ticket intake** | `INSERT … ON CONFLICT DO NOTHING` on `idempotency_keys`; concurrent duplicates poll until the original ticket commits (`409` on payload mismatch or in-progress timeout) |
| **Claim race & agent capacity** | `pg_advisory_xact_lock(hashtext(agent_id))` + `SELECT … FOR UPDATE` on ticket row + atomic active-count check (`≤ MAX_ACTIVE_TICKETS_PER_AGENT`, default `5`) |
| **Optimistic locking** | Integer `version` column checked on `PATCH /api/v1/tickets/{id}` (`409` on stale version, `422` on invalid state-machine transition) |
| **SLA exactly-once** | `SELECT … FOR UPDATE SKIP LOCKED` where `sla_breached_at IS NULL`; sets `sla_breached_at` and writes outbox event in one transaction (safe under `--scale worker=3`) |
| **Consumer idempotency & DLQ** | `ProcessedEvent` deduplication table; retries with exponential backoff + jitter; poison messages moved to DLQ after `EVENT_MAX_ATTEMPTS` |
| **Rate limiting** | Atomic Redis Lua sliding-window limiter (`AI_RATE_LIMIT_PER_MINUTE=10` on `/suggested-reply`, `API_RATE_LIMIT_PER_MINUTE=120` general; returns `429` + `Retry-After`) |

---

## Design Decisions

- **Shared root package (`pyproject.toml` + `uv.lock`)** with separate Dockerfiles for `api` and `worker` ([ADR 0002](docs/adr/0002-shared-package.md)).
- **Single `pgvector` HNSW index** (`vector_cosine_ops`, `m=16, ef_construction=64`) with SQL `WHERE org_id = ...` pre-filtering ([ADR 0003](docs/adr/0003-vector-search.md)).
- **Keyset pagination** (`created_at DESC, id DESC`) for `O(1)` cursor paging with no `OFFSET`.
- **Additional UI endpoint:** Added `GET /api/v1/tickets/{id}/comments` (tenant- and role-scoped) so the React dashboard displays full comment threads cleanly.

---

## Known Gaps / Limitations

- **SSE `Last-Event-ID` replay:** Not yet implemented; reconnecting clients resume live events without backfilling missed ones (outbox replay design is covered in `DESIGN.md`).
- **PII redaction:** Ticket text uses `<ticket_data>` prompt-injection delimiters, but PII redaction before external LLM calls is not implemented.
- **Bonus items not implemented:** Agentic assistant (`/agent-run`), OpenTelemetry + Jaeger, Grafana dashboard, hybrid `tsvector` search, RAG eval script, Kubernetes manifests, k6/Locust load tests.
- **Video demo:** Pending recording and link insertion above.

---

## Time Spent

| Area | Hours |
|---|---|
| Docker, Compose, CI setup | ~3 |
| DB schema, Alembic migrations, seed data | ~2 |
| Core (auth/JWT/Argon2, logging, Redis rate limit, Prometheus) | ~2 |
| Ticket intake, idempotency, claim concurrency, state machine | ~4 |
| AI providers (mock + OpenAI/Gemini), triage pipeline, RAG + SSE | ~6 |
| SLA engine, outbox relay, worker consumers | ~3 |
| React + Vite dashboard + Nginx proxy | ~3 |
| Unit & integration tests | ~4 |
| Documentation (`README.md`, `DESIGN.md`, ADRs, diagrams) | ~2 |
| **Total** | **~29** |
