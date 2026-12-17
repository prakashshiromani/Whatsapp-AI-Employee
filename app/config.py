"""Centralized application settings loaded from .env (TRD §9 / §13)."""
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "dev"
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/whatsapp_ai"
    jwt_secret: str = ""
    wa_phone_number_id: str = ""
    wa_access_token: str = ""
    wa_app_secret: str = ""
    wa_verify_token: str = ""
    llm_provider: str = "gemini"
    llm_model_small: str = ""
    llm_model_large: str = ""
    llm_fallback_provider: str = "groq"
    gemini_api_key: str = ""
    groq_api_key: str = ""
    embed_provider: str = "gemini"
    embed_model: str = ""
    embed_dim: int = 768
    voyage_api_key: str = ""
    stt_provider: str = "sarvam"
    tts_provider: str = "sarvam"
    sarvam_api_key: str = ""
    qdrant_url: str = ""
    qdrant_api_key: str = ""
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    tavily_api_key: str = ""
    template_dry_run: bool = True


@lru_cache
def get_settings() -> Settings:
    return Settings()
