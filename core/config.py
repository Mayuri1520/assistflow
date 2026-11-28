from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Database
    database_url: str = "postgresql+asyncpg://assistflow:assistflow@postgres:5432/assistflow"

    # Redis
    redis_url: str = "redis://redis:6379/0"

    # Service
    service_name: str = "api"
    log_level: str = "INFO"
    api_host: str = "0.0.0.0"
    api_port: int = 8000

    # Auth
    jwt_secret_key: str = "dev-insecure-secret-change-in-production-32bytes"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 7

    # Concurrency & Rate Limiting
    ai_rate_limit_per_minute: int = 10
    api_rate_limit_per_minute: int = 120
    max_active_tickets_per_agent: int = 5
    idempotency_ttl_seconds: int = 86400

    # SLA
    sla_urgent_seconds: int = 3600
    sla_high_seconds: int = 14400
    sla_medium_seconds: int = 86400
    sla_low_seconds: int = 259200
    sla_scan_interval_seconds: int = 10

    # Worker
    worker_metrics_port: int = 9100
    outbox_poll_interval_seconds: float = 0.5
    event_max_attempts: int = 5

    # AI / LLM / Embeddings
    llm_provider: str = "mock"
    embedding_provider: str = "mock"
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4o-mini"
    openai_embedding_model: str = "text-embedding-3-small"
    llm_timeout_seconds: float = 15.0

    def get_sla_seconds(self, priority: str) -> int:
        mapping = {
            "urgent": self.sla_urgent_seconds,
            "high": self.sla_high_seconds,
            "medium": self.sla_medium_seconds,
            "low": self.sla_low_seconds,
        }
        return mapping.get(priority, self.sla_medium_seconds)


@lru_cache
def get_settings() -> Settings:
    return Settings()
