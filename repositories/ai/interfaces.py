from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from typing import Literal

from pydantic import BaseModel, Field


class TriageResult(BaseModel):
    category: Literal["billing", "technical", "account", "shipping", "general"]
    priority: Literal["low", "medium", "high", "urgent"]
    sentiment: Literal["negative", "neutral", "positive"]
    confidence: float = Field(ge=0.0, le=1.0)


class TriageLLMResponse(BaseModel):
    result: TriageResult
    model: str
    prompt_tokens: int
    completion_tokens: int
    latency_ms: int


class LLMResponse(BaseModel):
    text: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    latency_ms: int


class LLMProvider(ABC):
    @abstractmethod
    async def triage_ticket(self, subject: str, body: str) -> TriageLLMResponse:
        """Classify a support ticket into category, priority, sentiment, and confidence."""

    @abstractmethod
    async def generate_reply(
        self,
        subject: str,
        body: str,
        chunks: list[dict[str, str]],
    ) -> LLMResponse:
        """Generate a grounded customer support reply from retrieved KB chunks."""

    @abstractmethod
    async def stream_reply(
        self,
        subject: str,
        body: str,
        chunks: list[dict[str, str]],
    ) -> AsyncIterator[str]:
        """Stream a grounded reply word-by-word."""
        if False:
            yield ""


class EmbeddingProvider(ABC):
    @abstractmethod
    async def embed(self, text: str) -> list[float]:
        """Compute a 384-dimensional embedding vector for text."""

    @abstractmethod
    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        """Compute 384-dimensional embeddings for a batch of texts."""
