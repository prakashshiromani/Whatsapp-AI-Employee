"""Embedding provider abstraction: Gemini Embedding 768-dim (TRD §3.2 / §9)."""
import asyncio
from typing import Protocol

from google import genai
from google.genai import types as genai_types

from app.config import get_settings


class EmbeddingProvider(Protocol):
    model_name: str
    dim: int

    async def embed_texts(self, texts: list[str]) -> list[list[float]]: ...


class GeminiEmbeddingClient:
    """Gemini embedding client returning fixed 768-dim vectors."""

    def __init__(self, api_key: str, model: str = "gemini-embedding-001", dim: int = 768) -> None:
        self.api_key = api_key
        self.model_name = model or "gemini-embedding-001"
        self.dim = dim

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        if not self.api_key:
            raise RuntimeError("GEMINI_API_KEY not configured for embeddings")
        client = genai.Client(api_key=self.api_key)
        cfg = genai_types.EmbedContentConfig(output_dimensionality=self.dim)
        vectors: list[list[float]] = []
        for text in texts:
            resp = await asyncio.to_thread(
                client.models.embed_content,
                model=self.model_name,
                contents=text,
                config=cfg,
            )
            vectors.append(list(resp.embeddings[0].values))
        return vectors


def get_embedding_client() -> GeminiEmbeddingClient:
    settings = get_settings()
    model = settings.embed_model or "gemini-embedding-001"
    return GeminiEmbeddingClient(
        api_key=settings.gemini_api_key,
        model=model,
        dim=settings.embed_dim,
    )
