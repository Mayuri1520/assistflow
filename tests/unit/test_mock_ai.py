import math

import pytest

from repositories.ai.mock_provider import MockEmbeddingProvider, MockLLMProvider


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


@pytest.mark.asyncio
async def test_mock_triage_rules() -> None:
    llm = MockLLMProvider()

    r1 = await llm.triage_ticket("Urgent refund needed", "I was charged twice and I am angry")
    assert r1.result.category == "billing"
    assert r1.result.priority == "urgent"
    assert r1.result.sentiment == "negative"

    r2 = await llm.triage_ticket("App crash", "The app is not working after update")
    assert r2.result.category == "technical"
    assert r2.result.priority == "high"
    assert r2.result.sentiment == "neutral"

    r3 = await llm.triage_ticket("Password reset", "Cannot login to my account")
    assert r3.result.category == "account"
    assert r3.result.priority == "medium"

    r4 = await llm.triage_ticket("Delivery status", "Where is my shipping order?")
    assert r4.result.category == "shipping"

    r5 = await llm.triage_ticket("Hello", "Just a general question")
    assert r5.result.category == "general"


@pytest.mark.asyncio
async def test_mock_embeddings_dimension_and_similarity() -> None:
    emb = MockEmbeddingProvider()
    v1 = await emb.embed("refund duplicate charge invoice")
    v2 = await emb.embed("duplicate charge refund policy")
    v3 = await emb.embed("shipping delivery tracking package")

    assert len(v1) == 384
    norm = math.sqrt(sum(x * x for x in v1))
    assert math.isclose(norm, 1.0, rel_tol=1e-5)
    assert _cosine(v1, v2) > _cosine(v1, v3)


@pytest.mark.asyncio
async def test_mock_streaming_reply() -> None:
    llm = MockLLMProvider()
    chunks = [{"article_id": "a1", "chunk_id": "c1", "content": "Refunds take 3-5 days."}]
    tokens = [t async for t in llm.stream_reply("Refund", "Need refund", chunks)]
    joined = "".join(tokens)
    assert "Refunds take 3-5 days." in joined
    assert len(tokens) > 3
