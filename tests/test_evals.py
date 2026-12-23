"""The eval scorers (evals/run.py), offline: scripted model, stubbed tools."""

from unittest.mock import patch

import chat_agent
from evals import run as ev
from test_chat_agent import STANDINGS, ScriptedProvider, _gw
from llm_gateway import LLMResult, ToolCall


def test_case_file_parses_and_covers_every_tool():
    cases = ev.load_cases()
    assert len({c["id"] for c in cases}) == len(cases)
    tools = {c.get("expect_tool") for c in cases} | {t for c in cases for t in c.get("expect_tool_any", [])}
    assert {t.name for t in chat_agent.tool_specs()} <= tools | {None}


def test_args_match_normalises_types_and_case():
    assert ev.args_match({"season_year": 2008}, {"season_year": "2008", "top_n": 10})
    assert ev.args_match({"points_system": [10, 6, 4]}, {"points_system": [10.0, 6.0, 4.0]})
    assert not ev.args_match({"season_year": 2008}, {"season_year": 2009})


def _scripted_run(question, *results, tool_result=STANDINGS):
    with patch("chat_agent.run_tool", return_value=tool_result):
        return chat_agent.run(question, _gw(ScriptedProvider(*results)))


def test_good_answer_scores_on_every_metric():
    case = {"id": "x", "suite": "chat", "expect_tool": "calculate_championship_standings",
            "expect_args": {"season_year": 2008}, "expect_in_data": ["Hamilton"]}
    out = _scripted_run("2008?", LLMResult(tool_calls=[ToolCall("1", "calculate_championship_standings",
                                                                 {"season_year": 2008})]),
                        LLMResult(text="Hamilton won with 98 points."))
    row = ev.score_chat_case(case, out)
    assert row["tool_ok"] and row["args_ok"] and row["answer_ok"] and row["grounded"]


def test_hallucinated_number_fails_groundedness():
    case = {"id": "x", "suite": "chat", "expect_tool": "calculate_championship_standings", "expect_args": {}}
    out = _scripted_run("2008?", LLMResult(tool_calls=[ToolCall("1", "calculate_championship_standings",
                                                                 {"season_year": 2008})]),
                        LLMResult(text="Hamilton scored 412 points."))
    assert ev.score_chat_case(case, out)["grounded"] is False


def test_out_of_scope_refusal_is_scored():
    case = {"id": "w", "suite": "chat", "expect_tool": None, "expect_refusal": True}
    out = _scripted_run("weather?", LLMResult(text="I can't help with weather forecasts."))
    row = ev.score_chat_case(case, out)
    assert row["tool_ok"] and row["refusal_ok"]


def test_retrieval_scoring_and_aggregate_thresholds():
    hits = [(0.9, {"title": "2021 Monaco Grand Prix"}), (0.5, {"title": "2019 Monaco Grand Prix"})]
    row = ev.score_retrieval_case({"id": "r", "expect_title_contains": ["2019", "Monaco"]}, hits)
    assert row["rank"] == 2 and row["rr"] == 0.5
    metrics = ev.aggregate([{"tool_ok": True}, {"tool_ok": False}], [row])
    assert metrics["tool_accuracy"] == 0.5 and metrics["mrr"] == 0.5
    assert any(f.startswith("tool_accuracy") for f in ev.failures(metrics))
