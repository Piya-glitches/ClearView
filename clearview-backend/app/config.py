"""Central configuration. Every tunable lives here and is overridable via CLEARVIEW_* env vars."""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CLEARVIEW_", env_file=".env", extra="ignore")

    data_dir: Path = Path("./data")
    database_url: str | None = None
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    # uploads
    max_upload_mb: int = 25
    max_rows_per_import: int = 50_000
    raw_file_retention_days: int = 30

    # sessions
    session_ttl_days: int = 30

    # external feed
    feed_secret: str | None = None
    feed_url: str | None = None
    feed_timeout_s: float = 20.0
    routable_statuses: list[str] = ["corroborated", "confirmed"]

    # analysis thresholds
    projection_horizon_days: int = 120
    coverage_warn_days: int = 30
    coverage_critical_days: int = 14
    due_soon_days: int = 14
    alert_min_cost_impact: float = 0.0

    # privacy: fields that may ever leave the device in an owner-approved targeted search
    targeted_search_whitelist: list[str] = ["sector", "manufacturing_subtype", "material_category", "region", "event_type"]

    @property
    def db_url(self) -> str:
        return self.database_url or f"sqlite:///{(self.data_dir / 'clearview.db').resolve()}"

    @property
    def upload_dir(self) -> Path:
        return self.data_dir / "uploads"


@lru_cache
def get_settings() -> Settings:
    return Settings()
