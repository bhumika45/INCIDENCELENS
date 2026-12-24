"""LLM client for any OpenAI-compatible chat completions API.

Works with OpenAI, Groq, Google Gemini (OpenAI-compatible endpoint), OpenRouter,
Together, a local Ollama server, and others: set LLM_BASE_URL, LLM_API_KEY and
LLM_MODEL.
"""

from __future__ import annotations

from typing import Optional, Protocol

from .config import Settings


class LLMClient(Protocol):
    name: str

    def complete(self, system: str, user: str) -> str: ...


class OpenAICompatibleClient:
    def __init__(self, base_url: str, api_key: str, model: str, timeout: float = 60.0,
                 temperature: float = 0.1):
        from openai import OpenAI  # imported lazily so offline mode needs no key

        self.model = model
        self.temperature = temperature
        self.name = f"llm:{model}"
        self._json_mode = True
        self._client = OpenAI(base_url=base_url, api_key=api_key or "not-needed",
                              timeout=timeout, max_retries=2)

    def complete(self, system: str, user: str) -> str:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        kwargs = dict(model=self.model, messages=messages, temperature=self.temperature)
        if self._json_mode:
            try:
                resp = self._client.chat.completions.create(
                    response_format={"type": "json_object"}, **kwargs)
                return resp.choices[0].message.content or ""
            except Exception as exc:  # some providers reject response_format
                if "response_format" not in str(exc).lower() and "json" not in str(exc).lower():
                    raise
                self._json_mode = False
        resp = self._client.chat.completions.create(**kwargs)
        return resp.choices[0].message.content or ""


def build_client(settings: Settings) -> Optional[LLMClient]:
    if not settings.llm_enabled:
        return None
    return OpenAICompatibleClient(settings.llm_base_url, settings.llm_api_key,
                                  settings.llm_model, timeout=settings.llm_timeout)
