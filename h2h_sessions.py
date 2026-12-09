"""Head-to-head across every session two drivers can be compared in.

A weekend has several sessions where two drivers meet: the qualifying
classification, each knockout part (Q1, Q2, Q3), the starting grid and the race.
One row per (race, driver, session) is the ``marts.driver_sessions`` model of the
lake (lake/sql/marts/03_driver_sessions.sql); without the warehouse the same
frame is built here from results and qualifying, so the app works from CSVs too.

For each session only weekends where *both* drivers have a row count, so a Q3
record is never inflated by a driver who did not reach Q3. In the race both must
be classified: a retirement says nothing about who was faster. Qualifying pace
compares lap times in the deepest part both drivers ran on the same weekend,
because the track gets faster from Q1 to Q3.
"""

from __future__ import annotations

from typing import Iterable, Optional

import pandas as pd

SESSIONS = ("QUALIFYING", "Q1", "Q2", "Q3", "GRID", "RACE")
TIMED = ("Q1", "Q2", "Q3")
LABELS = {"QUALIFYING": "Qualifying", "Q1": "Q1", "Q2": "Q2", "Q3": "Q3", "GRID": "Starting grid", "RACE": "Race"}
COLUMNS = ["raceId", "driverId", "constructorId", "session", "position", "time_s", "classified"]


def lap_seconds(text: pd.Series) -> pd.Series:
    """'1:29.708' -> 89.708, '75.2' -> 75.2; anything else -> NaN."""
    parts = text.astype(object).where(text.notna(), "").astype(str).str.extract(r"^(?:(\d+):)?(\d+(?:\.\d+)?)$")
    minutes = pd.to_numeric(parts[0], errors="coerce").fillna(0.0)
    return minutes * 60 + pd.to_numeric(parts[1], errors="coerce")


def build_driver_sessions(results: pd.DataFrame, qualifying: Optional[pd.DataFrame]) -> pd.DataFrame:
    """The pandas twin of marts.driver_sessions, for when the warehouse is not built."""
    res = results[["raceId", "driverId", "constructorId", "grid", "positionOrder", "positionText", "milliseconds"]]
    classified = res["positionText"].astype(str).str.fullmatch(r"\d+")
    frames = [
        pd.DataFrame({"raceId": res["raceId"], "driverId": res["driverId"], "constructorId": res["constructorId"],
                      "session": "RACE", "position": res["positionOrder"],
                      "time_s": pd.to_numeric(res["milliseconds"], errors="coerce") / 1000.0,
                      "classified": classified}),
    ]
    grid = res[res["grid"] > 0]
    frames.append(pd.DataFrame({"raceId": grid["raceId"], "driverId": grid["driverId"],
                                "constructorId": grid["constructorId"], "session": "GRID",
                                "position": grid["grid"], "time_s": float("nan"), "classified": True}))
    if qualifying is not None and not qualifying.empty:
        q = qualifying[qualifying["position"].notna()]
        frames.append(pd.DataFrame({"raceId": q["raceId"], "driverId": q["driverId"],
                                    "constructorId": q["constructorId"], "session": "QUALIFYING",
                                    "position": q["position"], "time_s": float("nan"), "classified": True}))
        for part in TIMED:
            col = part.lower()
            if col not in qualifying:
                continue
            laps = qualifying[["raceId", "driverId", "constructorId"]].assign(time_s=lap_seconds(qualifying[col]))
            laps = laps[laps["time_s"] > 0]
            laps = laps.assign(session=part, classified=True,
                               position=laps.groupby("raceId")["time_s"].rank(method="min"))
            frames.append(laps)
    out = pd.concat(frames, ignore_index=True)[COLUMNS]
    out["position"] = pd.to_numeric(out["position"], errors="coerce")
    out["classified"] = out["classified"].astype(bool)
    return out


def _pair(sessions: pd.DataFrame, d1: int, d2: int, race_ids: Optional[Iterable[int]]) -> pd.DataFrame:
    """One row per (race, session) where both drivers have a row: *_1 and *_2 columns."""
    df = sessions[sessions["driverId"].isin([d1, d2])]
    if race_ids is not None:
        df = df[df["raceId"].isin(list(race_ids))]
    one = df[df["driverId"] == d1].drop(columns="driverId")
    two = df[df["driverId"] == d2].drop(columns="driverId")
    return one.merge(two, on=["raceId", "session"], suffixes=("_1", "_2"))


