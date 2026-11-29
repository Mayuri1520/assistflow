# ADR 0003 — HNSW Index and Tenant-Filtered Vector Search

**Date:** 2024-01-01  
**Status:** Accepted

---

## Context

AssistFlow stores KB article chunks as 384-dimensional embedding vectors in `pgvector`. The RAG suggested-reply endpoint performs approximate nearest-neighbour (ANN) search to retrieve the top-k most relevant chunks for a ticket.

Two requirements conflict:
1. **Performance**: ANN search over millions of vectors must be fast (< 100 ms).
2. **Tenant isolation**: a user must only see chunks from their own organisation. This is a security requirement.

---

## Decision

We use a **single HNSW index** on `kb_chunks.embedding` with `vector_cosine_ops`, combined with a **WHERE filter on `org_id`** applied before the ANN query.

```sql
SELECT chunk_id, article_id, content,
       1 - (embedding <=> :query_vec) AS score
FROM kb_chunks
WHERE org_id = :org_id
ORDER BY embedding <=> :query_vec
LIMIT :k
```

The HNSW index is created with `m = 16, ef_construction = 64`. These are the pgvector defaults and provide a good recall/speed balance for < 10 M vectors.

---

## Why HNSW Over IVFFlat?

| Property | HNSW | IVFFlat |
|---|---|---|
| Index build | Slower | Faster |
| Query time | Fast, predictable | Depends on `nprobe` |
| Recall | 95%+ at ef=64 | Needs tuning |
| Maintenance | None after build | Re-train nlist when dataset grows |
| Memory | Higher | Lower |

For a dataset that grows incrementally (new articles added), HNSW avoids the need to periodically re-train the IVFFlat index, which simplifies operations.

---

## Tenant Isolation + ANN Interaction

pgvector (≥ 0.5) uses the HNSW index even with a `WHERE` clause on other columns, as long as the query planner estimates the filter selectivity correctly. For small tenants (<1 k chunks), the planner may fall back to a sequential scan — this is acceptable and actually faster for small result sets.

For the large tenant case (up to 800 k chunks = 40% of 2 M), the HNSW index scan with an org_id post-filter works correctly. At extreme scale (> 10 M chunks), consider sharding: one HNSW index per tenant, stored in separate tables. This is documented in DESIGN.md §6.

---

## Consequences

- **Pro**: Tenant isolation is enforced at the SQL layer (WHERE clause), not in application code. It cannot be bypassed by a bug in the router.
- **Pro**: One index serves all tenants, reducing operational complexity.
- **Con**: For very skewed tenant distributions, the HNSW index may scan through many non-matching nodes before finding k results. Mitigation: per-tenant sub-indexes at scale.
- **Con**: Adding or removing chunks does not invalidate the HNSW index; pgvector handles incremental inserts but performance may degrade if many deletions occur. Re-index with `REINDEX INDEX CONCURRENTLY` periodically.
