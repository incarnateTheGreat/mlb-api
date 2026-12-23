"""
Win probability through a game, one point per completed plate appearance.

MLB publishes the home side's chance of winning after every play. This
trims that feed to what a line chart needs: where the game stood, by how
much the play moved it, and what happened.
"""

from typing import Any, Optional


def _rounded(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None

    return round(float(value), 1)


def summarize_win_probability(plays: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Shape the upstream play list into chart points, in game order.

    A play still in progress is dropped: its probability is provisional and
    would make the line twitch as a live at-bat unfolds.
    """
    points = []

    for play in plays:
        about = play.get("about") or {}
        result = play.get("result") or {}
        home = _rounded(play.get("homeTeamWinProbability"))

        if home is None or about.get("isComplete") is False:
            continue

        points.append({
            "at_bat_index": about.get("atBatIndex"),
            "inning": about.get("inning"),
            "half": about.get("halfInning"),
            "home_win_probability": home,
            "home_win_probability_added": _rounded(
                play.get("homeTeamWinProbabilityAdded")
            ) or 0.0,
            "event": result.get("event"),
            "description": result.get("description"),
            "away_score": result.get("awayScore"),
            "home_score": result.get("homeScore"),
            "is_scoring_play": about.get("isScoringPlay") is True,
        })

    points.sort(key=lambda point: point["at_bat_index"] if isinstance(point["at_bat_index"], int) else 0)

    return points
