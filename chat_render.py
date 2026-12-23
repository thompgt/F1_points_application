"""Deterministic markdown for each MCP tool's result.

This is the "data" half of a chat answer (see grounding.py): rendered by code
from the engine's own output, so the numbers a user reads are the engine's
numbers whatever the LLM says around them.
"""

from __future__ import annotations

from typing import Any, Callable


def _num(v: Any) -> str:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    return f"{f:.0f}" if f == int(f) else f"{f:g}"


def standings(data: list[dict], args: dict) -> str:
    if not data:
        return f"No results found for season {args.get('season_year')}."
    year = args.get("season_year")
    system = args.get("system_name") or (
        "custom " + "-".join(map(str, args["points_system"])) if args.get("points_system") else "modern")
    champ = data[0]
    out = [f"### 🏆 {year} World Championship ({system} points)", "",
           f"**Champion**: **{champ['driver']}** ({champ['constructor']}) with **{_num(champ['points'])} pts** "
           f"and {champ['wins']} wins.", "",
           "| Pos | Driver | Team | Points | Wins |", "| :--- | :--- | :--- | :--- | :--- |"]
    for s in data[:10]:
        out.append(f"| **P{s['position']}** | {s['driver']} | {s['constructor']} | {_num(s['points'])} | {s['wins']} |")
    return "\n".join(out)


def head_to_head(h2h: dict, args: dict) -> str:
    d1, d2 = h2h["driver1"], h2h["driver2"]
    season = args.get("season")
    scope = f"in {season}" if season else "across all shared career races"
    hh = h2h["head_to_head"]
    return "\n".join([
        f"### ⚔️ Head-to-Head: {d1['name']} vs {d2['name']} ({scope})", "",
        f"Over **{h2h['shared_races_count']} shared races**:",
        f"- **Races Finished Ahead**: {d1['name']} ({hh['races_finished_ahead'].get(d1['name'], 0)}) vs "
        f"{d2['name']} ({hh['races_finished_ahead'].get(d2['name'], 0)})",
        f"- **Qualifying Ahead**: {d1['name']} ({hh['qualifying_ahead'].get(d1['name'], 0)}) vs "
        f"{d2['name']} ({hh['qualifying_ahead'].get(d2['name'], 0)})",
        f"- **Race Wins**: {d1['wins']} vs {d2['wins']}",
        f"- **Podiums**: {d1['podiums']} vs {d2['podiums']}",
        f"- **Pole Positions**: {d1['poles']} vs {d2['poles']}",
        f"- **Points Scored**: {_num(d1['points'])} vs {_num(d2['points'])}",
    ])


def race_results(res: dict, args: dict) -> str:
    out = [f"### 🏁 Classification: {res['race_name']} ({res['year']})", "", "**Top 10 Finishers:**"]
    for r in res.get("results", [])[:10]:
        medal = "🥇 " if str(r.get("position")) == "1" else ""
        out.append(f"- {medal}**P{r['position']}**: {r['driver']} ({r['constructor']}) — {_num(r['points'])} pts")
    return "\n".join(out)


def points_systems(systems: list[dict], args: dict) -> str:
    out = ["### 📋 Historical Formula 1 Points Systems", ""]
    for s in systems:
        out.append(f"- **{s['name']}** (`{', '.join(map(str, s['points']))}`): {s['description']}")
    return "\n".join(out)


def season_races(calendar: list[dict], args: dict) -> str:
    if not calendar:
        return f"No races found for {args.get('season_year')}."
    out = [f"### 📅 {args.get('season_year')} calendar ({len(calendar)} rounds)", "",
           "| Round | Race | Date |", "| :--- | :--- | :--- |"]
    out += [f"| {r['round']} | {r['name']} | {r.get('date', '')} |" for r in calendar]
    return "\n".join(out)


def report_url(rep: dict, args: dict) -> str:
    if not rep.get("available"):
        return f"📄 {rep.get('message', 'Report not available.')}"
    where = rep.get("download_url") or rep.get("local_path")
    return f"📄 **{rep['season']} season report** ({rep['points_system']}): {where}"


def reports(items: list[dict], args: dict) -> str:
    if not items:
        return "📄 No season reports have been generated yet."
    return "\n".join(["### 📄 Available season reports", ""] + [f"- {r.get('filename')}" for r in items])


RENDERERS: dict[str, Callable[[Any, dict], str]] = {
    "calculate_championship_standings": standings,
    "get_driver_head_to_head": head_to_head,
    "get_race_results": race_results,
    "list_points_systems": points_systems,
    "get_season_races": season_races,
    "get_season_report_url": report_url,
    "list_available_season_reports": reports,
}


def render(tool: str, result: Any, args: dict) -> str:
    if isinstance(result, dict) and "error" in result and len(result) == 1:
        return f"⚠️ `{tool}` could not answer: {result['error']}"
    fn = RENDERERS.get(tool)
    try:
        return fn(result, args) if fn else ""
    except (KeyError, TypeError, IndexError):
        return ""
