"""The LLM gateway: fallback, retries, circuit breaker, cache and wire formats."""

from unittest.mock import MagicMock, patch

import pytest

import llm_gateway as gw
from llm_gateway import CircuitBreaker, LLMGateway, LLMResult, ResponseCache, ToolCall, ToolSpec


class FakeProvider(gw.Provider):
    def __init__(self, name, replies=None, configured=True):
        self.name, self._replies, self._configured, self.calls = name, list(replies or []), configured, 0

    @property
    def model(self):
        return f"{self.name}-model"

    def configured(self):
        return self._configured

    def complete(self, messages, system, tools, timeout):
        self.calls += 1
        reply = self._replies.pop(0) if self._replies else LLMResult(text=f"from {self.name}")
        if isinstance(reply, Exception):
            raise reply
        return reply


def _gateway(*providers, retries=0, failures=3):
    return LLMGateway(list(providers), ResponseCache(16, 60), CircuitBreaker(failures, 60), retries=retries)


def test_falls_back_to_the_next_provider():
    a = FakeProvider("a", [RuntimeError("down")])
    b = FakeProvider("b")
    res = _gateway(a, b).generate("hi", use_cache=False)
    assert res["success"] and res["provider"] == "b" and res["text"] == "from b"


def test_unconfigured_providers_are_skipped():
    a = FakeProvider("a", configured=False)
    b = FakeProvider("b")
    assert _gateway(a, b).generate("hi", use_cache=False)["provider"] == "b"
    assert a.calls == 0


def test_all_failing_reports_every_error():
    res = _gateway(FakeProvider("a", [RuntimeError("x")]), FakeProvider("b", [RuntimeError("y")])).generate("hi")
    assert not res["success"] and "a: x" in res["error"] and "b: y" in res["error"]


def test_retryable_errors_are_retried_once():
    a = FakeProvider("a", [gw.RetryableError("429"), LLMResult(text="ok")])
    with patch("llm_gateway.time.sleep"):
        res = _gateway(a, retries=1).generate("hi", use_cache=False)
    assert res["text"] == "ok" and a.calls == 2


def test_circuit_opens_after_repeated_failures():
    a = FakeProvider("a", [RuntimeError("1"), RuntimeError("2")])
    b = FakeProvider("b")
    g = _gateway(a, b, failures=2)
    g.generate("q1", use_cache=False)
    g.generate("q2", use_cache=False)
    g.generate("q3", use_cache=False)
    assert a.calls == 2          # third request skipped the open circuit
    assert "a" in g.breaker.state()


def test_cache_serves_repeat_prompts_and_keys_on_data_version():
    a = FakeProvider("a")
    g = _gateway(a)
    with patch("llm_gateway._data_version", return_value="v1"):
        first = g.generate("same")
        second = g.generate("same")
    assert a.calls == 1 and second["cached"] and second["text"] == first["text"]
    with patch("llm_gateway._data_version", return_value="v2"):
        g.generate("same")
    assert a.calls == 2


def test_tool_calls_are_never_cached():
    a = FakeProvider("a", [LLMResult(tool_calls=[ToolCall("1", "t", {})]), LLMResult(tool_calls=[ToolCall("2", "t", {})])])
    g = _gateway(a)
    tools = [ToolSpec("t", "d", {"type": "object", "properties": {}})]
    g.chat([{"role": "user", "content": "x"}], tools=tools)
    g.chat([{"role": "user", "content": "x"}], tools=tools)
    assert a.calls == 2


def _response(json_body, status=200):
    r = MagicMock()
    r.status_code, r.text = status, "body"
    r.json.return_value = json_body
    return r


def test_gemini_key_goes_in_a_header_not_the_url(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "secret-key")
    body = {"candidates": [{"content": {"parts": [{"text": "Verstappen won."}]}}],
            "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 3}}
    with patch("llm_gateway.requests.post", return_value=_response(body)) as post:
        res = gw.GeminiProvider().complete([{"role": "user", "content": "q"}], "sys", None, 5)
    url, kwargs = post.call_args.args[0], post.call_args.kwargs
    assert "secret-key" not in url and kwargs["headers"]["x-goog-api-key"] == "secret-key"
    assert kwargs["json"]["systemInstruction"]["parts"][0]["text"] == "sys"
    assert res.text == "Verstappen won." and res.usage == {"input_tokens": 7, "output_tokens": 3}


def test_gemini_function_calls_are_parsed_and_schema_sanitised(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    body = {"candidates": [{"content": {"parts": [{"functionCall": {"name": "get_race_results",
                                                                    "args": {"season_year": 2021}}}]}}]}
    tool = ToolSpec("get_race_results", "d", {"type": "object", "additionalProperties": False,
                                               "properties": {"season_year": {"type": "integer", "default": 1}}})
    with patch("llm_gateway.requests.post", return_value=_response(body)) as post:
        res = gw.GeminiProvider().complete([{"role": "user", "content": "q"}], None, [tool], 5)
    decl = post.call_args.kwargs["json"]["tools"][0]["functionDeclarations"][0]
    assert "additionalProperties" not in decl["parameters"]
    assert "default" not in decl["parameters"]["properties"]["season_year"]
    assert res.tool_calls[0].name == "get_race_results" and res.tool_calls[0].arguments == {"season_year": 2021}


def test_openai_tool_round_trip_format(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    body = {"choices": [{"message": {"content": None, "tool_calls": [
        {"id": "c1", "function": {"name": "list_points_systems", "arguments": "{}"}}]}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 2}}
    history = [{"role": "user", "content": "q"},
               {"role": "assistant", "content": "", "tool_calls": [ToolCall("c0", "x", {"a": 1})]},
               {"role": "tool", "tool_call_id": "c0", "name": "x", "content": "{}"}]
    with patch("llm_gateway.requests.post", return_value=_response(body)) as post:
        res = gw.OpenAIProvider().complete(history, None, [ToolSpec("x", "d", {"type": "object"})], 5)
    sent = post.call_args.kwargs["json"]["messages"]
    assert sent[1]["tool_calls"][0]["function"]["arguments"] == '{"a": 1}'
    assert sent[2] == {"role": "tool", "tool_call_id": "c0", "content": "{}"}
    assert res.tool_calls[0].id == "c1"


def test_http_429_is_retryable():
    with patch("llm_gateway.requests.post", return_value=_response({}, status=429)):
        with pytest.raises(gw.RetryableError):
            gw._post("http://x", {}, {}, 1, "X")


def test_cloud_llm_shim_delegates_to_the_gateway():
    import cloud_llm
    fake = _gateway(FakeProvider("a"))
    with patch("cloud_llm.get_gateway", return_value=fake):
        assert cloud_llm.generate_ai_text("hi")["provider"] == "a"
        assert cloud_llm.get_active_provider_name() == "a"
