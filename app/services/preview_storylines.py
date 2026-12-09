"""
Pre-game storylines: what is at stake when two clubs meet.

Pure shaping of upstream payloads the router already fetched, like
game_trivia. Every storyline carries:

- `facts`: short lines holding every number the headline (or a model-written
  narrative) is allowed to cite. They double as grounding evidence.
- `series`: chart-ready points in game order.
- `stakes`: a coarse ranking so the most consequential storyline leads.

Only games completed before the previewed one count, so a preview rebuilt
later (or for a doubleheader nightcap) never leaks its own result.
"""

from typing import Any, Optional

from app.models.preview_story import SeriesPoint, Stakes, Storyline, StorySeries
from app.services.game_trivia import (
    _as_int,
    _winning_team_id,
    find_team_record,
    summarize_season_series,
)

FORM_GAMES = 10
STARTER_STARTS = 5
MIN_STARTS = 3
# Standings before ~August mostly measure schedule luck; do not call them stakes.
RACE_MIN_GAMES_PLAYED = 100
# Within this many games of a division lead or the wild-card line, a game matters.
RACE_PRESSING_GAMES = 3.0
POSTSEASON_TYPES = {"F", "D", "L", "W"}

_STAKES_RANK = {"high": 0, "medium": 1, "low": 2}
_KIND_RANK = {"race": 0, "season_series": 1, "starter_form": 2, "form": 3}


# ---------------------------------------------------------------- formatting

def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _games(value: float) -> str:
    text = str(int(value)) if float(value).is_integer() else f"{value:.1f}"
    return f"{text} game" if value == 1 else f"{text} games"


def _innings(outs: int) -> str:
    """Baseball notation: 17 outs is 5.2 innings, not 5.67."""
    return f"{outs // 3}.{outs % 3}"


def parse_games_back(raw: Any) -> Optional[float]:
    """'-' is level, '+3.0' is three games clear (negative), '4.5' is behind."""
    if raw in (None, ""):
        return None
    if raw == "-":
        return 0.0
    try:
        # float("+3.0") is 3.0, so the sign has to be applied by hand.
        if isinstance(raw, str) and raw.startswith("+"):
            return -float(raw[1:])
        return float(raw)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- game rows

def _completed_before(
    schedule: dict[str, Any], game_pk: int, game_date: str, game_number: int, game_types: set[str]
) -> list[dict[str, Any]]:
    """Final games of the given types played before the previewed game (doubleheaders included)."""
    games = [
        game
        for day in schedule.get("dates", [])
        for game in day.get("games", [])
        if game.get("gameType") in game_types
        and (game.get("status") or {}).get("abstractGameState") == "Final"
        and game.get("gamePk") != game_pk
        and ((game.get("officialDate") or ""), game.get("gameNumber") or 1) < (game_date, game_number)
    ]
    games.sort(key=lambda g: (g.get("officialDate") or "", g.get("gameNumber") or 1))
    return games


def _team_results(games: list[dict[str, Any]], team_id: int) -> list[dict[str, Any]]:
    """One row per decided game from this club's side of the box."""
    rows = []
    for game in games:
        winner = _winning_team_id(game)
        if winner is None:
            continue
        scores: dict[int, int] = {}
        for side in ("away", "home"):
            entry = (game.get("teams") or {}).get(side) or {}
            tid, score = (entry.get("team") or {}).get("id"), entry.get("score")
            if isinstance(tid, int) and isinstance(score, int):
                scores[tid] = score
        if team_id not in scores or len(scores) != 2:
            continue
        against = next(score for tid, score in scores.items() if tid != team_id)
        rows.append({
            "date": game.get("officialDate") or "",
            "won": winner == team_id,
            "runs_for": scores[team_id],
            "runs_against": against,
        })
    return rows


def _streak(results: list[dict[str, Any]]) -> tuple[bool, int]:
    if not results:
        return False, 0
    won = results[-1]["won"]
    length = 0
    for row in reversed(results):
        if row["won"] != won:
            break
        length += 1
    return won, length


# ---------------------------------------------------------------- race

