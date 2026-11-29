# ADR 0002 — Shared Python Package for API and Worker

**Date:** 2024-01-01  
**Status:** Accepted

---

## Context

The API and worker services need to share:
- Database models (`app/db/models.py`)
- Domain logic (`domain/ticket_state_machine.py`)
- Core utilities (`core/config.py`, `core/security.py`, `core/logging.py`, `core/metrics.py`)
- Repositories (`repositories/`)
- AI provider interfaces (`repositories/ai/`)

There are two ways to structure this:

**Option A**: Two separate Python packages with a third shared library published to a private registry.  
**Option B**: One `pyproject.toml` at the repo root with two Dockerfiles, each with a different entry point.

---

## Decision

We chose **Option B** (one package, two entry points).

The API entry point is `uvicorn app.main:app`. The worker entry point is `python -m worker.worker.main`.

Both `services/api/Dockerfile` and `worker/Dockerfile` copy the full repo root and install the same `pyproject.toml`.

---

## Rationale

| Concern | Option A (separate packages) | Option B (shared package) |
|---|---|---|
| Dependency management | Two lockfiles, risk of version drift | One `uv.lock`, always in sync |
| Developer experience | Must publish/update shared package on every change | Instant: edit shared code, rebuild image |
| Image size | Shared lib downloaded twice | Same; both images include all deps |
| Code sharing | Explicit, versioned | Implicit, same directory |
| Microservice independence | High | Low (tight coupling) |

For a take-home assignment timeline and a codebase of this size, Option B is significantly simpler. The coupling is acceptable because the API and worker are always deployed together and share the same Postgres schema.

If the services needed independent release cycles or different dependency sets, we would move to Option A.

---

## Consequences

- **Pro**: One `uv.lock`, one `pyproject.toml`, no package registry needed.
- **Pro**: Shared code changes take effect on next Docker build.
- **Con**: API and worker images are the same size even though the worker does not use FastAPI (FastAPI is still installed). Acceptable for now.
- **Con**: Tight coupling; splitting later would require extracting a shared lib.
