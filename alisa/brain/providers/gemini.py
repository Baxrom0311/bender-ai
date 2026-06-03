"""Google Gemini provider implementation."""

import json
import os
from typing import AsyncIterator, Optional

import httpx

from .base import LLMProvider


class GeminiProvider(LLMProvider):
    """Google Gemini provider."""

    def __init__(self, config):
        super().__init__(config)
        self.api_key = os.environ.get("GEMINI_API_KEY", self.api_key)
        self.base_url = "https://generativelanguage.googleapis.com/v1beta"

    def _build_payload(self, prompt: str, system_prompt: Optional[str], max_tokens: int = 200):
        payload = {
            "contents": [{"parts": [{"text": prompt}], "role": "user"}],
            "generationConfig": {
                "maxOutputTokens": max_tokens,
                "temperature": 0.4,
                "thinkingConfig": {"thinkingBudget": 0},
            },
        }
        if system_prompt:
            payload["systemInstruction"] = {"parts": [{"text": system_prompt}]}
        return payload

    async def generate(self, prompt: str, system_prompt: Optional[str] = None) -> str:
        if not self.api_key:
            raise ValueError("Gemini API key not configured")

        payload = self._build_payload(prompt, system_prompt)
        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0)) as client:
            response = await client.post(
                f"{self.base_url}/models/{self.model}:generateContent?key={self.api_key}",
                json=payload,
            )
            response.raise_for_status()
            data = response.json()
            return data["candidates"][0]["content"]["parts"][0]["text"].strip()

    async def stream_generate(self, prompt: str, system_prompt: Optional[str] = None) -> AsyncIterator[str]:
        """Stream response chunks from Gemini SSE endpoint."""
        if not self.api_key:
            raise ValueError("Gemini API key not configured")

        payload = self._build_payload(prompt, system_prompt)
        url = f"{self.base_url}/models/{self.model}:streamGenerateContent?key={self.api_key}&alt=sse"

        async with httpx.AsyncClient(timeout=httpx.Timeout(connect=5.0, read=15.0, write=5.0, pool=5.0)) as client:
            async with client.stream("POST", url, json=payload) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    raw = line[6:].strip()
                    if not raw or raw == "[DONE]":
                        continue
                    try:
                        data = json.loads(raw)
                        parts = data["candidates"][0]["content"]["parts"]
                        text = parts[0].get("text", "")
                        if text:
                            yield text
                    except (KeyError, IndexError, json.JSONDecodeError):
                        continue
