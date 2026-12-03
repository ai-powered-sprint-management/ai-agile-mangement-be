from functools import lru_cache
from pathlib import Path

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_env: str = "development"
    database_url: str = "postgresql+psycopg://agile_user:agile_password@localhost:5432/agile_sprint"
    jwt_secret: str = "change-this-development-secret"
    cors_origins: str = "http://localhost:5173"
    redis_url: str = "redis://localhost:6379/0"
    access_token_minutes: int = 30
    ai_api_key: str = ""
    ai_base_url: str = "https://api.openai.com/v1"
    ai_chat_model: str = "gpt-4o-mini"
    ai_embedding_model: str = "text-embedding-3-small"
    max_requirement_file_bytes: int = 10 * 1024 * 1024
    local_storage_dir: Path = Path(__file__).resolve().parent.parent / "local-storage"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @field_validator("database_url")
    @classmethod
    def use_psycopg3_driver(cls, value: str) -> str:
        for prefix in ("postgres://", "postgresql://"):
            if value.startswith(prefix):
                return f"postgresql+psycopg://{value[len(prefix):]}"
        return value

    @model_validator(mode="after")
    def validate_production_settings(self) -> "Settings":
        if self.app_env.lower() != "production":
            return self
        if len(self.jwt_secret) < 32 or self.jwt_secret == "change-this-development-secret":
            raise ValueError("Production requires a unique JWT_SECRET of at least 32 characters.")
        if not self.database_url.startswith(("postgresql://", "postgresql+")):
            raise ValueError("Production DATABASE_URL must use PostgreSQL.")
        if self.ai_embedding_model == "local-hash-128":
            raise ValueError("Production AI_EMBEDDING_MODEL must be a semantic embedding model.")
        if not self.cors_origin_list or "*" in self.cors_origin_list:
            raise ValueError("Production CORS_ORIGINS must list explicit trusted origins.")
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
