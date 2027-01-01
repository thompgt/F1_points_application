"""driver_stats: season rows, teammate battles, records and fingerprints."""

import pandas as pd
import pytest

from config import data_path

import driver_stats as ds

# Every test here reads the local datasets in data/ (not in git).
pytestmark = pytest.mark.needs_data

NA = ["\\N"]


@pytest.fixture(scope="module")
def data():
    load = lambda name: pd.read_csv(data_path(f"{name}.csv"), na_values=NA)  # noqa: E731
    return {
        "results": load("results"),
        "races": load("races"),
        "drivers": load("drivers"),
        "constructors": load("constructors"),
        "standings": load("driver_standings"),
    }


def _seasons(data, system, years):
    return ds.driver_seasons(
        system, years, data["results"], data["races"], data["constructors"], data["standings"]
    )


def _driver_id(data, ref):
    return int(data["drivers"].loc[data["drivers"]["driverRef"] == ref, "driverId"].iloc[0])


def _row(frame, data, ref, year):
    row = frame[(frame["driverId"] == _driver_id(data, ref)) & (frame["year"] == year)]
    assert len(row) == 1
    return row.iloc[0]


# ---------------------------------------------------------------------------
# Official season rows match the FIA's final standings
# ---------------------------------------------------------------------------


def test_hamilton_2020_official(data):
    row = _row(_seasons(data, "official", 2020), data, "hamilton", 2020)
    assert row["points"] == 347
    assert row["position"] == 1 and row["champion"] == 1
    assert row["wins"] == 11
    assert row["starts"] == 16  # missed Sakhir with COVID
    assert row["teams"] == "Mercedes"


def test_official_1988_uses_counted_points_not_raw(data):
    """Senna won 1988 on his best eleven results; the raw total had Prost ahead."""
    rows = _seasons(data, "official", 1988)
    senna, prost = _row(rows, data, "senna", 1988), _row(rows, data, "prost", 1988)
    assert (senna["points"], senna["position"]) == (90, 1)
    assert (prost["points"], prost["position"]) == (87, 2)


def test_rescoring_1988_raw_totals_flip_the_title(data):
    """Every round counted under a rescoring, so Prost's 105 beats Senna's 94."""
    rows = _seasons(data, "pre_1991", 1988)
    assert _row(rows, data, "prost", 1988)["champion"] == 1
    assert _row(rows, data, "prost", 1988)["points"] == 105


def test_named_system_positions_break_ties_on_countback(data):
    rows = _seasons(data, "modern", 2021)
    top = rows[rows["year"] == 2021].sort_values("position").head(2)
    assert list(top["driverId"]) == [_driver_id(data, "max_verstappen"), _driver_id(data, "hamilton")]
    assert list(top["position"]) == [1, 2]


def test_every_season_has_exactly_one_official_champion(data):
    finished = ds.complete_seasons(data["races"], data["results"])
    rows = _seasons(data, "official", sorted(finished))
    champions = rows.groupby("year")["champion"].sum()
    assert (champions == 1).all(), champions[champions != 1]


def test_batch_matches_one_season_at_a_time(data):
    batch = _seasons(data, "modern_no_fl", [1976, 2008, 2025])
    single = pd.concat([_seasons(data, "modern_no_fl", y) for y in (1976, 2008, 2025)])
    pd.testing.assert_frame_equal(batch.reset_index(drop=True), single.reset_index(drop=True), check_dtype=False)


# ---------------------------------------------------------------------------
# Starts and retirements
# ---------------------------------------------------------------------------


def test_non_qualifiers_and_withdrawals_are_not_starts():
    frame = pd.DataFrame({
        "positionText": ["1", "R", "F", "W", "R", "N"],
        "grid": [1, 5, 0, 0, 0, 0],
        "laps": [50, 10, 0, 0, 0, 12],
    })
    # The grid-0, zero-lap retirement is a did-not-start; the pit-lane starter
    # (grid 0, laps 12) did start.
    assert ds.started(frame).tolist() == [True, True, False, False, False, True]


