import hashlib
import math
import re
import time
from collections.abc import AsyncIterator

from repositories.ai.interfaces import (
    EmbeddingProvider,
    LLMProvider,
    LLMResponse,
    TriageLLMResponse,
    TriageResult,
)

EMBEDDING_DIM = 384
_TOKEN_RE = re.compile(r"[a-z0-9]+")

_BILLING_RE = re.compile(r"\b(refund|payment|charged|invoice)\b", re.IGNORECASE)
_TECH_RE = re.compile(r"\b(crash|error|bug)\b|not working", re.IGNORECASE)
_ACCOUNT_RE = re.compile(r"\b(password|login|account)\b", re.IGNORECASE)
_SHIPPING_RE = re.compile(r"\b(delivery|shipping|order)\b", re.IGNORECASE)

_URGENT_RE = re.compile(r"\b(urgent|asap|immediately)\b", re.IGNORECASE)
_HIGH_RE = re.compile(r"\b(crash|failed)\b|not working", re.IGNORECASE)

_NEGATIVE_RE = re.compile(
    r"\b(angry|terrible|worst|disappointed)\b|charged twice",
    re.IGNORECASE,
)


def _hash_token_to_vector(text: str, dim: int = EMBEDDING_DIM) -> list[float]:
    vec = [0.0] * dim
    tokens = _TOKEN_RE.findall(text.lower())
    if not tokens:
        vec[0] = 1.0
        return vec

    for tok in tokens:
        digest = hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(digest[:4], "big") % dim
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[idx] += sign

    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0.0:
        vec[0] = 1.0
        return vec
    return [v / norm for v in vec]


class MockEmbeddingProvider(EmbeddingProvider):
    async def embed(self, text: str) -> list[float]:
        return _hash_token_to_vector(text)

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        return [_hash_token_to_vector(t) for t in texts]


class MockLLMProvider(LLMProvider):
    model_name = "mock-assistflow-v1"

    async def triage_ticket(self, subject: str, body: str) -> TriageLLMResponse:
        start = time.perf_counter()
        combined = f"{subject} {body}"

        if _BILLING_RE.search(combined):
            category = "billing"
        elif _TECH_RE.search(combined):
            category = "technical"
        elif _ACCOUNT_RE.search(combined):
            category = "account"
        elif _SHIPPING_RE.search(combined):
            category = "shipping"
        else:
            category = "general"

        if _URGENT_RE.search(combined):
            priority = "urgent"
        elif _HIGH_RE.search(combined):
            priority = "high"
        else:
            priority = "medium"

        sentiment = "negative" if _NEGATIVE_RE.search(combined) else "neutral"

        confidence = 0.92 if category != "general" or priority != "medium" else 0.78
        latency_ms = max(1, int((time.perf_counter() - start) * 1000))

        return TriageLLMResponse(
            result=TriageResult(
                category=category,  # type: ignore[arg-type]
                priority=priority,  # type: ignore[arg-type]
                sentiment=sentiment,  # type: ignore[arg-type]
                confidence=confidence,
            ),
            model=self.model_name,
            prompt_tokens=max(1, len(combined.split())),
            completion_tokens=16,
            latency_ms=latency_ms,
        )

    def _build_reply_text(self, subject: str, chunks: list[dict[str, str]]) -> str:
        if not chunks:
            return (
                f"Thank you for contacting support regarding '{subject}'. "
                "Our team is reviewing your request and will follow up shortly."
            )
        snippets = " ".join(c["content"].strip() for c in chunks[:3])
        return (
            f"Thank you for reaching out about '{subject}'. "
            f"Based on our knowledge base: {snippets} "
            "Please let us know if you need any further assistance."
        )

    async def generate_reply(
        self,
        subject: str,
        body: str,
        chunks: list[dict[str, str]],
    ) -> LLMResponse:
        start = time.perf_counter()
        text = self._build_reply_text(subject, chunks)
        latency_ms = max(1, int((time.perf_counter() - start) * 1000))
        return LLMResponse(
            text=text,
            model=self.model_name,
            prompt_tokens=max(1, len(subject.split()) + len(body.split())),
            completion_tokens=len(text.split()),
            latency_ms=latency_ms,
        )

    async def stream_reply(
        self,
        subject: str,
        body: str,
        chunks: list[dict[str, str]],
    ) -> AsyncIterator[str]:
        text = self._build_reply_text(subject, chunks)
        words = text.split()
        for i, word in enumerate(words):
            yield word + (" " if i < len(words) - 1 else "")
