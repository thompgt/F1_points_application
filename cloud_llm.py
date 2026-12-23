"""Backwards-compatible face of the LLM gateway.

Everything that used to live here (four hand-rolled provider calls and a
fallback loop) now lives in llm_gateway.py, which adds retries, a circuit
breaker, a data-versioned response cache, token metrics and tool calling.
This module keeps the names other code and FastAPI dependencies already use.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from dotenv import load_dotenv

from llm_gateway import LLMGateway, get_gateway

load_dotenv()


def get_active_provider_name() -> str:
    """The first configured provider whose circuit is closed."""
    return get_gateway().active_provider()


def generate_ai_text(
    prompt: str,
    system_instruction: Optional[str] = None,
    preferred_provider: Optional[str] = None,
    timeout: float = 25.0,
    purpose: str = "general",
) -> Dict[str, Any]:
    """Text from the best available provider: text, provider, model, latency_seconds, success, error."""
    return get_gateway().generate(prompt, system_instruction, timeout=timeout, purpose=purpose,
                                  preferred=preferred_provider)


def test_llm_status() -> Dict[str, Any]:
    return get_gateway().status()


class CloudLLMService:
    """FastAPI-injectable wrapper; ``gateway`` exposes tool-calling ``chat``."""

    def __init__(self, gateway: Optional[LLMGateway] = None):
        self._gateway = gateway

    @property
    def gateway(self) -> LLMGateway:
        return self._gateway or get_gateway()

    def generate(self, prompt: str, system_instruction: Optional[str] = None, timeout: float = 20.0,
                 purpose: str = "general") -> Dict[str, Any]:
        return self.gateway.generate(prompt, system_instruction, timeout=timeout, purpose=purpose)

    def test_connection(self) -> Dict[str, Any]:
        return self.gateway.status()


_default_service = CloudLLMService()


def get_cloud_llm() -> CloudLLMService:
    """Factory dependency returning the global CloudLLMService instance."""
    return _default_service
