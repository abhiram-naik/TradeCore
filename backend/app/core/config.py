"""Application settings, read from environment variables (see .env.example)."""

from __future__ import annotations

from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://tradecore:tradecore@localhost:5432/tradecore"
    jwt_secret: str = "dev-only-insecure-secret-change-me-in-production"
    jwt_ttl_minutes: int = 12 * 60
    bcrypt_rounds: int = 12
    log_level: str = "INFO"
    cors_origins: str = "http://localhost:5173"
    static_dir: str | None = None  # built React app; served by FastAPI when set

    # Accounts
    initial_cash_cents: int = 10_000_000  # 100,000.00 simulated currency

    # Market simulator (bots that send real orders through the engine)
    simulator_enabled: bool = True
    sim_tick_seconds: float = 1.5
    sim_seed: int | None = None
    retention_hours: int = 72  # bot-vs-bot history older than this is pruned

    # Rate limits (token bucket)
    order_rate_per_sec: float = 10.0
    order_burst: int = 20
    auth_rate_per_min: float = 20.0

    # Market order protection: reserve/trade at most this far from the touch
    market_protection_bps: int = 500  # 5%

    @field_validator("database_url")
    @classmethod
    def _normalise_db_url(cls, v: str) -> str:
        # Render / Neon hand out postgres:// or postgresql:// URLs; we use psycopg 3.
        if v.startswith("postgres://"):
            v = "postgresql://" + v[len("postgres://") :]
        if v.startswith("postgresql://"):
            v = "postgresql+psycopg://" + v[len("postgresql://") :]
        return v

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