def _race_position(standings: dict[str, Any], team_id: int) -> Optional[dict[str, Any]]:
    record = find_team_record(standings, team_id)
    if record is None:
        return None

    division_group = next(
        (group for group in standings.get("records", [])
         if any((r.get("team") or {}).get("id") == team_id for r in group.get("teamRecords", []))),
        {},
    )
    rank = _as_int(record.get("divisionRank"))
    games_back = parse_games_back(record.get("gamesBack"))
    lead = None
    if rank == 1:
        others = [
            parse_games_back(r.get("gamesBack"))
            for r in division_group.get("teamRecords", [])
            if (r.get("team") or {}).get("id") != team_id
        ]
        others = [gb for gb in others if gb is not None]
        lead = min(others) if others else None

    # Division leaders also report '-' here; only a wild-card rank makes it meaningful.
    wild_card_gb = (
        parse_games_back(record.get("wildCardGamesBack"))
        if record.get("wildCardRank") is not None else None
    )
    eliminated = (
        record.get("eliminationNumber") == "E"
        and record.get("wildCardEliminationNumber") == "E"
    )
    clinched = bool(record.get("clinched"))
    margin = lead if rank == 1 else games_back
    pressing = not clinched and not eliminated and (
        (margin is not None and margin <= RACE_PRESSING_GAMES)
        or (wild_card_gb is not None and abs(wild_card_gb) <= RACE_PRESSING_GAMES)
    )
    division = (record.get("team") or {}).get("division") or {}
    return {
        "wins": record.get("wins"),
        "losses": record.get("losses"),
        "games_played": record.get("gamesPlayed") or 0,
        "division": division.get("nameShort") or division.get("name") or "division",
        "division_id": division.get("id"),
        "rank": rank,
        "games_back": games_back,
        "lead": lead,
        "wild_card_gb": wild_card_gb,
        "clinched": clinched,
        "eliminated": eliminated,
        "pressing": pressing,
    }


def _race_fact(name: str, pos: dict[str, Any]) -> str:
    parts = [f"{name}: {pos['wins']}-{pos['losses']}"]
    if pos["rank"] is not None:
        place = f"{_ordinal(pos['rank'])} in the {pos['division']}"
        if pos["rank"] == 1:
            if pos["lead"]:
                place += f", {_games(pos['lead'])} ahead"
            elif pos["lead"] == 0:
                place += ", tied for the lead"
        elif pos["games_back"] is not None:
            place += f", {_games(pos['games_back'])} back"
        parts.append(place)
    wc = pos["wild_card_gb"]
    if wc is not None and pos["rank"] != 1:
        if wc < 0:
            parts.append(f"{_games(-wc)} clear of the wild-card line")
        elif wc == 0:
            parts.append("holding the last wild-card spot")
        else:
            parts.append(f"{_games(wc)} out of a wild-card spot")
    if pos["clinched"]:
        parts.append("clinched a postseason berth")
    elif pos["eliminated"]:
        parts.append("eliminated from postseason contention")
    return ", ".join(parts)


def _over_500_series(name: str, team_id: int, results: list[dict[str, Any]]) -> StorySeries:
    points, net = [], 0
    for row in results:
        net += 1 if row["won"] else -1
        points.append(SeriesPoint(date=row["date"], value=net))
    return StorySeries(label=name, subject_id=team_id, unit="games_over_500", points=points)


def build_race_storyline(
    away: dict[str, Any],
    home: dict[str, Any],
    standings: dict[str, Any],
    away_games: list[dict[str, Any]],
    home_games: list[dict[str, Any]],
) -> Optional[Storyline]:
    away_pos = _race_position(standings, away["team_id"])
    home_pos = _race_position(standings, home["team_id"])
    if away_pos is None or home_pos is None:
        return None

    facts = [_race_fact(away["team_name"], away_pos), _race_fact(home["team_name"], home_pos)]
    rivals = away_pos["division_id"] is not None and away_pos["division_id"] == home_pos["division_id"]
    pressing = [pos for pos in (away_pos, home_pos) if pos["pressing"]]
    early = min(away_pos["games_played"], home_pos["games_played"]) < RACE_MIN_GAMES_PLAYED
    stakes: Stakes = "low" if early else ("high" if len(pressing) == 2 else "medium" if pressing else "low")

    if rivals:
        def axis(pos):
            return 0.0 if pos["rank"] == 1 else (pos["games_back"] or 0.0)
        gap = abs(axis(away_pos) - axis(home_pos))
        division = away_pos["division"]
        if gap == 0:
            headline = f"{division} rivals meet level in the standings"
            facts.append(f"Both clubs are level in the {division}")
        else:
            headline = f"{division} rivals meet {_games(gap)} apart"
            facts.append(f"The clubs are {_games(gap)} apart in the {division}")
    elif len(pressing) == 1 and not early:
        headline = facts[0] if away_pos["pressing"] else facts[1]
    else:
        headline = (
            f"{away['team_name']} ({away_pos['wins']}-{away_pos['losses']}) visit "
            f"{home['team_name']} ({home_pos['wins']}-{home_pos['losses']})"
        )

    return Storyline(
        kind="race",
        stakes=stakes,
        headline=headline,
        facts=facts,
        series=[
            _over_500_series(away["team_name"], away["team_id"], _team_results(away_games, away["team_id"])),
            _over_500_series(home["team_name"], home["team_id"], _team_results(home_games, home["team_id"])),
        ],
    )


