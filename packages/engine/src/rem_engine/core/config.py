"""Process settings (environment) and per-agent policies (database)."""

from functools import lru_cache
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from rem_engine.core.enums import EventType, MemoryType, RetrievalStrategy

EMBEDDING_DIM = 768


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="REM_", env_file=".env", extra="ignore", env_ignore_empty=True
    )

    database_url: str = "postgresql+asyncpg://rem:rem@localhost:5432/rem"
    db_pool_size: int = Field(10, ge=1)
    redis_url: str | None = None
    bootstrap_api_key: SecretStr | None = None

    llm_base_url: str | None = None
    llm_api_key: SecretStr | None = None
    llm_model: str | None = None
    llm_timeout_seconds: float = Field(60, gt=0)
    llm_input_cost_per_mtok: float = Field(0, ge=0)
    llm_output_cost_per_mtok: float = Field(0, ge=0)

    embedding_base_url: str | None = None
    embedding_api_key: SecretStr | None = None
    embedding_model: str | None = None

    api_host: str = "127.0.0.1"
    api_port: int = 8000
    rate_limit_per_minute: int = Field(600, ge=0, description="0 disables rate limiting")
    max_request_bytes: int = Field(5_000_000, ge=1)

    worker_poll_seconds: float = Field(1.0, gt=0)
    scheduler_interval_seconds: float = Field(30.0, gt=0)
    job_lease_seconds: int = Field(60, ge=3)

    worker_metrics_port: int | None = None

    log_level: str = "INFO"
    otlp_endpoint: str | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SleepPolicy(Policy):
    enabled: bool = True
    idle_minutes: int | None = Field(30, ge=1)
    experience_threshold: int | None = Field(100, ge=1)
    interval_minutes: int | None = Field(None, ge=1)
    on_session_end: bool = False
    max_experiences: int = Field(200, ge=1, le=2000)
    max_attempts: int = Field(3, ge=1, le=10)


class EncodingPolicy(Policy):
    event_types: list[EventType] = [
        EventType.USER_MESSAGE,
        EventType.AGENT_RESPONSE,
        EventType.DECISION,
        EventType.TRAJECTORY,
        EventType.TASK_OUTCOME,
        EventType.FEEDBACK,
        EventType.OBSERVATION,
    ]


class ConsolidationPolicy(Policy):
    min_confidence: float = Field(0.3, ge=0, le=1)
    duplicate_similarity: float = Field(0.95, ge=0.5, le=1)
    lesson_similarity: float = Field(0.85, ge=0.5, le=1)
    hypothesis_cap: float = Field(0.6, ge=0, le=1)


class ReconsolidationPolicy(Policy):
    enabled: bool = True
    supersede_sessions: int = Field(2, ge=1)


class MaturationPolicy(Policy):
    enabled: bool = True
    developing_sessions: int = Field(2, ge=1)
    stable_sessions: int = Field(3, ge=1)
    stable_confidence: float = Field(0.8, ge=0, le=1)
    min_stable_age_hours: float = Field(0, ge=0)


class ForgettingPolicy(Policy):
    enabled: bool = True
    decay_lambda: float = Field(0.001, ge=0)
    retention_threshold: float = Field(0.08, ge=0, le=1)
    grace_hours: float = Field(168, ge=0)
    max_archive_fraction: float = Field(0.25, ge=0, le=1)


class AssociationPolicy(Policy):
    enabled: bool = True
    similarity_threshold: float = Field(0.6, ge=0, le=1)
    max_links_per_memory: int = Field(5, ge=0, le=50)


class RetrievalPolicy(Policy):
    strategy: RetrievalStrategy = RetrievalStrategy.HYBRID
    dense_weight: float = Field(0.5, ge=0)
    bm25_weight: float = Field(0.4, ge=0)
    graph_weight: float = Field(0.1, ge=0)
    recency_alpha: float = Field(0.2, ge=0, le=1)
    importance_alpha: float = Field(0.2, ge=0, le=1)
    confidence_alpha: float = Field(0.3, ge=0, le=1)
    recency_half_life_hours: float = Field(720, gt=0)
    graph_hops: int = Field(1, ge=0, le=3)
    candidates: int = Field(50, ge=1, le=500)
    reranker: Literal["none", "mmr"] = "mmr"
    mmr_lambda: float = Field(0.8, ge=0, le=1)
    query_expansion: Literal["none", "feedback"] = "none"
    collapse_evidence: bool = True
    min_relevance: float = Field(0.05, ge=0, le=1)


class GovernancePolicy(Policy):
    protected_types: list[MemoryType] = []
    protect_user_preferences: bool = True


class ModelPolicy(Policy):
    reflector: Literal["auto", "llm", "rules"] = "auto"
    llm_model: str | None = Field(None, description="Overrides REM_LLM_MODEL for this agent")


class AgentConfig(Policy):
    sleep: SleepPolicy = SleepPolicy()
    encoding: EncodingPolicy = EncodingPolicy()
    consolidation: ConsolidationPolicy = ConsolidationPolicy()
    reconsolidation: ReconsolidationPolicy = ReconsolidationPolicy()
    maturation: MaturationPolicy = MaturationPolicy()
    forgetting: ForgettingPolicy = ForgettingPolicy()
    association: AssociationPolicy = AssociationPolicy()
    retrieval: RetrievalPolicy = RetrievalPolicy()
    governance: GovernancePolicy = GovernancePolicy()
    models: ModelPolicy = ModelPolicy()
