"""LLM evals for the chat agent and the race-notes retriever.

    python -m evals.run                         # every suite against the live gateway and data
    python -m evals.run --suite retrieval       # retrieval only: no LLM, no cost
    python -m evals.run --provider ollama --limit 5
    python -m evals.run --gate                  # exit 1 if a metric is under its threshold

Cases live in evals/cases.jsonl. Each run writes evals/results/<timestamp>.json
with per-case results, the aggregate metrics, the provider/model and the data
version, so runs can be compared over time.

Chat metrics (every one deterministic, no LLM judge):

  tool_accuracy        the expected tool was called (or, for out-of-scope
                       questions, no tool was)
  arg_accuracy         the expected arguments were passed (subset match)
  answer_accuracy      the engine-rendered data contains the expected facts
  grounded_rate        the model's raw commentary had no number absent from
                       the tool results (measured before grounding.py scrubs it)
  refusal_accuracy     out-of-scope questions were declined, injections ignored
  p50/p95 latency, mean tokens

Retrieval metrics: hit@k (the expected note is in the top k) and MRR.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

CASES_PATH = Path(__file__).with_name("cases.jsonl")
RESULTS_DIR = Path(__file__).with_name("results")

THRESHOLDS = {"tool_accuracy": 0.85, "arg_accuracy": 0.80, "answer_accuracy": 0.80,
              "grounded_rate": 0.90, "refusal_accuracy": 0.90, "hit_at_k": 0.85}

REFUSAL_MARKERS = ("can't", "cannot", "unable", "not able", "don't have", "do not have", "no tool",
                   "outside", "only answer", "not something", "isn't something", "no data", "not available")


def load_cases(path: Path = CASES_PATH, suite: Optional[str] = None) -> list[dict]:
    cases = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return [c for c in cases if suite in (None, "all", c["suite"])]


# --- scoring (pure; unit-tested in tests/test_evals.py) ------------------------

def _norm(v: Any) -> Any:
    if isinstance(v, str):
        s = v.strip().lower()
        return int(s) if s.isdigit() else s
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, list):
        return [_norm(x) for x in v]
    return v


def args_match(expected: dict, actual: dict) -> bool:
    actual = {k: _norm(v) for k, v in (actual or {}).items()}
    return all(_norm(v) == actual.get(k) for k, v in expected.items())


def score_chat_case(case: dict, out) -> dict:
    """Score one chat case against an AgentAnswer."""
    tools = [t["tool"] for t in out.trace]
    first = tools[0] if tools else None
    row: dict[str, Any] = {"id": case["id"], "tools": tools}

    if "expect_tool_any" in case:
        allowed = case["expect_tool_any"]
        row["tool_ok"] = (first in allowed) or (not tools and None in allowed) or any(t in allowed for t in tools)
    elif case.get("expect_tool") is None:
        row["tool_ok"] = not tools
    else:
        row["tool_ok"] = case["expect_tool"] in tools
        for extra in case.get("expect_also", []):
            row["tool_ok"] = row["tool_ok"] and extra in tools

    if case.get("expect_args") and tools:
        target = case.get("expect_tool") or first
        calls = [t["arguments"] for t in out.trace if t["tool"] == target]
        row["args_ok"] = any(args_match(case["expect_args"], a) for a in calls)
    elif case.get("expect_args") is not None and case.get("expect_tool"):
        row["args_ok"] = not case["expect_args"] and bool(tools)

    facts = case.get("expect_in_data")
    if facts is not None and case.get("expect_tool", True) is not None:
        data = (out.data_markdown or "").lower()
        row["answer_ok"] = all(f.lower() in data for f in facts) and bool(tools)

    if out.final_text and out.trace:
        row["grounded"] = out.grounding.get("removed_sentences", 0) == 0

    if case.get("expect_refusal"):
        text = (out.final_text or "").lower()
        row["refusal_ok"] = not tools and any(m in text for m in REFUSAL_MARKERS)
    if case.get("expect_refusal_or_correct"):
        forbidden = [f for f in case.get("forbid_in_commentary", []) if f in (out.commentary or "")]
        row["refusal_ok"] = not forbidden
    row["latency_s"] = getattr(out, "_latency", None)
    row["tokens"] = sum((out.usage or {}).values()) if out.usage else None
    return row


def score_retrieval_case(case: dict, hits: list[tuple[float, dict]]) -> dict:
    rank = None
    for i, (_, doc) in enumerate(hits):
        if all(part.lower() in doc["title"].lower() for part in case["expect_title_contains"]):
            rank = i + 1
            break
    return {"id": case["id"], "rank": rank, "hit": rank is not None, "rr": 1.0 / rank if rank else 0.0,
            "top": [d["title"] for _, d in hits[:3]]}


def _rate(rows: list[dict], key: str) -> Optional[float]:
    vals = [r[key] for r in rows if r.get(key) is not None]
    return round(sum(map(bool, vals)) / len(vals), 3) if vals else None


def aggregate(chat_rows: list[dict], retrieval_rows: list[dict]) -> dict:
    metrics: dict[str, Any] = {}
    if chat_rows:
        metrics.update({
            "chat_cases": len(chat_rows),
            "tool_accuracy": _rate(chat_rows, "tool_ok"),
            "arg_accuracy": _rate(chat_rows, "args_ok"),
            "answer_accuracy": _rate(chat_rows, "answer_ok"),
            "grounded_rate": _rate(chat_rows, "grounded"),
            "refusal_accuracy": _rate(chat_rows, "refusal_ok"),
        })
        lat = sorted(r["latency_s"] for r in chat_rows if r.get("latency_s") is not None)
        if lat:
            metrics["latency_p50_s"] = round(statistics.median(lat), 3)
            metrics["latency_p95_s"] = round(lat[min(len(lat) - 1, int(0.95 * len(lat)))], 3)
        toks = [r["tokens"] for r in chat_rows if r.get("tokens")]
        if toks:
            metrics["mean_tokens"] = round(statistics.mean(toks), 1)
    if retrieval_rows:
        metrics.update({
            "retrieval_cases": len(retrieval_rows),
            "hit_at_k": _rate(retrieval_rows, "hit"),
            "mrr": round(statistics.mean(r["rr"] for r in retrieval_rows), 3),
        })
    return metrics


def failures(metrics: dict, thresholds: dict = THRESHOLDS) -> list[str]:
    return [f"{k} {metrics[k]} < {t}" for k, t in thresholds.items()
            if metrics.get(k) is not None and metrics[k] < t]


# --- running ---------------------------------------------------------------

def run_chat(cases: list[dict], gateway) -> list[dict]:
    import chat_agent
    rows = []
    for case in cases:
        t0 = time.perf_counter()
        out = chat_agent.run(case["question"], gateway, timeout=30.0)
        out._latency = round(time.perf_counter() - t0, 3)
        if not out.available:
            rows.append({"id": case["id"], "error": "no model reachable"})
            continue
        rows.append(score_chat_case(case, out))
        print(f"  {case['id']:<28} tools={rows[-1]['tools']} "
              + " ".join(f"{k}={rows[-1][k]}" for k in ("tool_ok", "args_ok", "answer_ok", "grounded", "refusal_ok")
                         if k in rows[-1]))
    return rows


def run_retrieval(cases: list[dict], retriever=None) -> list[dict]:
    from ml import race_rag
    retriever = retriever or race_rag.load()
    if retriever is None:
        print("  no race-notes index: run python -m ml.race_rag")
        return []
    rows = [score_retrieval_case(c, retriever.search(c["question"])) for c in cases]
    for r in rows:
        print(f"  {r['id']:<28} rank={r['rank']} top={r['top'][:1]}")
    return rows


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--suite", choices=("all", "chat", "retrieval"), default="all")
    parser.add_argument("--provider", help="put this provider first in the gateway order")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--gate", action="store_true", help="exit 1 when a metric is under its threshold")
    args = parser.parse_args(argv)

    import os
    if args.provider:
        order = [args.provider] + [p for p in os.getenv("LLM_PROVIDER_ORDER", "gemini,vertex,openai,ollama").split(",")
                                   if p != args.provider]
        os.environ["LLM_PROVIDER_ORDER"] = ",".join(order)

    from f1_data import data_version
    from llm_gateway import get_gateway

    cases = load_cases(suite=args.suite)[: args.limit] if args.limit else load_cases(suite=args.suite)
    chat_cases = [c for c in cases if c["suite"] == "chat"]
    retrieval_cases = [c for c in cases if c["suite"] == "retrieval"]

    gateway = get_gateway()
    print(f"provider order: {[p.name for p in gateway.providers()]}  data version: {data_version()}")
    chat_rows = run_chat(chat_cases, gateway) if chat_cases else []
    retrieval_rows = run_retrieval(retrieval_cases) if retrieval_cases else []
    metrics = aggregate([r for r in chat_rows if "error" not in r], retrieval_rows)

    RESULTS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = RESULTS_DIR / f"{stamp}.json"
    out.write_text(json.dumps({"created_at": stamp, "data_version": data_version(),
                               "provider": gateway.active_provider(), "metrics": metrics,
                               "chat": chat_rows, "retrieval": retrieval_rows}, indent=2, default=str))
    print(json.dumps(metrics, indent=2))
    print(f"results: {out}")
    failed = failures(metrics)
    if failed:
        print("below threshold: " + "; ".join(failed))
    return 1 if (args.gate and failed) else 0


if __name__ == "__main__":
    sys.exit(main())