# ---------------------------------------------------------------- form

def build_form_storyline(
    away: dict[str, Any],
    home: dict[str, Any],
    away_games: list[dict[str, Any]],
    home_games: list[dict[str, Any]],
) -> Optional[Storyline]:
    facts: list[str] = []
    series: list[StorySeries] = []
    candidates: list[tuple[int, str]] = []  # (how unusual, sentence)
    stakes: Stakes = "low"

    for team, games in ((away, away_games), (home, home_games)):
        recent = _team_results(games, team["team_id"])[-FORM_GAMES:]
        if not recent:
            continue
        name = team["team_name"]
        wins = sum(row["won"] for row in recent)
        losses = len(recent) - wins
        scored = sum(row["runs_for"] for row in recent)
        allowed = sum(row["runs_against"] for row in recent)
        record_fact = (
            f"{name}: {wins}-{losses} in the last {len(recent)} games, "
            f"{scored} runs scored and {allowed} allowed"
        )
        facts.append(record_fact)
        candidates.append((abs(wins - losses), record_fact))

        won, length = _streak(recent)
        if length >= 3:
            streak_fact = f"{name} have {'won' if won else 'lost'} {length} straight"
            facts.append(streak_fact)
            candidates.append((length * 2, streak_fact))

        if len(recent) == FORM_GAMES:
            if length >= 5 or wins >= 8 or wins <= 2:
                stakes = "high"
            elif stakes == "low" and (length >= 3 or wins >= 7 or wins <= 3):
                stakes = "medium"

        series.append(StorySeries(
            label=name, subject_id=team["team_id"], unit="run_margin",
            points=[SeriesPoint(date=r["date"], value=r["runs_for"] - r["runs_against"]) for r in recent],
        ))

    if not facts:
        return None
    headline = max(candidates, key=lambda c: c[0])[1]
    return Storyline(kind="form", stakes=stakes, headline=headline, facts=facts, series=series)


# ---------------------------------------------------------------- season series

def build_season_series_storyline(
    away: dict[str, Any],
    home: dict[str, Any],
    meetings: list[dict[str, Any]],
) -> Storyline:
    away_id, home_id = away["team_id"], home["team_id"]
    summary = summarize_season_series({"dates": [{"games": meetings}]}, away_id, home_id)
    if summary is None:
        return Storyline(
            kind="season_series", stakes="low",
            headline=f"First meeting of the season between the {away['team_name']} and {home['team_name']}",
            facts=[f"The {away['team_name']} and {home['team_name']} have not met this season"],
        )

    a, h = summary["away_wins"], summary["home_wins"]
    names = {away_id: away["team_name"], home_id: home["team_name"]}
    if a == h:
        headline = f"Season series tied {a}-{h}"
    else:
        leader = names[summary["leader_team_id"]]
        headline = f"{leader} lead the season series {max(a, h)}-{min(a, h)}"
    facts = [headline]
    if summary["one_run_games"]:
        facts.append(f"{summary['one_run_games']} of {summary['games_played']} meetings decided by one run")
    last = summary["last_meeting"]
    if last and last["winner_team_id"] in names and last["away_team_score"] is not None:
        winner = names[last["winner_team_id"]]
        high = max(last["away_team_score"], last["home_team_score"])
        low = min(last["away_team_score"], last["home_team_score"])
        facts.append(f"Last meeting on {last['date']}: {winner} won {high}-{low}")

    points, lead = [], 0
    for game in meetings:
        winner = _winning_team_id(game)
        if winner not in names:
            continue
        lead += 1 if winner == away_id else -1
        points.append(SeriesPoint(date=game.get("officialDate") or "", value=lead))

    stakes: Stakes = "medium" if summary["games_played"] >= 3 and abs(a - h) <= 1 else "low"
    return Storyline(
        kind="season_series", stakes=stakes, headline=headline, facts=facts,
        series=[StorySeries(label=f"{away['team_name']} series lead", subject_id=away_id,
                            unit="series_lead", points=points)],
    )


# ---------------------------------------------------------------- starters

def _recent_starts(logs: list[dict[str, Any]], game_pk: int, game_date: str) -> list[dict[str, Any]]:
    starts = [
        split for split in logs
        if (split.get("stat") or {}).get("gamesStarted") == 1
        and split.get("isGameOver", True)
        and (split.get("game") or {}).get("gamePk") != game_pk
        and (split.get("date") or "") < game_date
        and isinstance((split.get("stat") or {}).get("outs"), int)
    ]
    starts.sort(key=lambda s: s.get("date") or "")
    return starts[-STARTER_STARTS:]


