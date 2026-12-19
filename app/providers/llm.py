"""LLM Provider Abstraction: Gemini Flash-Lite primary, Groq fallback (TRD §9)."""
import asyncio
import json
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Protocol

from google import genai
from google.genai import types as genai_types
from groq import AsyncGroq

from app.config import get_settings


class AllProvidersFailedError(Exception):
    """Raised when both primary and fallback LLM providers fail."""


@dataclass(frozen=True)
class ToolCallRequest:
    name: str
    arguments: dict[str, Any]
    call_id: str = ""


@dataclass(frozen=True)
class LLMResponse:
    text: str
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    provider: str = ""
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    est_cost_inr: Decimal = Decimal("0.0000")


class LLMProvider(Protocol):
    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse: ...


def _clean_gemini_schema(obj: Any) -> Any:
    if isinstance(obj, dict):
        # Collapse Pydantic `anyOf: [{"type": "integer"}, {"type": "null"}]` to non-null type
        if "anyOf" in obj and isinstance(obj["anyOf"], list):
            non_null = [
                sub for sub in obj["anyOf"]
                if isinstance(sub, dict) and sub.get("type") != "null"
            ]
            if non_null:
                merged = dict(non_null[0])
                if "description" in obj:
                    merged["description"] = obj["description"]
                return _clean_gemini_schema(merged)
        drop_keys = {
            "additionalProperties",
            "additional_properties",
            "title",
            "exclusiveMinimum",
            "exclusiveMaximum",
            "default",
            "format",
        }
        return {
            k: _clean_gemini_schema(v)
            for k, v in obj.items()
            if k not in drop_keys
        }
    if isinstance(obj, list):
        return [_clean_gemini_schema(item) for item in obj]
    return obj


def _to_gemini_tools(tools: list[dict[str, Any]] | None) -> list[genai_types.Tool] | None:
    if not tools:
        return None
    declarations = [
        genai_types.FunctionDeclaration(
            name=t["name"],
            description=t.get("description", ""),
            parameters=_clean_gemini_schema(
                t.get("parameters", {"type": "object", "properties": {}})
            ),
        )
        for t in tools
    ]
    return [genai_types.Tool(function_declarations=declarations)]


def _to_groq_tools(tools: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
    if not tools:
        return None
    return [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t.get("description", ""),
                "parameters": t.get("parameters", {"type": "object", "properties": {}}),
            },
        }
        for t in tools
    ]


class GeminiClient:
    def __init__(self, api_key: str, model: str) -> None:
        self.api_key = api_key
        self.model = model or "gemini-2.5-flash-lite"

    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        if not self.api_key:
            raise RuntimeError("GEMINI_API_KEY not configured")
        t0 = time.monotonic()
        client = genai.Client(api_key=self.api_key)
        contents = [
            f"{m.get('role', 'user')}: {m.get('content', '')}" for m in messages
        ]
        cfg = genai_types.GenerateContentConfig(
            system_instruction=system_prompt,
            tools=_to_gemini_tools(tools),
            temperature=0.2,
        )
        resp = await asyncio.to_thread(
            client.models.generate_content,
            model=self.model,
            contents="\n".join(contents),
            config=cfg,
        )
        latency_ms = int((time.monotonic() - t0) * 1000)

        tool_calls: list[ToolCallRequest] = []
        if resp.function_calls:
            for idx, fc in enumerate(resp.function_calls):
                tool_calls.append(
                    ToolCallRequest(
                        name=fc.name or "",
                        arguments=dict(fc.args or {}),
                        call_id=f"gem_{idx}",
                    )
                )

        usage = getattr(resp, "usage_metadata", None)
        in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
        out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
        return LLMResponse(
            text=(resp.text or "") if not tool_calls else (resp.text or ""),
            tool_calls=tool_calls,
            provider="gemini",
            model=self.model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            latency_ms=latency_ms,
        )


