"""Race strategy optimiser built on the degradation model.

For one race it predicts the time cost of every 1-, 2- and 3-stop plan, picks the
fastest, and scores each driver's actual pit stops against it.

How a plan is costed: each racing lap costs the model's predicted ``delta_s``
for that lap's tyre age and stint, in clean air (fuel burn is the same for
every plan, so it cancels); each stop costs
the race's pit loss. A stop on a lap the field ran under safety car or VSC costs
less (``SC_PIT_DISCOUNT``), so the optimum uses hindsight about when the
neutralisations came. Driver pace cancels out (``delta_s`` is relative to each
driver's own reference), so every driver can be scored against the same plan.

Without compound data (the free Ergast + Jolpica source) the plan is about how
many stops and when, not which tyres.
"""

from __future__ import annotations

from functools import lru_cache
from itertools import combinations
from typing import Optional

import numpy as np
import pandas as pd

from ml import degradation, tyre_store
from ml.features import neutralised_laps

SC_PIT_DISCOUNT = 0.5      # a stop under safety car / VSC costs about half
MIN_STINT = 5              # no plan has a stint shorter than this
MAX_STOPS = 3
THREE_STOP_STEP = 2        # 3-stop plans are searched on every other lap
CURVE_LAPS = 40            # tyre ages shown on the degradation curve


class LapCostTable:
    """Predicted ``delta_s`` for every (stint, race lap, tyre age) of one race."""

    def __init__(self, model, total_laps: int, circuit_id: int, compound: str, track_temp: Optional[float]):
        self.total_laps = total_laps
        laps = np.arange(1, total_laps + 1)
        rows = [
            {"stint": s, "lap": lap, "tyre_life": age}
            for s in range(1, MAX_STOPS + 2)
            for lap in laps
            for age in range(1, lap + 1)
        ]
        grid = pd.DataFrame(rows)
        grid["in_traffic"] = 0
        grid["compound"] = compound
        grid["circuitId"] = circuit_id
        grid["track_temp"] = track_temp
        grid["delta_s"] = degradation.predict(model, grid)
        self._table = np.full((MAX_STOPS + 2, total_laps + 1, total_laps + 1), np.nan)
        self._table[grid["stint"], grid["lap"], grid["tyre_life"]] = grid["delta_s"]

    def cost(self, stint: int, lap: int, age: int) -> float:
        return float(self._table[min(stint, MAX_STOPS + 1), lap, age])

    def curve(self, lap: int, max_age: int) -> list[dict]:
        return [{"tyre_age": a, "delta_s": round(self.cost(1, max(lap, a), a), 3)} for a in range(1, max_age + 1)]


def plan_cost(table: LapCostTable, stops: tuple[int, ...], pit_loss: float, sc_laps: set[int]) -> float:
    """Predicted time (s) of racing the whole distance stopping at the end of ``stops`` laps."""
    total, stint, age = 0.0, 1, 0
    stop_set = set(stops)
    for lap in range(1, table.total_laps + 1):
        age += 1
        total += table.cost(stint, lap, age)
        if lap in stop_set:
            total += pit_loss * (SC_PIT_DISCOUNT if lap in sc_laps else 1.0)
            stint, age = stint + 1, 0
    return total


def candidate_plans(total_laps: int):
    last = total_laps - MIN_STINT
    for p in range(MIN_STINT, last + 1):
        yield (p,)
    for a, b in combinations(range(MIN_STINT, last + 1), 2):
        if b - a >= MIN_STINT:
            yield (a, b)
    for a, b, c in combinations(range(MIN_STINT, last + 1, THREE_STOP_STEP), 3):
        if b - a >= MIN_STINT and c - b >= MIN_STINT:
            yield (a, b, c)


def actual_stops(driver_laps: pd.DataFrame, total_laps: int) -> tuple[int, ...]:
    """Laps a driver pitted at the end of (a final-lap 'stop' is the finish, not a stop)."""
    pits = driver_laps.loc[driver_laps["pit_in"] == 1, "lap"].astype(int)
    return tuple(sorted(p for p in pits if MIN_STINT // 2 <= p < total_laps))


@lru_cache(maxsize=64)
def analyse_race(race_id: int) -> Optional[dict]:
    """Optimal strategy and per-driver strategy scores for one race, or None if no data/model."""
    model = degradation.load()
    laps = tyre_store.load_laps([race_id])
    if model is None or laps.empty:
        return None
    info = laps.iloc[0]
    total_laps = int(info["total_laps"])
    pit_loss = float(info["pit_loss_s"]) if pd.notna(info["pit_loss_s"]) else tyre_store.DEFAULT_PIT_LOSS_S
    compound = laps["compound"].mode().iat[0] if laps["compound"].notna().any() else "UNKNOWN"
    track_temp = float(info["track_temp"]) if pd.notna(info["track_temp"]) else None
    sc_laps = set(neutralised_laps(laps)["lap"].astype(int))

    table = LapCostTable(model, total_laps, int(info["circuitId"]), compound, track_temp)
    scored = [(plan_cost(table, plan, pit_loss, sc_laps), plan) for plan in candidate_plans(total_laps)]
    best_cost, best_plan = min(scored)

    by_stops: dict[int, tuple[float, tuple]] = {}
    for cost, plan in scored:
        if len(plan) not in by_stops or cost < by_stops[len(plan)][0]:
            by_stops[len(plan)] = (cost, plan)

    drivers = []
    for (driver_id, code), group in laps.groupby(["driverId", "code"], dropna=False):
        if pd.isna(driver_id) or group["lap"].max() < total_laps - 1:
            continue  # retired: no complete strategy to score
        stops = actual_stops(group, total_laps)
        if not stops:
            continue
        cost = plan_cost(table, stops, pit_loss, sc_laps)
        drivers.append({
            "driverId": int(driver_id),
            "code": code,
            "stops": list(stops),
            "under_sc": [s for s in stops if s in sc_laps],
            "time_lost_s": round(cost - best_cost, 2),
        })
    drivers.sort(key=lambda d: d["time_lost_s"])

    return {
        "raceId": int(race_id),
        "total_laps": total_laps,
        "pit_loss_s": round(pit_loss, 2),
        "compound_data": compound != "UNKNOWN",
        "neutralised_laps": sorted(sc_laps),
        "optimal": {"stops": list(best_plan), "stop_count": len(best_plan)},
        "alternatives": [
            {"stop_count": n, "stops": list(plan), "slower_by_s": round(cost - best_cost, 2)}
            for n, (cost, plan) in sorted(by_stops.items())
        ],
        "drivers": drivers,
        "best_strategist": drivers[0] if drivers else None,
        "degradation_curve": table.curve(total_laps // 2, min(CURVE_LAPS, total_laps)),
        "model": degradation.load_metrics(),
    }