def build_starter_storyline(
    starters: list[dict[str, Any]], game_pk: int, game_date: str
) -> Optional[Storyline]:
    """`starters` items: {"id", "name", "logs": raw pitching gameLog splits}."""
    facts: list[str] = []
    series: list[StorySeries] = []
    candidates: list[tuple[float, str]] = []
    stakes: Stakes = "low"

    for starter in starters:
        starts = _recent_starts(starter.get("logs") or [], game_pk, game_date)
        if len(starts) < MIN_STARTS or not starter.get("name"):
            continue
        outs = sum(s["stat"]["outs"] for s in starts)
        earned = sum(s["stat"].get("earnedRuns") or 0 for s in starts)
        strikeouts = sum(s["stat"].get("strikeOuts") or 0 for s in starts)
        walks = sum(s["stat"].get("baseOnBalls") or 0 for s in starts)
        if outs == 0:
            continue
        era = 27 * earned / outs
        fact = (
            f"{starter['name']}: {era:.2f} ERA over his last {len(starts)} starts "
            f"({_innings(outs)} IP, {strikeouts} K, {walks} BB)"
        )
        facts.append(fact)
        candidates.append((abs(era - 4.0), fact))
        if outs >= 45 and (era <= 2.0 or era >= 6.0):
            stakes = "high"
        elif stakes == "low" and (era <= 3.0 or era >= 5.0):
            stakes = "medium"
        series.append(StorySeries(
            label=starter["name"], subject_id=starter.get("id"), unit="earned_runs",
            points=[SeriesPoint(date=s.get("date") or "", value=s["stat"].get("earnedRuns") or 0) for s in starts],
        ))

    if not facts:
        return None
    headline = max(candidates, key=lambda c: c[0])[1]
    return Storyline(kind="starter_form", stakes=stakes, headline=headline, facts=facts, series=series)


# ---------------------------------------------------------------- assembly

def build_storylines(
    *,
    game_pk: int,
    game_date: str,
    game_type: str,
    away: dict[str, Any],
    home: dict[str, Any],
    game_number: int = 1,
    standings: Optional[dict[str, Any]] = None,
    away_schedule: Optional[dict[str, Any]] = None,
    home_schedule: Optional[dict[str, Any]] = None,
    h2h_schedule: Optional[dict[str, Any]] = None,
    starters: Optional[list[dict[str, Any]]] = None,
) -> list[Storyline]:
    """
    Every storyline the fetched data supports, highest stakes first.

    A missing payload (upstream failure) drops only the storylines it feeds.
    """
    storylines: list[Storyline] = []
    form_types = {"R"} | POSTSEASON_TYPES

    def before(schedule: dict[str, Any], types: set[str]) -> list[dict[str, Any]]:
        return _completed_before(schedule, game_pk, game_date, game_number, types)

    if away_schedule is not None and home_schedule is not None:
        if standings is not None and game_type == "R":
            race = build_race_storyline(
                away, home, standings,
                before(away_schedule, {"R"}),
                before(home_schedule, {"R"}),
            )
            if race:
                storylines.append(race)
        form = build_form_storyline(
            away, home,
            before(away_schedule, form_types),
            before(home_schedule, form_types),
        )
        if form:
            storylines.append(form)

    if h2h_schedule is not None and game_type == "R":
        meetings = before(h2h_schedule, {"R"})
        storylines.append(build_season_series_storyline(away, home, meetings))

    if starters:
        starter = build_starter_storyline(starters, game_pk, game_date)
        if starter:
            storylines.append(starter)

    storylines.sort(key=lambda s: (_STAKES_RANK[s.stakes], _KIND_RANK[s.kind]))
    return storylines


def template_narrative(storylines: list[Storyline]) -> Optional[str]:
    """Deterministic fallback: the two leading headlines as sentences."""
    if not storylines:
        return None
    return " ".join(f"{s.headline}." for s in storylines[:2])


def render_evidence(away_name: str, home_name: str, storylines: list[Storyline]) -> str:
    """The only text a model-written narrative may draw numbers from."""
    lines = [f"Matchup: {away_name} at {home_name}"]
    for storyline in storylines:
        lines.append(f"[{storyline.kind}, stakes {storyline.stakes}] {storyline.headline}")
        lines.extend(f"- {fact}" for fact in storyline.facts)
    return "\n".join(lines)