class GroqClient:
    def __init__(self, api_key: str, model: str) -> None:
        self.api_key = api_key
        self.model = model or "openai/gpt-oss-20b"

    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        if not self.api_key:
            raise RuntimeError("GROQ_API_KEY not configured")
        t0 = time.monotonic()
        client = AsyncGroq(api_key=self.api_key)
        groq_msgs = [{"role": "system", "content": system_prompt}]
        for m in messages:
            role = m.get("role", "user")
            content = str(m.get("content", ""))
            if role == "tool" and not m.get("tool_call_id"):
                groq_msgs.append({"role": "user", "content": f"[Tool Result] {content}"})
            else:
                msg_dict: dict[str, Any] = {"role": role, "content": content}
                if m.get("tool_call_id"):
                    msg_dict["tool_call_id"] = m["tool_call_id"]
                groq_msgs.append(msg_dict)
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": groq_msgs,
            "temperature": 0.2,
        }
        g_tools = _to_groq_tools(tools)
        if g_tools:
            kwargs["tools"] = g_tools
            kwargs["tool_choice"] = "auto"

        resp = await client.chat.completions.create(**kwargs)
        latency_ms = int((time.monotonic() - t0) * 1000)
        choice = resp.choices[0].message

        tool_calls: list[ToolCallRequest] = []
        if choice.tool_calls:
            for tc in choice.tool_calls:
                args = json.loads(tc.function.arguments or "{}")
                tool_calls.append(
                    ToolCallRequest(
                        name=tc.function.name,
                        arguments=args,
                        call_id=tc.id,
                    )
                )

        usage = getattr(resp, "usage", None)
        in_tok = int(getattr(usage, "prompt_tokens", 0) or 0)
        out_tok = int(getattr(usage, "completion_tokens", 0) or 0)
        return LLMResponse(
            text=choice.content or "",
            tool_calls=tool_calls,
            provider="groq",
            model=self.model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            latency_ms=latency_ms,
        )


class ResilientLLM:
    """Calls primary provider with timeout + 1 retry, then automatic fallback (TRD §9)."""

    def __init__(
        self,
        primary: LLMProvider,
        fallback: LLMProvider | None = None,
        timeout_sec: float = 20.0,
    ) -> None:
        self.primary = primary
        self.fallback = fallback
        self.timeout_sec = timeout_sec

    async def _call_with_retry(
        self,
        provider: LLMProvider,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
    ) -> LLMResponse:
        last_exc: Exception | None = None
        for attempt in range(2):
            try:
                return await asyncio.wait_for(
                    provider.generate(
                        system_prompt=system_prompt,
                        messages=messages,
                        tools=tools,
                    ),
                    timeout=self.timeout_sec,
                )
            except Exception as exc:
                last_exc = exc
                if attempt == 0:
                    await asyncio.sleep(0.1)
        assert last_exc is not None
        raise last_exc

    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        try:
            return await self._call_with_retry(
                self.primary,
                system_prompt=system_prompt,
                messages=messages,
                tools=tools,
            )
        except Exception as primary_exc:
            if self.fallback is None:
                raise AllProvidersFailedError("Primary LLM failed") from primary_exc
            try:
                return await self._call_with_retry(
                    self.fallback,
                    system_prompt=system_prompt,
                    messages=messages,
                    tools=tools,
                )
            except Exception as fallback_exc:
                raise AllProvidersFailedError(
                    f"Both primary and fallback LLM failed: {primary_exc}; {fallback_exc}"
                ) from fallback_exc


def get_llm_client() -> ResilientLLM:
    """Build primary + fallback ResilientLLM from .env settings."""
    settings = get_settings()
    gemini = GeminiClient(settings.gemini_api_key, settings.llm_model_small)
    groq = GroqClient(settings.groq_api_key, settings.llm_model_large)
    if settings.llm_provider == "groq":
        return ResilientLLM(primary=groq, fallback=gemini)
    return ResilientLLM(primary=gemini, fallback=groq)
