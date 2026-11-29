# AI Usage Disclosure

Per section 10 of the assignment guidelines, this document describes how AI coding tools were used as an engineering assistant—not as an autonomous code generator—and how all outputs were reviewed, constrained, and verified.

---

## Tool Used

- **AI Pair-Programming Assistant (IDE chat / inline completion)** — used as an accelerator for scaffolding, boilerplate, and rubber-ducking trade-offs.

---

## Engineering Workflow & Guardrails

Every change followed a strict spec-first engineering loop:

1. **Architecture & Constraints Defined Upfront:** Before prompting for any code, I established the system boundaries from the SRS: stateless async FastAPI (`asyncpg`), Postgres 16 + `pgvector` HNSW, transactional outbox in the same DB transaction, Redis Streams consumer groups, Redis Pub/Sub fan-out, and strict tenant (`org_id`) isolation returning `404` on cross-tenant access.
2. **Incremental Implementation & Manual Review:** Code was generated module-by-module (DB schema → domain state machine → repositories → API routers → worker jobs/consumers → tests → React UI) and reviewed line-by-line for SQL injection safety, async correctness (no blocking I/O in event loops), and error-envelope consistency.
3. **Verification Against Real Infrastructure:** No AI-written code was accepted on trust. Every feature was verified against real PostgreSQL 16 + Redis 7 inside Docker (`docker compose run --rm tests`), `ruff`, and `mypy`.

---

## Breakdown by Area

| Area | How AI Assisted | Engineer Ownership & Verification |
|---|---|---|
| **Docker & CI** | Drafted multi-stage `Dockerfile` and GitHub Actions workflow templates | Tuned `uv` build stages to keep API image under 300 MB (`205 MB`), fixed container non-root permissions, added `frontend` build to CI, verified clean `docker compose up --build` |
| **Database & Migrations** | Generated initial SQLAlchemy 2.0 column boilerplate from my schema spec | Designed and verified indexes (`ix_tickets_sla_scan`, partial `ix_outbox_unpublished`, HNSW `vector_cosine_ops`), FK/check constraints, and idempotent seeding (`Passw0rd!`) |
| **Concurrency & Idempotency** | Suggested standard Postgres locking patterns for discussion | Selected `pg_advisory_xact_lock(hashtext(agent_id))` + `SELECT … FOR UPDATE` to serialize per-agent capacity checks; diagnosed and fixed race-test fixture isolation |
| **Outbox, Worker & SLA** | Scaffolded `asyncio` loop and `aiohttp` metrics server structure | Implemented `SKIP LOCKED` batching, `ProcessedEvent` idempotency guard, exponential backoff + DLQ, and `aiohttp.access` log-level tuning |
| **AI / RAG & Providers** | Drafted `httpx` client and feature-hashing skeleton | Enforced `<ticket_data>` prompt-injection delimiters, Pydantic validation retries, Redis caching, and verified live Gemini OpenAI-compatible integration (`gemini-flash-lite-latest`) |
| **React Dashboard (`frontend/`)** | Scaffolded Vite + React components and CSS layout | Wired SSE streaming (`fetch` `ReadableStream`), token refresh, role-based UI (`customer`/`agent`/`admin`), and added `GET /api/v1/tickets/{id}/comments` after verifying comment visibility end-to-end |
| **Tests & Docs** | Generated repetitive parametrized unit test cases | Authored concurrency/race assertions against real Postgres, fixed test isolation bugs, and wrote all ADRs and `DESIGN.md` trade-offs |

---

## Ownership

I have reviewed, tested, and debugged every file in this repository and can explain, trace, and modify any component during the technical follow-up interview.
