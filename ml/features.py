"""Clean laps and model features from the tyre store.

A raw lap time mixes many effects: tyre wear, fuel burn, traffic, safety cars,
pit stops, the driver's own pace. The degradation model should only see
the first three, so this module:

* drops laps that are not representative: lap 1, in- and out-laps, safety
  car / VSC laps (laps where the whole field slowed), and outliers;
* removes the fuel effect with a fixed correction (``FUEL_S_PER_LAP`` for every
  lap of fuel still on board). Fuel and tyre age both fall as a stint goes
  on, so a model that had to learn both from lap times alone mixes them up;
* measures wear within each stint: ``delta_s`` is a lap's fuel-corrected time
  minus the same driver's first clean laps on that set of tyres. That takes
  out the driver's pace and the compound's base pace (unknown without
  FastF1), and leaves how fast the tyres fade;
* adds the features the model uses: tyre age, gap to the car ahead (traffic),
  circuit, compound, track temperature.
"""

from __future__ import annotations

import pandas as pd

# A lap where the field's median time is this much slower than the race's
# median is a safety car / VSC / red-flag lap for everyone.
NEUTRALISED_FACTOR = 1.07
# Inside one driver's race, a lap this much slower than their median is an
# incident (spin, damage, blue flags), not tyre wear.
OUTLIER_FACTOR = 1.05
# Closer than this to the car ahead counts as running in traffic (dirty air).
TRAFFIC_GAP_S = 1.5
# A stint's reference pace: the mean of its first few clean laps.
STINT_BASE_LAPS = 3
# Stints with fewer clean laps than this say little about wear.
MIN_STINT_LAPS = 6
# Lap time cost of carrying one more lap's worth of fuel: the usual rule of
# thumb, ~0.03 s per kg at ~1.7 kg a lap. Applied, not learned.
FUEL_S_PER_LAP = 0.05

# Stint number is left out on purpose: later stints are usually on harder
# tyres, so without compounds it would stand in for the compound.
FEATURES = ["tyre_life", "in_traffic", "compound", "circuitId", "track_temp"]
CATEGORICAL = ["compound", "circuitId"]


def neutralised_laps(laps: pd.DataFrame) -> pd.DataFrame:
    """(raceId, lap) pairs run under safety car, VSC or red flag.

    In- and out-laps are left out of the field's median, or a lap where most
    of the field pitted would look like a safety car.
    """
    racing = laps[(laps["pit_in"] == 0) & (laps["pit_out"] == 0)]
    field = racing.groupby(["raceId", "lap"])["lap_time_s"].median().rename("field_median").reset_index()
    race_median = field.groupby("raceId")["field_median"].transform("median")
    flagged = field[field["field_median"] > race_median * NEUTRALISED_FACTOR]
    return flagged[["raceId", "lap"]]


def add_gaps(laps: pd.DataFrame) -> pd.DataFrame:
    """Gap in seconds to the car one position ahead at the end of each lap."""
    laps = laps.sort_values(["raceId", "driverId", "lap"]).copy()
    laps["elapsed_s"] = laps.groupby(["raceId", "driverId"])["lap_time_s"].cumsum()
    ordered = laps.sort_values(["raceId", "lap", "elapsed_s"])
    laps["gap_ahead_s"] = ordered.groupby(["raceId", "lap"])["elapsed_s"].diff()
    return laps


def build_features(laps: pd.DataFrame) -> pd.DataFrame:
    """Clean, representative laps with model features and the ``delta_s`` target."""
    if laps.empty:
        return laps.assign(delta_s=pd.Series(dtype=float))
    laps = add_gaps(laps.dropna(subset=["lap_time_s", "driverId"]))

    sc = neutralised_laps(laps).assign(neutralised=1)
    laps = laps.merge(sc, on=["raceId", "lap"], how="left")
    laps["neutralised"] = laps["neutralised"].fillna(0).astype(int)

    clean = laps[(laps["is_accurate"] == 1) & (laps["neutralised"] == 0) & (laps["lap"] > 1)].copy()
    driver_median = clean.groupby(["raceId", "driverId"])["lap_time_s"].transform("median")
    clean = clean[clean["lap_time_s"] < driver_median * OUTLIER_FACTOR]

    clean["fuel_frac"] = 1.0 - clean["lap"] / clean["total_laps"]
    clean["corrected_s"] = clean["lap_time_s"] - FUEL_S_PER_LAP * (clean["total_laps"] - clean["lap"])
    clean = clean.sort_values(["raceId", "driverId", "stint", "tyre_life"])
    stint_key = [clean["raceId"], clean["driverId"], clean["stint"]]
    order = clean.groupby(stint_key).cumcount()
    base = clean["corrected_s"].where(order < STINT_BASE_LAPS)
    clean["delta_s"] = clean["corrected_s"] - base.groupby(stint_key).transform("mean")
    clean["in_traffic"] = (clean["gap_ahead_s"].fillna(99) < TRAFFIC_GAP_S).astype(int)
    clean["compound"] = clean["compound"].fillna("UNKNOWN").astype(str)
    clean["circuitId"] = clean["circuitId"].astype(int)
    clean["track_temp"] = clean["track_temp"].astype(float)
    counts = clean.groupby(["raceId", "driverId", "stint"])["lap"].transform("count")
    return clean[counts >= MIN_STINT_LAPS].reset_index(drop=True)


def model_matrix(df: pd.DataFrame) -> pd.DataFrame:
    """The feature columns, categoricals as strings (the model pipeline encodes them)."""
    X = df.reindex(columns=FEATURES).copy()
    for col in CATEGORICAL:
        X[col] = X[col].astype(str)
    for col in set(FEATURES) - set(CATEGORICAL):
        X[col] = pd.to_numeric(X[col], errors="coerce").astype(float)
    return X
