"""Clean laps and model features from the tyre store.

A raw lap time mixes many effects: tyre wear, fuel burn, traffic, safety cars,
pit stops, the driver's own pace. The degradation model should only see
the first three, so this module:

* drops laps that are not representative: lap 1, in- and out-laps, safety
  car / VSC laps (laps where the whole field slowed), and outliers;
* removes the driver's own pace by expressing each lap as ``delta_s``, the
  gap to that driver's best clean laps of the race;
* adds the features the model uses: tyre age, fuel (race progress), stint,
  gap to the car ahead (traffic), circuit, compound.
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
# A driver's reference pace: this quantile of their clean laps (a near-best lap
# that is not a one-off).
REFERENCE_QUANTILE = 0.10

FEATURES = ["tyre_life", "fuel_frac", "stint", "in_traffic", "compound", "circuitId", "track_temp"]
CATEGORICAL = ["compound", "circuitId"]


def neutralised_laps(laps: pd.DataFrame) -> pd.DataFrame:
    """(raceId, lap) pairs run under safety car, VSC or red flag."""
    field = laps.groupby(["raceId", "lap"])["lap_time_s"].median().rename("field_median").reset_index()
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

    reference = clean.groupby(["raceId", "driverId"])["lap_time_s"].transform(
        lambda s: s.quantile(REFERENCE_QUANTILE)
    )
    clean["delta_s"] = clean["lap_time_s"] - reference
    clean["fuel_frac"] = 1.0 - clean["lap"] / clean["total_laps"]
    clean["in_traffic"] = (clean["gap_ahead_s"].fillna(99) < TRAFFIC_GAP_S).astype(int)
    clean["compound"] = clean["compound"].fillna("UNKNOWN").astype(str)
    clean["circuitId"] = clean["circuitId"].astype(int)
    clean["track_temp"] = clean["track_temp"].astype(float)
    # Drivers with only a handful of clean laps give a noisy reference pace.
    counts = clean.groupby(["raceId", "driverId"])["lap"].transform("count")
    return clean[counts >= 10].reset_index(drop=True)


def model_matrix(df: pd.DataFrame) -> pd.DataFrame:
    """The feature columns, categoricals as strings (the model pipeline encodes them)."""
    X = df.reindex(columns=FEATURES).copy()
    for col in CATEGORICAL:
        X[col] = X[col].astype(str)
    for col in set(FEATURES) - set(CATEGORICAL):
        X[col] = pd.to_numeric(X[col], errors="coerce").astype(float)
    return X