def _median(series: pd.Series) -> Optional[float]:
    s = series.dropna()
    return round(float(s.median()), 3) if not s.empty else None


def compare(sessions: pd.DataFrame, d1: int, d2: int, race_ids: Optional[Iterable[int]] = None) -> dict:
    """Session-by-session record of driver 1 against driver 2.

    Gaps are driver 1 minus driver 2: a negative lap-time gap means driver 1 was faster.
    """
    both = _pair(sessions, d1, d2, race_ids)
    rows = []
    for session in SESSIONS:
        s = both[both["session"] == session]
        excluded = 0
        if session == "RACE":
            fair = s["classified_1"] & s["classified_2"]
            excluded = int((~fair).sum())
            s = s[fair]
        p1, p2 = s["position_1"], s["position_2"]
        row = {
            "session": session,
            "label": LABELS[session],
            "comparable": int(len(s)),
            "driver1_ahead": int((p1 < p2).sum()),
            "driver2_ahead": int((p2 < p1).sum()),
            "ties": int((p1 == p2).sum()),
            "avg_position_delta": round(float((p1 - p2).mean()), 2) if len(s) else None,
            "excluded_not_both_classified": excluded if session == "RACE" else None,
        }
        if session in TIMED:
            row["median_gap_s"] = _median(s["time_s_1"] - s["time_s_2"])
            row["median_gap_pct"] = _median((s["time_s_1"] / s["time_s_2"] - 1) * 100)
        rows.append(row)
    return {"sessions": rows, "quali_pace": quali_pace(both)}


def deepest_common_laps(both: pd.DataFrame) -> pd.DataFrame:
    """Per race, the latest knockout part (Q3 > Q2 > Q1) both drivers set a time in."""
    laps = both[both["session"].isin(TIMED)].dropna(subset=["time_s_1", "time_s_2"])
    if laps.empty:
        return laps.assign(gap_s=pd.Series(dtype=float), gap_pct=pd.Series(dtype=float))
    order = {s: i for i, s in enumerate(TIMED)}
    laps = laps.assign(_depth=laps["session"].map(order)).sort_values(["raceId", "_depth"])
    laps = laps.groupby("raceId").tail(1).drop(columns="_depth")
    return laps.assign(gap_s=laps["time_s_1"] - laps["time_s_2"],
                       gap_pct=(laps["time_s_1"] / laps["time_s_2"] - 1) * 100)


def quali_pace(both: pd.DataFrame) -> dict:
    laps = deepest_common_laps(both)
    return {
        "weekends": int(len(laps)),
        "driver1_faster": int((laps["gap_s"] < 0).sum()),
        "driver2_faster": int((laps["gap_s"] > 0).sum()),
        "median_gap_s": _median(laps["gap_s"]),
        "median_gap_pct": _median(laps["gap_pct"]),
        "by_session": {s: int((laps["session"] == s).sum()) for s in TIMED},
    }


def per_race(sessions: pd.DataFrame, d1: int, d2: int, race_ids: Optional[Iterable[int]] = None) -> dict[int, dict]:
    """Per raceId: both qualifying positions and the lap-time gap in the deepest common part."""
    df = sessions[sessions["driverId"].isin([d1, d2])]
    if race_ids is not None:
        df = df[df["raceId"].isin(list(race_ids))]
    quali = df[df["session"] == "QUALIFYING"].set_index(["raceId", "driverId"])["position"]
    out: dict[int, dict] = {}
    for race_id in df["raceId"].unique():
        def pos(driver):
            value = quali.get((race_id, driver))
            return int(value) if value is not None and pd.notna(value) else None
        out[int(race_id)] = {"quali1": pos(d1), "quali2": pos(d2), "gap_s": None, "session": None}
    for r in deepest_common_laps(_pair(sessions, d1, d2, race_ids)).itertuples():
        out.setdefault(int(r.raceId), {"quali1": None, "quali2": None})
        out[int(r.raceId)].update(gap_s=round(float(r.gap_s), 3), session=r.session)
    return out
