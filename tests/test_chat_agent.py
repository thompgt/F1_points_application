"""Tool-calling chat (chat_agent.py) and the numeric grounding guard (grounding.py)."""

from unittest.mock import patch

import chat_agent
import grounding
from llm_gateway import CircuitBreaker, LLMGateway, LLMResult, Provider, ResponseCache, ToolCall


class ScriptedProvider(Provider):
    """Returns the queued results in order and records what it was sent."""
    name = "scripted"

    def __init__(self, *results):
        self.results, self.seen = list(results), []

    @property
    def model(self):
        return "scripted-1"

    def configured(self):
        return True

    def complete(self, messages, system, tools, timeout):
        self.seen.append({"messages": list(messages), "tools": [t.name for t in tools or []]})
        return self.results.pop(0)


def _gw(provider):
    return LLMGateway([provider], ResponseCache(8, 60), CircuitBreaker(3, 60), retries=0)


STANDINGS = [{"position": 1, "driver": "Lewis Hamilton", "constructor": "McLaren", "points": 98.0, "wins": 5},
             {"position": 2, "driver": "Felipe Massa", "constructor": "Ferrari", "points": 97.0, "wins": 6}]


# --- grounding ---------------------------------------------------------------

def test_grounding_keeps_supported_and_drops_invented_numbers():
    text = "Hamilton won with 98 points. He beat Massa by 1 point. He also scored 312 laps led."
    report = grounding.check(text, STANDINGS, "Who won 2008?")
    assert "98 points" in report.text and "by 1 point" in report.text
    assert "312" not in report.text and report.unsupported == [312.0] and report.removed_sentences == 1


def test_grounding_accepts_rounding_differences_and_user_numbers():
    ev = [{"points": 387.5}, {"points": 395.5}]
    report = grounding.check("That is 388 points, 8 clear, in the season you asked about, 2023.", ev, "2023?")
    assert report.grounded


def test_grounding_checks_ordinals_and_number_words():
    report = grounding.check("He finished P7. He took seven wins.", STANDINGS)
    assert not report.grounded and 7.0 in report.unsupported


def test_tool_schemas_come_from_fastmcp_and_are_portable():
    specs = {s.name: s for s in chat_agent.tool_specs()}
    assert {"calculate_championship_standings", "get_driver_head_to_head", "get_race_results",
            "list_points_systems", "get_season_races", "get_season_report_url",
            "list_available_season_reports", "search_race_notes"} == set(specs)
    params = specs["get_race_results"].parameters
    assert "anyOf" not in str(params) and "title" not in str(params)
    assert params["properties"]["round_or_name"]["type"] == "string"
    assert "anyOf" not in str(specs["calculate_championship_standings"].parameters)


# --- agent loop --------------------------------------------------------------

def test_agent_calls_tools_renders_data_and_grounds_commentary():
    provider = ScriptedProvider(
        LLMResult(tool_calls=[ToolCall("c1", "calculate_championship_standings", {"season_year": "2008"})]),
        LLMResult(text="Hamilton edged Massa by a single point, 98 to 97. It was decided by 40 points of drama."),
    )
    with patch("chat_agent.run_tool", return_value=STANDINGS) as run:
        out = chat_agent.answer("Who won 2008?", _gw(provider))
    run.assert_called_once_with("calculate_championship_standings", {"season_year": "2008"})
    assert "| **P1** | Lewis Hamilton | McLaren | 98 | 5 |" in out.data_markdown
    assert "98 to 97" in out.commentary and "40" not in out.commentary
    assert out.grounding["removed_sentences"] == 1
    assert out.trace == [{"tool": "calculate_championship_standings", "arguments": {"season_year": "2008"}}]
    # The tool result went back to the model as a tool message.
    assert provider.seen[1]["messages"][-1]["role"] == "tool"
    assert "search_race_notes" in provider.seen[0]["tools"]


def test_agent_returns_none_without_tool_calls_so_rules_can_answer():
    assert chat_agent.answer("hi", _gw(ScriptedProvider(LLMResult(text="Hello!")))) is None


def test_agent_returns_none_when_no_model_is_reachable():
    class Down(ScriptedProvider):
        def complete(self, *a, **k):
            raise RuntimeError("offline")
    assert chat_agent.answer("Who won 2008?", _gw(Down())) is None


def test_bad_tool_arguments_come_back_as_an_error_not_a_crash():
    result = chat_agent.run_tool("get_race_results", {"season_year": "not a year"})
    assert "error" in result


def test_unknown_tool_is_an_error():
    assert chat_agent.run_tool("drop_tables", {}) == {"error": "unknown tool drop_tables"}


def test_chat_endpoint_agent_mode(monkeypatch):
    from fastapi.testclient import TestClient

    from cloud_llm import CloudLLMService
    from dependencies import get_cloud_llm_service
    from main import app

    monkeypatch.setenv("ENABLE_CHAT_LLM", "true")
    monkeypatch.setenv("ENABLE_AI_RATE_LIMITING", "false")
    provider = ScriptedProvider(
        LLMResult(tool_calls=[ToolCall("c1", "calculate_championship_standings", {"season_year": 2008})]),
        LLMResult(text="Hamilton won by 1 point."),
    )
    app.dependency_overrides[get_cloud_llm_service] = lambda: CloudLLMService(_gw(provider))
    try:
        with patch("chat_agent.run_tool", return_value=STANDINGS):
            data = TestClient(app).post("/api/chat", json={"message": "Who won 2008?"}).json()
    finally:
        app.dependency_overrides.clear()
    assert data["mode"] == "agent" and data["tool_called"] == "calculate_championship_standings"
    assert "Lewis Hamilton" in data["data_markdown"] and data["commentary"] == "Hamilton won by 1 point."
    assert data["grounding"]["grounded"] is True
