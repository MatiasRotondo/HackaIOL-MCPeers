from pathlib import Path

from pydantic import Field, HttpUrl, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class WorkerSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="WORKER_", env_file=".env", extra="ignore")

    events_url: HttpUrl
    events_token: SecretStr | None = None
    db: str = "events.db"
    poll_interval: float = Field(0.5, gt=0)
    max_attempts: int = Field(3, ge=1)
    backoff_max: float = Field(30.0, gt=0)

    @field_validator("db")
    @classmethod
    def absolute_db(cls, value: str) -> str:
        return str(Path(value).expanduser().resolve())

settings = WorkerSettings.settings_cached()