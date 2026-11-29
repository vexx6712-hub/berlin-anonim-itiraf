from __future__ import annotations

from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", case_sensitive=False, env_file=None)

    bot_token: str = ""
    setup_code: str = ""
    session_secret: str = ""
    database_path: str = "data/app.db"
    host: str = "0.0.0.0"
    port: int = 8080
    mini_app_url: str = ""
    mini_app_owner_only: bool = True
    tunnel_mode: str = ""
    init_data_max_age: int = 900
    session_ttl_seconds: int = 1800
    allow_local_preview: bool = False
    retention_days: int = 180
    log_level: str = "INFO"
    owner_telegram_id: int | None = None
    user_hourly_limit: int = 30

    @field_validator("owner_telegram_id", mode="before")
    @classmethod
    def empty_owner(cls, value):
        if value is None or value == "":
            return None
        return value

    @field_validator("bot_token", "setup_code", "session_secret", "mini_app_url", mode="before")
    @classmethod
    def strip_text(cls, value):
        if value is None:
            return ""
        return str(value).strip()

    @property
    def database_file(self) -> Path:
        path = Path(self.database_path)
        if not path.is_absolute():
            path = ROOT / path
        return path

    @property
    def secrets(self) -> list[str]:
        return [item for item in (self.bot_token, self.setup_code, self.session_secret) if len(item) > 4]


def load_settings() -> Settings:
    env_path = ROOT / ".env"
    if env_path.exists():
        return Settings(_env_file=env_path)
    return Settings()