def test_dnfs_count_only_starters(data):
    rows = _seasons(data, "official", 2020)
    assert (rows["dnfs"] <= rows["starts"]).all()
    assert (rows["starts"] <= rows["entries"]).all()


# ---------------------------------------------------------------------------
# Teammates
# ---------------------------------------------------------------------------


def test_teammate_battle_is_symmetric(data):
    battles = ds.teammate_battles(2016, data["results"], data["races"])
    ham, ros = _driver_id(data, "hamilton"), _driver_id(data, "rosberg")
    one = battles[(battles["driverId"] == ham) & (battles["teammateId"] == ros)].iloc[0]
    other = battles[(battles["driverId"] == ros) & (battles["teammateId"] == ham)].iloc[0]
    assert one["races"] == other["races"] == 21
    assert one["ahead"] + other["ahead"] == one["races"]
    assert one["grid_ahead"] + other["grid_ahead"] == one["grid_races"]


def test_indy_500_fleets_are_not_teammates(data):
    """Indy entrants raced only that round, so any battle for them must come from it."""
    races, results = data["races"], data["results"]
    indy_1955 = races.loc[(races["year"] == 1955) & (races["name"] == "Indianapolis 500"), "raceId"]
    assert len(indy_1955) == 1
    other_1955 = races.loc[(races["year"] == 1955) & (races["raceId"] != indy_1955.iloc[0]), "raceId"]
    indy_only = set(results.loc[results["raceId"] == indy_1955.iloc[0], "driverId"]) - set(
        results.loc[results["raceId"].isin(other_1955), "driverId"]
    )
    assert indy_only, "expected Indy-only entrants in 1955"
    battles = ds.teammate_battles(1955, results, races)
    assert not set(battles["driverId"]) & indy_only


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def official_records(data):
    years = sorted(data["races"]["year"].unique())
    rows = _seasons(data, "official", years)
    battles = ds.teammate_battles(years, data["results"], data["races"])
    boards = ds.records(rows, battles, ds.streaks(data["results"], data["races"]))
    return {b["key"]: b for b in boards}


def test_title_record_is_a_tie_at_seven(data, official_records):
    rows = official_records["titles"]["rows"]
    leaders = {r["driverId"] for r in rows if r["rank"] == 1}
    assert leaders == {_driver_id(data, "hamilton"), _driver_id(data, "michael_schumacher")}
    assert all(r["value"] == 7 for r in rows if r["rank"] == 1)


def test_longest_win_streak_is_verstappen_2023(data, official_records):
    top = official_records["win_streak"]["rows"][0]
    assert top["driverId"] == _driver_id(data, "max_verstappen")
    assert (top["value"], top["extra"]) == (10, 2023)


def test_rate_boards_respect_the_minimum(official_records):
    for row in official_records["win_rate"]["rows"]:
        assert row["extra"] >= ds.MIN_STARTS_FOR_RATES


# ---------------------------------------------------------------------------
# Fingerprints
# ---------------------------------------------------------------------------


def test_editing_one_season_changes_only_its_digest(data):
    before = ds.season_digests(data["results"], data["races"], data["standings"])
    edited = data["results"].copy()
    race_1988 = data["races"].loc[data["races"]["year"] == 1988, "raceId"].iloc[0]
    edited.loc[edited["raceId"] == race_1988, "points"] += 1
    after = ds.season_digests(edited, data["races"], data["standings"])
    assert [y for y in before if before[y] != after[y]] == [1988]


def test_digest_ignores_row_order(data):
    shuffled = data["results"].sample(frac=1, random_state=7)
    assert ds.season_digests(shuffled, data["races"], data["standings"]) == ds.season_digests(
        data["results"], data["races"], data["standings"]
    )


def test_fingerprint_depends_on_system_and_version(monkeypatch):
    a = ds.season_fingerprint("official", 2000, "abc")
    assert a != ds.season_fingerprint("modern", 2000, "abc")
    assert a != ds.season_fingerprint("official", 2000, "abd")
    monkeypatch.setattr(ds, "STATS_VERSION", ds.STATS_VERSION + 1)
    assert a != ds.season_fingerprint("official", 2000, "abc")
