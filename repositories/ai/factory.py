from core.config import get_settings
from repositories.ai.interfaces import EmbeddingProvider, LLMProvider
from repositories.ai.mock_provider import MockEmbeddingProvider, MockLLMProvider
from repositories.ai.openai_provider import OpenAIEmbeddingProvider, OpenAILLMProvider


def get_llm_provider() -> LLMProvider:
    settings = get_settings()
    if settings.llm_provider.lower() == "openai":
        return OpenAILLMProvider()
    return MockLLMProvider()


def get_embedding_provider() -> EmbeddingProvider:
    settings = get_settings()
    if settings.embedding_provider.lower() == "openai":
        return OpenAIEmbeddingProvider()
    return MockEmbeddingProvider()
