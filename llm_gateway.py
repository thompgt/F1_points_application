"""The one way this app talks to a language model.

Every LLM call -- chat commentary, tool-calling chat, race-notes RAG, season
summaries, evals -- goes through ``get_gateway()``. It owns, in one place:

* **Providers**: Gemini API, Vertex AI, OpenAI (or any OpenAI-compatible URL)
  and local Ollama, each translating one normalised request shape (messages +
  JSON-schema tools) to its own wire format and back.
* **Fallback order**: ``LLM_PROVIDER_ORDER`` (default gemini,vertex,openai,ollama);
  unconfigured providers are skipped.
* **Retries**: one retry with backoff on timeouts, connection errors, 429 and 5xx.
* **Circuit breaker**: after ``LLM_BREAKER_FAILURES`` consecutive failures a
  provider is skipped for ``LLM_BREAKER_COOLDOWN`` seconds, so a dead Ollama
  doesn't add its timeout to every request.
* **Response cache**: plain-text generations (no tools) are cached in memory,
  and in Redis when it is reachable, keyed on provider order, model, prompt and
  the lake's data version -- a rebuild with new data invalidates every entry.
* **Observability**: Prometheus counters for calls, latency and tokens by
  provider and ``purpose``, plus one structured log line per call.

Secrets never go in URLs: the Gemini key is sent as ``x-goog-api-key``.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

import requests

from middleware import get_logger

logger = get_logger("llm_gateway")

try:
    import google.auth
    from google.auth.transport.requests import Request as GoogleAuthRequest
    GOOGLE_AUTH_AVAILABLE = True
except ImportError:  # pragma: no cover - optional dependency
    google = None
    GoogleAuthRequest = None
    GOOGLE_AUTH_AVAILABLE = False


# ---------------------------------------------------------------------------
# Normalised request / response shapes
# ---------------------------------------------------------------------------

@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict  # JSON schema: {"type": "object", "properties": {...}, "required": [...]}


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict


@dataclass
class LLMResult:
    text: str = ""
    provider: str = "none"
    model: str = "none"
    latency_seconds: float = 0.0
    success: bool = False
    error: Optional[str] = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    cached: bool = False

    def as_dict(self) -> dict:
        """The dict shape cloud_llm.generate_ai_text always returned."""
        return {"text": self.text, "provider": self.provider, "model": self.model,
                "latency_seconds": self.latency_seconds, "success": self.success, "error": self.error,
                "usage": self.usage, "cached": self.cached}


class RetryableError(RuntimeError):
    """A failure worth one more try: timeout, connection reset, 429, 5xx."""


def _check(response, who: str) -> dict:
    if response.status_code == 429 or response.status_code >= 500:
        raise RetryableError(f"{who} returned {response.status_code}: {response.text[:200]}")
    if response.status_code != 200:
        raise RuntimeError(f"{who} returned {response.status_code}: {response.text[:300]}")
    return response.json()


def _post(url: str, payload: dict, headers: dict, timeout: float, who: str) -> dict:
    try:
        response = requests.post(url, json=payload, headers=headers, timeout=timeout)
    except (requests.Timeout, requests.ConnectionError) as exc:
        raise RetryableError(f"{who}: {exc}") from exc
    return _check(response, who)


def _temperature() -> float:
    return float(os.getenv("LLM_TEMPERATURE", "0.2"))


def _max_tokens() -> int:
    return int(os.getenv("LLM_MAX_TOKENS", "2048"))


# ---------------------------------------------------------------------------
# Providers
# ---------------------------------------------------------------------------

class Provider:
    name = "base"
    model_env, default_model = "", ""

    @property
    def model(self) -> str:
        return os.getenv(self.model_env, self.default_model)

    def configured(self) -> bool:
        raise NotImplementedError

    def complete(self, messages: list[dict], system: Optional[str], tools: Optional[list[ToolSpec]],
                 timeout: float) -> LLMResult:
        raise NotImplementedError


_GEMINI_SCHEMA_KEYS = {"type", "description", "properties", "required", "items", "enum", "nullable", "format"}


def _gemini_schema(schema: Any) -> Any:
    """Gemini accepts an OpenAPI subset: drop keys like default / additionalProperties."""
    if isinstance(schema, dict):
        out = {}
        for k, v in schema.items():
            if k not in _GEMINI_SCHEMA_KEYS:
                continue
            if k == "properties":
                out[k] = {name: _gemini_schema(p) for name, p in v.items()}
            elif k == "items":
                out[k] = _gemini_schema(v)
            else:
                out[k] = v
        return out
    return schema


class _GeminiFormat(Provider):
    """Shared wire format of the Gemini API and Vertex AI."""

    def _payload(self, messages, system, tools) -> dict:
        contents = []
        for m in messages:
            if m["role"] == "tool":
                contents.append({"role": "user", "parts": [{"functionResponse": {
                    "name": m["name"], "response": {"result": m["content"]}}}]})
            elif m["role"] == "assistant":
                parts = [{"text": m["content"]}] if m.get("content") else []
                parts += [{"functionCall": {"name": c.name, "args": c.arguments}} for c in m.get("tool_calls", [])]
                contents.append({"role": "model", "parts": parts})
            else:
                contents.append({"role": "user", "parts": [{"text": m["content"]}]})
        payload = {"contents": contents,
                   "generationConfig": {"temperature": _temperature(), "maxOutputTokens": _max_tokens()}}
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        if tools:
            payload["tools"] = [{"functionDeclarations": [
                {"name": t.name, "description": t.description, "parameters": _gemini_schema(t.parameters)}
                for t in tools]}]
        return payload

    def _parse(self, data: dict) -> LLMResult:
        candidates = data.get("candidates") or []
        if not candidates:
            raise RuntimeError(f"{self.name} returned no candidates")
        parts = candidates[0].get("content", {}).get("parts", []) or []
        text = "".join(p.get("text", "") for p in parts).strip()
        calls = [ToolCall(id=f"call_{i}", name=p["functionCall"]["name"], arguments=p["functionCall"].get("args") or {})
                 for i, p in enumerate(parts) if "functionCall" in p]
        if not text and not calls:
            raise RuntimeError(f"{self.name} returned an empty candidate")
        meta = data.get("usageMetadata", {})
        return LLMResult(text=text, tool_calls=calls,
                         usage={"input_tokens": meta.get("promptTokenCount", 0),
                                "output_tokens": meta.get("candidatesTokenCount", 0)})


class GeminiProvider(_GeminiFormat):
    name, model_env, default_model = "gemini", "GEMINI_MODEL", "gemini-2.0-flash"

    def configured(self) -> bool:
        return bool(os.getenv("GEMINI_API_KEY"))

    def complete(self, messages, system, tools, timeout):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        headers = {"Content-Type": "application/json", "x-goog-api-key": os.environ["GEMINI_API_KEY"]}
        return self._parse(_post(url, self._payload(messages, system, tools), headers, timeout, "Gemini API"))


class VertexProvider(_GeminiFormat):
    name, model_env, default_model = "vertex", "VERTEX_MODEL", "gemini-2.0-flash"

    def configured(self) -> bool:
        explicit = os.getenv("USE_VERTEX_AI", "false").lower() in ("true", "1")
        return GOOGLE_AUTH_AVAILABLE and (explicit or bool(os.getenv("GCP_PROJECT_ID")))

    def complete(self, messages, system, tools, timeout):
        project = os.getenv("GCP_PROJECT_ID") or os.getenv("GOOGLE_CLOUD_PROJECT")
        if not project:
            raise RuntimeError("GCP_PROJECT_ID is not configured")
        region = os.getenv("GCP_REGION", "us-central1")
        credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
        credentials.refresh(GoogleAuthRequest())
        url = (f"https://{region}-aiplatform.googleapis.com/v1/projects/{project}/locations/{region}"
               f"/publishers/google/models/{self.model}:generateContent")
        headers = {"Authorization": f"Bearer {credentials.token}", "Content-Type": "application/json"}
        return self._parse(_post(url, self._payload(messages, system, tools), headers, timeout, "Vertex AI"))


class OpenAIProvider(Provider):
    name, model_env, default_model = "openai", "OPENAI_MODEL", "gpt-4o-mini"

    def configured(self) -> bool:
        return bool(os.getenv("OPENAI_API_KEY"))

    @staticmethod
    def _messages(messages, system) -> list[dict]:
        out = [{"role": "system", "content": system}] if system else []
        for m in messages:
            if m["role"] == "tool":
                out.append({"role": "tool", "tool_call_id": m["tool_call_id"], "content": m["content"]})
            elif m["role"] == "assistant" and m.get("tool_calls"):
                out.append({"role": "assistant", "content": m.get("content") or None, "tool_calls": [
                    {"id": c.id, "type": "function",
                     "function": {"name": c.name, "arguments": json.dumps(c.arguments)}} for c in m["tool_calls"]]})
            else:
                out.append({"role": m["role"], "content": m["content"]})
        return out

    def complete(self, messages, system, tools, timeout):
        base = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        payload = {"model": self.model, "messages": self._messages(messages, system),
                   "temperature": _temperature(), "max_tokens": _max_tokens()}
        if tools:
            payload["tools"] = [{"type": "function", "function": {
                "name": t.name, "description": t.description, "parameters": t.parameters}} for t in tools]
        headers = {"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}", "Content-Type": "application/json"}
        data = _post(f"{base}/chat/completions", payload, headers, timeout, "OpenAI API")
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError("OpenAI API returned no choices")
        msg = choices[0].get("message", {})
        calls = []
        for c in msg.get("tool_calls") or []:
            try:
                args = json.loads(c["function"].get("arguments") or "{}")
            except ValueError:
                args = {}
            calls.append(ToolCall(id=c.get("id", ""), name=c["function"]["name"], arguments=args))
        text = (msg.get("content") or "").strip()
        if not text and not calls:
            raise RuntimeError("OpenAI API returned an empty message")
        usage = data.get("usage", {})
        return LLMResult(text=text, tool_calls=calls, usage={
            "input_tokens": usage.get("prompt_tokens", 0), "output_tokens": usage.get("completion_tokens", 0)})


class OllamaProvider(Provider):
    name, model_env, default_model = "ollama", "OLLAMA_MODEL", "llama3.1:8b"

    def configured(self) -> bool:
        return os.getenv("DISABLE_OLLAMA", "false").lower() not in ("true", "1")

    def complete(self, messages, system, tools, timeout):
        base = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
        out = [{"role": "system", "content": system}] if system else []
        for m in messages:
            if m["role"] == "tool":
                out.append({"role": "tool", "content": m["content"], "tool_name": m["name"]})
            elif m["role"] == "assistant" and m.get("tool_calls"):
                out.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": [
                    {"function": {"name": c.name, "arguments": c.arguments}} for c in m["tool_calls"]]})
            else:
                out.append({"role": m["role"], "content": m["content"]})
        payload = {"model": self.model, "messages": out, "stream": False,
                   "options": {"temperature": _temperature(), "num_predict": _max_tokens()}}
        if tools:
            payload["tools"] = [{"type": "function", "function": {
                "name": t.name, "description": t.description, "parameters": t.parameters}} for t in tools]
        data = _post(f"{base}/api/chat", payload, {"Content-Type": "application/json"}, timeout, "Ollama")
        msg = data.get("message", {})
        calls = [ToolCall(id=f"call_{i}", name=c["function"]["name"], arguments=c["function"].get("arguments") or {})
                 for i, c in enumerate(msg.get("tool_calls") or [])]
        text = (msg.get("content") or "").strip()
        if not text and not calls:
            raise RuntimeError("Ollama returned an empty response")
        return LLMResult(text=text, tool_calls=calls, usage={
            "input_tokens": data.get("prompt_eval_count", 0), "output_tokens": data.get("eval_count", 0)})


PROVIDERS: dict[str, Callable[[], Provider]] = {
    "gemini": GeminiProvider, "vertex": VertexProvider, "openai": OpenAIProvider, "ollama": OllamaProvider,
}


# ---------------------------------------------------------------------------
# Circuit breaker and cache
# ---------------------------------------------------------------------------

class CircuitBreaker:
    def __init__(self, failures: int, cooldown: float):
        self.threshold, self.cooldown = failures, cooldown
        self._failures: dict[str, int] = {}
        self._open_until: dict[str, float] = {}
        self._lock = threading.Lock()

    def allow(self, name: str) -> bool:
        return time.monotonic() >= self._open_until.get(name, 0.0)

    def success(self, name: str) -> None:
        with self._lock:
            self._failures[name] = 0
            self._open_until.pop(name, None)

    def failure(self, name: str) -> None:
        with self._lock:
            self._failures[name] = self._failures.get(name, 0) + 1
            if self._failures[name] >= self.threshold:
                self._open_until[name] = time.monotonic() + self.cooldown
                self._failures[name] = 0
                logger.warning("LLM circuit opened", extra={"provider": name, "cooldown_s": self.cooldown})

    def state(self) -> dict:
        now = time.monotonic()
        return {n: round(t - now, 1) for n, t in self._open_until.items() if t > now}


class ResponseCache:
    def __init__(self, max_entries: int, ttl: int, redis_client=None):
        self.max_entries, self.ttl, self.redis = max_entries, ttl, redis_client
        self._mem: OrderedDict[str, tuple[float, dict]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: str) -> Optional[dict]:
        if self.redis is not None:
            try:
                raw = self.redis.get(key)
                if raw:
                    return json.loads(raw)
            except Exception:
                pass
        with self._lock:
            hit = self._mem.get(key)
            if hit and hit[0] > time.time():
                self._mem.move_to_end(key)
                return hit[1]
            self._mem.pop(key, None)
        return None

    def put(self, key: str, value: dict) -> None:
        if self.redis is not None:
            try:
                self.redis.setex(key, self.ttl, json.dumps(value))
            except Exception:
                pass
        with self._lock:
            self._mem[key] = (time.time() + self.ttl, value)
            self._mem.move_to_end(key)
            while len(self._mem) > self.max_entries:
                self._mem.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._mem.clear()


def _data_version() -> str:
    try:
        from lake import warehouse
        return warehouse.data_version() or "unversioned"
    except Exception:
        return "unversioned"


# ---------------------------------------------------------------------------
# The gateway
# ---------------------------------------------------------------------------

class LLMGateway:
    def __init__(self, providers: Optional[list[Provider]] = None, cache: Optional[ResponseCache] = None,
                 breaker: Optional[CircuitBreaker] = None, retries: Optional[int] = None):
        self._providers = providers
        self.cache = cache or ResponseCache(int(os.getenv("LLM_CACHE_MAX_ENTRIES", "512")),
                                            int(os.getenv("LLM_CACHE_TTL_SECONDS", "86400")))
        self.breaker = breaker or CircuitBreaker(int(os.getenv("LLM_BREAKER_FAILURES", "3")),
                                                 float(os.getenv("LLM_BREAKER_COOLDOWN", "60")))
        self.retries = int(os.getenv("LLM_RETRIES", "1")) if retries is None else retries

    def providers(self, preferred: Optional[str] = None) -> list[Provider]:
        if self._providers is not None:
            ordered = list(self._providers)
        else:
            order = [p.strip() for p in os.getenv("LLM_PROVIDER_ORDER", "gemini,vertex,openai,ollama").split(",")]
            ordered = [PROVIDERS[p]() for p in order if p in PROVIDERS]
        if preferred:
            ordered.sort(key=lambda p: p.name != preferred)
        return [p for p in ordered if p.configured()]

    def active_provider(self) -> str:
        live = [p for p in self.providers() if self.breaker.allow(p.name)]
        return live[0].name if live else "none"

    def _call(self, provider: Provider, messages, system, tools, timeout) -> LLMResult:
        attempt = 0
        while True:
            try:
                return provider.complete(messages, system, tools, timeout)
            except RetryableError:
                if attempt >= self.retries:
                    raise
                attempt += 1
                time.sleep(min(2.0, 0.5 * attempt))

    def chat(self, messages: list[dict], system: Optional[str] = None, tools: Optional[list[ToolSpec]] = None,
             timeout: float = 20.0, purpose: str = "general", preferred: Optional[str] = None,
             use_cache: bool = True) -> LLMResult:
        """One model turn over normalised ``messages``; may return ``tool_calls``."""
        import metrics

        started = time.perf_counter()
        providers = self.providers(preferred)
        cache_key = None
        if use_cache and not tools:
            blob = json.dumps({"p": [p.name + ":" + p.model for p in providers], "s": system,
                               "m": [{"r": m["role"], "c": m.get("content")} for m in messages],
                               "v": _data_version(), "t": _temperature()}, sort_keys=True)
            cache_key = "llm:" + hashlib.sha256(blob.encode()).hexdigest()
            hit = self.cache.get(cache_key)
            if hit:
                metrics.llm_requests_total.labels(provider=hit.get("provider", "cache"), purpose=purpose,
                                                  outcome="cache_hit").inc()
                return LLMResult(**{**hit, "cached": True, "tool_calls": [],
                                    "latency_seconds": round(time.perf_counter() - started, 3)})

        errors: dict[str, str] = {}
        for provider in providers:
            if not self.breaker.allow(provider.name):
                errors[provider.name] = "circuit open"
                continue
            t0 = time.perf_counter()
            try:
                result = self._call(provider, messages, system, tools, timeout)
            except Exception as exc:
                self.breaker.failure(provider.name)
                errors[provider.name] = str(exc)
                metrics.llm_requests_total.labels(provider=provider.name, purpose=purpose, outcome="error").inc()
                logger.warning("LLM provider failed", extra={"provider": provider.name, "purpose": purpose,
                                                             "error": str(exc)[:300]})
                continue
            self.breaker.success(provider.name)
            elapsed = time.perf_counter() - t0
            result.provider, result.model, result.success = provider.name, provider.model, True
            result.latency_seconds = round(time.perf_counter() - started, 3)
            metrics.llm_requests_total.labels(provider=provider.name, purpose=purpose, outcome="success").inc()
            metrics.llm_request_duration_seconds.labels(provider=provider.name).observe(elapsed)
            for kind in ("input_tokens", "output_tokens"):
                if result.usage.get(kind):
                    metrics.llm_tokens_total.labels(provider=provider.name, kind=kind).inc(result.usage[kind])
            logger.info("LLM call", extra={"provider": provider.name, "model": provider.model, "purpose": purpose,
                                           "latency_s": result.latency_seconds, "tool_calls": len(result.tool_calls),
                                           **result.usage})
            if cache_key and result.text:
                self.cache.put(cache_key, {k: v for k, v in result.as_dict().items() if k != "cached"})
            return result

        metrics.llm_requests_total.labels(provider="none", purpose=purpose, outcome="unavailable").inc()
        return LLMResult(latency_seconds=round(time.perf_counter() - started, 3),
                         error="; ".join(f"{k}: {v}" for k, v in errors.items()) or "No LLM provider configured")

    def generate(self, prompt: str, system_instruction: Optional[str] = None, timeout: float = 20.0,
                 purpose: str = "general", preferred: Optional[str] = None, use_cache: bool = True) -> dict:
        """Plain text generation; returns the legacy dict shape."""
        return self.chat([{"role": "user", "content": prompt}], system_instruction, None, timeout,
                         purpose, preferred, use_cache).as_dict()

    def status(self) -> dict:
        probe = self.generate("Reply with exactly: 'F1 telemetry & simulation engine ready.'",
                              timeout=5.0, purpose="status", use_cache=False)
        return {
            "active_provider": probe["provider"], "model": probe["model"], "available": probe["success"],
            "latency_seconds": probe["latency_seconds"], "error": probe["error"],
            "provider_order": [p.name for p in self.providers()],
            "open_circuits": self.breaker.state(),
            "configured_keys": {
                "gemini_api_key": bool(os.getenv("GEMINI_API_KEY")),
                "gcp_project_id": bool(os.getenv("GCP_PROJECT_ID")),
                "openai_api_key": bool(os.getenv("OPENAI_API_KEY")),
                "ollama_base_url": os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
            },
        }


_gateway: Optional[LLMGateway] = None
_gateway_lock = threading.Lock()


def get_gateway() -> LLMGateway:
    global _gateway
    if _gateway is None:
        with _gateway_lock:
            if _gateway is None:
                from rate_limit_store import default_redis_client
                gw = LLMGateway()
                gw.cache.redis = default_redis_client()
                _gateway = gw
    return _gateway


def set_gateway(gateway: Optional[LLMGateway]) -> None:
    """Swap the process-wide gateway (tests, evals)."""
    global _gateway
    _gateway = gateway
