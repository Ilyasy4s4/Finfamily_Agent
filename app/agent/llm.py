"""Klien LLM OpenAI-compatible (Groq default; Gemini/OpenRouter lewat .env)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from app.config import Settings


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str


@dataclass
class LLMResponse:
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0


class LLMClient(Protocol):
    name: str

    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse: ...


class OpenAICompatibleClient:
    """Pembungkus OpenAI SDK yang diarahkan ke endpoint OpenAI-compatible."""

    name = "llm"

    def __init__(self, settings: Settings):
        if not settings.llm_api_key:
            raise RuntimeError("LLM_API_KEY belum diisi di file .env")
        from openai import OpenAI  # impor lambat agar mode offline tidak butuh inisialisasi klien

        self.model = settings.llm_model
        self._client = OpenAI(
            api_key=settings.llm_api_key,
            base_url=settings.llm_base_url,
            timeout=settings.llm_timeout_seconds,
            max_retries=0,  # retry diatur oleh agent graph
        )

    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        response = self._client.chat.completions.create(
            model=self.model,
            messages=messages,
            tools=tools,
            tool_choice="auto",
            temperature=0.1,
        )
        usage = getattr(response, "usage", None)
        msg = response.choices[0].message
        tool_calls: list[ToolCall] = []
        for tc in msg.tool_calls or []:
            tool_calls.append(
                ToolCall(
                    id=tc.id,
                    name=tc.function.name,
                    arguments=tc.function.arguments or "{}",
                )
            )
        return LLMResponse(
            content=msg.content or "",
            tool_calls=tool_calls,
            prompt_tokens=int(getattr(usage, "prompt_tokens", 0) or 0),
            completion_tokens=int(getattr(usage, "completion_tokens", 0) or 0),
        )


def build_default_llm(settings: Settings) -> LLMClient | None:
    """LLM nyata bila API key tersedia; None berarti pakai perencana offline."""
    if settings.llm_api_key:
        return OpenAICompatibleClient(settings)
    return None
