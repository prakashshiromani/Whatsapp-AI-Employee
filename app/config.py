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
    # M5 voice (brief m5-part1-pc-brief.md §6) — defaults verified 19 Dec 2026.
    sarvam_stt_model: str = "saaras:v4"
    sarvam_stt_mode: str = "translit"
    sarvam_tts_model: str = "bulbul:v4-flash"
    # Female Hindi customer-support persona (docs.sarvam.ai Voices page,
    # verified 19 Dec 2026). User chose a female voice.
    tts_speaker: str = "aparna_hi_customer"
    tts_language: str = "hi-IN"
    edge_tts_voice: str = "hi-IN-SwaraNeural"
    whisper_model: str = "small"
    voice_reply_max_chars: int = 300
    stt_confidence_min: float = 0.5
    qdrant_url: str = ""
    qdrant_api_key: str = ""
    vector_store: str = "qdrant"
    pinecone_api_key: str = ""
    pinecone_index: str = "kb__gemini-embedding-001__768"
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_base_url: str = "https://us.cloud.langfuse.com"
    tavily_api_key: str = ""
    template_dry_run: bool = True


@lru_cache
def get_settings() -> Settings:
    return Settings()
