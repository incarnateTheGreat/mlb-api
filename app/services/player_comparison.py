"""Deterministic two-season statistics, with no model-generated numbers or causes."""

import re
from datetime import datetime
from decimal import Decimal
from typing import Any

from app.models.player_comparison import HittingSeason, PlayerComparison

RATE_FIELDS = {"avg": "avg", "obp": "obp", "slg": "slg", "ops": "ops"}
RATE_MAXIMUMS = {"avg": 1, "obp": 1, "slg": 4, "ops": 5}
COUNT_FIELDS = {
    "plate_appearances": "plateAppearances", "at_bats": "atBats",
    "hits": "hits", "home_runs": "homeRuns", "walks": "baseOnBalls",
}
OPS_SECTION = "OPS: on-base plus slugging"
OPS_QUERY = "OPS on-base percentage slugging OBP SLG"


def _select_total(payload: Any, player_id: int, season: int) -> tuple[str, dict]:
    if not isinstance(payload, dict) or not isinstance(payload.get("stats"), list):
        return "invalid", {}
    rows = _season_rows(payload["stats"])
    if rows is None:
        return "invalid", {}
    if not rows:
        return "missing", {}
    if not all(_valid_row(row, player_id, season) for row in rows):
        return "invalid", {}
    # A no-team aggregate is preferred over individual team stints. Never add rates
    # or silently use the first team. Ambiguous multi-team responses are unsupported.
    totals = [row for row in rows if not row.get("team")]
    selected = totals if len(rows) > 1 else rows
    if len(selected) != 1:
        return "ambiguous", {}
    stats = selected[0].get("stat")
    return ("available", stats) if isinstance(stats, dict) else ("invalid", {})


def _season_rows(blocks: list) -> list | None:
    if len(blocks) > 4:
        return None
    rows = []
    for block in blocks:
        if not isinstance(block, dict):
            return None
        group, kind, splits = block.get("group"), block.get("type"), block.get("splits")
        if group != {"displayName": "hitting"} or kind != {"displayName": "season"}:
            return None
        if not isinstance(splits, list) or len(splits) > 50:
            return None
        rows.extend(splits)
    return rows


def _valid_row(row: Any, player_id: int, season: int) -> bool:
    if not isinstance(row, dict):
        return False
    player = row.get("player")
    if not isinstance(player, dict) or type(player.get("id")) is not int or player["id"] != player_id:
        return False
    if type(row.get("season")) not in {int, str} or str(row["season"]) != str(season):
        return False
    if row.get("gameType", "R") != "R" or row.get("split"):
        return False
    sport = row.get("sport", {"id": 1})
    return isinstance(sport, dict) and type(sport.get("id")) is int and sport["id"] == 1


def _rate(value: Any, maximum: int) -> str | None:
    # Do not round arbitrary upstream values into plausible published rates.
    if not isinstance(value, str) or not re.fullmatch(r"(?:[0-5])?\.\d{3}", value):
        return None
    number = Decimal(value)
    return f"{number:.3f}" if number <= maximum else None


def normalize_hitting_season(payload: Any, player_id: int, season: int, fetched_at: datetime) -> HittingSeason:
    status, raw = _select_total(payload, player_id, season)
    values = _normalize_values(raw)
    if _inconsistent_counts(values):
        return HittingSeason(player_id=player_id, season=season, fetched_at=fetched_at, status="invalid")
    return HittingSeason(player_id=player_id, season=season, fetched_at=fetched_at, status=status, **values)


