"""Display colours for constructors.

One place for the colour a team is drawn in, so the standings table, the race
strip and the Plotly charts agree. These are approximations picked to read well
on the app's dark background, not official brand values.

Teams are matched by exact name first, then by the first known name the
constructor's name starts with ("Lotus-Climax" -> "Lotus"). Anything unknown
gets a stable colour from a fallback palette, keyed on the name so a team keeps
its colour from one request to the next.
"""

from __future__ import annotations

import zlib

TEAM_COLORS: dict[str, str] = {
    "Ferrari": "#DC0000",
    "McLaren": "#FF8000",
    "Mercedes": "#00D2BE",
    "Red Bull": "#3671C6",
    "Williams": "#1E6BFF",
    "Renault": "#FFD800",
    "Alpine F1 Team": "#FF87BC",
    "Aston Martin": "#229971",
    "Racing Point": "#F596C8",
    "Force India": "#F596C8",
    "Haas F1 Team": "#B6BABD",
    "Toro Rosso": "#6692FF",
    "AlphaTauri": "#6692FF",
    "RB F1 Team": "#6692FF",
    "Sauber": "#52E252",
    "BMW Sauber": "#7FA7D9",
    "Alfa Romeo": "#B12039",
    "Benetton": "#2BB673",
    "Team Lotus": "#F2C200",
    "Lotus F1": "#C9A227",
    "Lotus": "#F2C200",
    "Brawn": "#C8F000",
    "Tyrrell": "#4F7DD8",
    "Ligier": "#2F80ED",
    "Brabham": "#2E9E5B",
    "March": "#60A5FA",
    "Arrows": "#F97316",
    "Footwork": "#F97316",
    "Jordan": "#F5C400",
    "BAR": "#E5E7EB",
    "Honda": "#F5F5F5",
    "Toyota": "#E5352B",
    "Jaguar": "#0E8A5F",
    "Minardi": "#A3A3A3",
    "Prost": "#3B5BDB",
    "Stewart": "#F5F5F5",
    "BRM": "#9C6B30",
    "Cooper": "#2E7D32",
    "Maserati": "#B91C1C",
    "Vanwall": "#15803D",
    "Matra": "#2B59C3",
    "Surtees": "#EF4444",
    "Shadow": "#9CA3AF",
    "Larrousse": "#0EA5E9",
    "Lola": "#F59E0B",
}

# Distinct hues of similar lightness, all readable on #0B0C0E.
FALLBACK_PALETTE = (
    "#F472B6", "#A78BFA", "#34D399", "#FBBF24", "#38BDF8",
    "#FB7185", "#4ADE80", "#C084FC", "#FACC15", "#2DD4BF",
)

# Longest prefix first, so "Lotus F1" wins over "Lotus".
_PREFIXES = sorted(TEAM_COLORS, key=len, reverse=True)


def team_color(constructor_name: str | None) -> str:
    """The display colour for a constructor, never None."""
    if not constructor_name:
        return FALLBACK_PALETTE[0]
    name = str(constructor_name)
    if name in TEAM_COLORS:
        return TEAM_COLORS[name]
    for prefix in _PREFIXES:
        if name.startswith(prefix):
            return TEAM_COLORS[prefix]
    index = zlib.crc32(name.encode("utf-8")) % len(FALLBACK_PALETTE)
    return FALLBACK_PALETTE[index]
