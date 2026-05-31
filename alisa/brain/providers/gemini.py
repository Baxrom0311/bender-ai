"""Google Gemini provider implementation."""

import os
import httpx
from typing import Optional

from .base import LLMProvider


class GeminiProvider(LLMProvider):
    """Google Gemini provider."""
    
    def __init__(self, config):
        super().__init__(config)
        self.api_key = os.environ.get("GEMINI_API_KEY", self.api_key)
        self.base_url = "https://generativelanguage.googleapis.com/v1beta"
    
    async def generate(self, prompt: str, system_prompt: Optional[str] = None) -> str:
        """Generate response using Gemini API."""
        if not self.api_key:
            raise ValueError("Gemini API key not configured")

        payload = {
            "contents": [{"parts": [{"text": prompt}], "role": "user"}],
            "generationConfig": {
                "maxOutputTokens": 200,
                "temperature": 0.4,
                # Thinking modellarida (2.5+) tez javob uchun thinking o'chiriladi
                "thinkingConfig": {"thinkingBudget": 0},
            },
        }

        if system_prompt:
            payload["systemInstruction"] = {"parts": [{"text": system_prompt}]}

        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0)) as client:
            response = await client.post(
                f"{self.base_url}/models/{self.model}:generateContent?key={self.api_key}",
                json=payload,
            )
            response.raise_for_status()
            data = response.json()
            return data["candidates"][0]["content"]["parts"][0]["text"].strip()