def _normalize_values(raw: dict) -> dict:
    values: dict[str, Any] = {}
    for name, upstream in RATE_FIELDS.items():
        values[name] = _rate(raw.get(upstream), RATE_MAXIMUMS[name])
    for name, upstream in COUNT_FIELDS.items():
        value = raw.get(upstream)
        values[name] = value if type(value) is int and 0 <= value <= 10000 else None
    if values["plate_appearances"] == 0:
        for name in RATE_FIELDS:
            values[name] = None  # An absent denominator is not a measured zero rate.
    if values["at_bats"] == 0:
        values["avg"] = values["slg"] = values["ops"] = None
    if all(values[name] is not None for name in ("obp", "slg", "ops")):
        residual = Decimal(values["ops"]) - Decimal(values["obp"]) - Decimal(values["slg"])
        if abs(residual) > Decimal("0.002"):
            values["ops"] = None  # Preserve valid components, do not invent a replacement OPS.
    return values


def _inconsistent_counts(values: dict) -> bool:
    # Relationships that hold for a season line; do not infer missing denominators.
    pairs = [("hits", "at_bats"), ("home_runs", "hits"), ("at_bats", "plate_appearances"),
             ("walks", "plate_appearances")]
    return any(values[left] is not None and values[right] is not None
               and values[left] > values[right] for left, right in pairs)


def compare_seasons(baseline: HittingSeason, comparison: HittingSeason) -> PlayerComparison:
    if baseline.player_id != comparison.player_id or baseline.season >= comparison.season:
        raise ValueError("Comparison identity or season mismatch")
    rates, counts = {}, {}
    for name in RATE_FIELDS:
        left, right = getattr(baseline, name), getattr(comparison, name)
        if left is not None and right is not None:
            rates[name] = f"{Decimal(right) - Decimal(left):+.3f}"
    for name in COUNT_FIELDS:
        left, right = getattr(baseline, name), getattr(comparison, name)
        if left is not None and right is not None:
            counts[name] = right - left
    complete = len(rates) == len(RATE_FIELDS) and len(counts) == len(COUNT_FIELDS)
    return PlayerComparison(player_id=baseline.player_id, baseline=baseline, comparison=comparison,
                            rate_deltas=rates, count_deltas=counts, complete=complete)


def render_comparison(evidence: PlayerComparison) -> str:
    lines = [f"Player {evidence.player_id}: MLB regular-season hitting, "
             f"{evidence.baseline.season} → {evidence.comparison.season}."]
    for season in (evidence.baseline, evidence.comparison):
        values = ", ".join(f"{name.upper()}: {getattr(season, name) or 'unavailable'}" for name in RATE_FIELDS)
        counts = ", ".join(f"{name.replace('_', ' ')}: {getattr(season, name) if getattr(season, name) is not None else 'unavailable'}"
                           for name in COUNT_FIELDS)
        lines.append(f"{season.season}: {values}; {counts}. Retrieved {season.fetched_at.isoformat()}.")
    for name, delta in evidence.rate_deltas.items():
        lines.append(f"{name.upper()} change (later minus earlier, published rounded rate): {delta}.")
    for name, delta in evidence.count_deltas.items():
        lines.append(f"{name.replace('_', ' ')} change (later minus earlier): {delta:+d}.")
    lines.append("Counting totals depend on playing time. These are retrieved season snapshots, not projections or proof of equal opportunities. "
                 "No ranking, qualification, injury, mechanical cause, or prediction is established.")
    return "\n".join(lines)


def render_ops_changes(evidence: PlayerComparison) -> str | None:
    rates = evidence.rate_deltas
    if not all(name in rates for name in RATE_FIELDS):
        return None
    obp, slg, ops = (Decimal(rates[name]) for name in ("obp", "slg", "ops"))
    text = (f"OBP changed by {obp:+.3f} and SLG by {slg:+.3f}; the sum of those component "
            f"changes is {obp + slg:+.3f}. Published OPS changed by {ops:+.3f}. "
            "Independently rounded published rates can differ slightly from their sum.")
    if Decimal(rates["avg"]) < 0 < ops:
        text += " The selected values show a lower AVG alongside a higher OPS."
    else:
        text += " The selected values do not show AVG decreasing while OPS increases."
    text += " This describes numerical changes, not why the player's approach or performance changed."
    return text