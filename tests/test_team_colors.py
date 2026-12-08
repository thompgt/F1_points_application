from team_colors import FALLBACK_PALETTE, TEAM_COLORS, team_color


def test_known_team_uses_its_own_colour():
    assert team_color("Ferrari") == TEAM_COLORS["Ferrari"]


def test_engine_suffixed_names_match_the_chassis_maker():
    # The dataset names 1950s/60s entries "Lotus-Climax", "Cooper-Climax" etc.
    assert team_color("Lotus-Climax") == TEAM_COLORS["Lotus"]
    assert team_color("Cooper-Climax") == TEAM_COLORS["Cooper"]


def test_longest_prefix_wins():
    assert team_color("Lotus F1") == TEAM_COLORS["Lotus F1"]


def test_unknown_team_gets_a_stable_fallback():
    first = team_color("Some Privateer")
    assert first in FALLBACK_PALETTE
    assert team_color("Some Privateer") == first


def test_missing_name_still_returns_a_colour():
    assert team_color(None) in FALLBACK_PALETTE
    assert team_color("") in FALLBACK_PALETTE
