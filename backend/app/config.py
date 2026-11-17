from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[1] / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    db_host: str = "127.0.0.1"
    db_port: int = Field(default=3306, ge=1, le=65535)
    db_name: str = "laundryhub"
    db_user: str = "root"
    db_password: SecretStr = SecretStr("")
    narae_male_room_id: int | None = Field(default=None, gt=0)
    campus_latitude: float | None = Field(default=None, ge=-90, le=90)
    campus_longitude: float | None = Field(default=None, ge=-180, le=180)
    campus_radius_m: float | None = Field(default=None, gt=0, allow_inf_nan=False)


@lru_cache
def get_settings() -> Settings:
    return Settings()
