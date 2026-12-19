"""Preview storylines: pure builders, grounded narrative and the endpoint, all offline."""

import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import anthropic
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import app
from app.models.player import GameLogSplit
from app.models.preview_story import PreviewStory, StoryTeam
from app.services import preview_narrative, rate_limiter
from app.services.grounding import NUMERIC_LITERAL
from app.services.mlb_client import get_mlb_client
from app.services.preview_storylines import build_storylines, parse_games_back
from tests.test_copilot_service import provider_message

PHI, NYM, ATL = 143, 121, 144
AWAY = {"team_id": PHI, "team_name": "Philadelphia Phillies"}
HOME = {"team_id": NYM, "team_name": "New York Mets"}
GAME_PK, GAME_DATE = 999, "2026-09-20"


def _game(pk, date, away_id, away_score, home_id, home_score, *, game_type="R", number=1, state="Final"):
    def side(team_id, score, other):
        return {"team": {"id": team_id}, "score": score, "isWinner": state == "Final" and score > other}
    return {
        "gamePk": pk, "gameType": game_type, "officialDate": date, "gameNumber": number,
        "status": {"abstractGameState": state},
        "teams": {"away": side(away_id, away_score, home_score), "home": side(home_id, home_score, away_score)},
    }


def _schedule(*games):
    return {"dates": [{"games": list(games)}]}


def _streak_schedule(team_id, wins, losses, start_day=1):
    """`losses` games then `wins` games, so the club ends on a winning streak of `wins`."""
    games = []
    for i in range(losses + wins):
        won = i >= losses
        games.append(_game(i + 1, f"2026-09-{start_day + i:02d}", team_id, 5 if won else 1, ATL, 1 if won else 5))
    return _schedule(*games)


def _team_record(team_id, wins, losses, rank, games_back, *, division=204, wc_rank=None, wc_gb=None,
                 clinched=False, eliminated=False):
    return {
        "team": {"id": team_id, "division": {"id": division, "nameShort": "NL East"}},
        "wins": wins, "losses": losses, "gamesPlayed": wins + losses,
        "divisionRank": str(rank), "gamesBack": games_back,
        "wildCardRank": wc_rank, "wildCardGamesBack": wc_gb, "clinched": clinched,
        "eliminationNumber": "E" if eliminated else "5",
        "wildCardEliminationNumber": "E" if eliminated else "5",
    }


def _standings(*records):
    return {"records": [{"teamRecords": list(records)}]}


def _start(date, outs, earned, pk=1, *, strikeouts=5, walks=1):
    return {"date": date, "isGameOver": True, "game": {"gamePk": pk},
            "stat": {"gamesStarted": 1, "outs": outs, "earnedRuns": earned,
                     "strikeOuts": strikeouts, "baseOnBalls": walks}}


def _build(**payloads):
    return build_storylines(game_pk=GAME_PK, game_date=GAME_DATE, game_type="R",
                            away=AWAY, home=HOME, **payloads)


def _by_kind(storylines):
    return {s.kind: s for s in storylines}


# ---------------------------------------------------------------- builders

@pytest.mark.parametrize("raw, expected", [("-", 0.0), ("+3.0", -3.0), ("4.5", 4.5), (None, None), ("E", None)])
def test_games_back_parsing(raw, expected):
    assert parse_games_back(raw) == expected


def test_tight_late_season_division_race_is_high_stakes():
    standings = _standings(
        _team_record(PHI, 88, 70, 1, "-"),
        _team_record(NYM, 87, 71, 2, "1.0", wc_rank="1", wc_gb="+2.0"),
    )
    schedule = _schedule(_game(1, "2026-09-01", PHI, 3, NYM, 2))

    race = _by_kind(_build(standings=standings, away_schedule=schedule, home_schedule=schedule))["race"]

    assert race.stakes == "high"
    assert race.headline == "NL East rivals meet 1 game apart"
    assert "Philadelphia Phillies: 88-70, 1st in the NL East, 1 game ahead" in race.facts
    assert "2 games clear of the wild-card line" in race.facts[1]
    assert [p.value for p in race.series[0].points] == [1]  # games over .500 after each game


def test_early_season_and_settled_races_are_not_called_stakes():
    early = _standings(_team_record(PHI, 30, 28, 1, "-"), _team_record(NYM, 29, 29, 2, "1.0"))
    settled = _standings(
        _team_record(PHI, 95, 65, 1, "-", clinched=True),
        _team_record(NYM, 70, 90, 5, "25.0", wc_rank="9", wc_gb="18.0", eliminated=True),
    )
    schedule = _schedule()
    for standings in (early, settled):
        race = _by_kind(_build(standings=standings, away_schedule=schedule, home_schedule=schedule))["race"]
        assert race.stakes == "low"


def test_form_leads_with_the_longest_streak():
    away = _streak_schedule(PHI, wins=6, losses=4)
    home = _streak_schedule(NYM, wins=5, losses=5)

    form = _by_kind(_build(away_schedule=away, home_schedule=home))["form"]

    assert form.headline == "Philadelphia Phillies have won 6 straight"
    assert form.stakes == "high"
    assert "Philadelphia Phillies: 6-4 in the last 10 games, 34 runs scored and 26 allowed" in form.facts
    assert [p.value for p in form.series[0].points][-1] == 4  # run margin per game


def test_the_previewed_game_and_later_doubleheader_games_never_leak():
    earlier = _game(1, "2026-09-19", PHI, 2, ATL, 1)
    nightcap = _game(2, GAME_DATE, PHI, 9, ATL, 0, number=2)  # finished after game 1
    itself = _game(GAME_PK, GAME_DATE, PHI, 9, NYM, 0)
    schedule = _schedule(earlier, itself, nightcap)

    storylines = build_storylines(game_pk=GAME_PK, game_date=GAME_DATE, game_type="R", game_number=1,
                                  away=AWAY, home=HOME, away_schedule=schedule, home_schedule=_schedule())

    form = _by_kind(storylines)["form"]
    assert form.facts == ["Philadelphia Phillies: 1-0 in the last 1 games, 2 runs scored and 1 allowed"]


def test_season_series_counts_by_team_across_both_ballparks():
    meetings = _schedule(
        _game(1, "2026-05-01", PHI, 3, NYM, 2),
        _game(2, "2026-06-01", NYM, 4, PHI, 1),  # hosted by Philadelphia: slots flipped
        _game(3, "2026-07-01", NYM, 2, PHI, 5),
        _game(4, "2026-08-01", NYM, 9, PHI, 3, state="Live"),  # unfinished: ignored
    )

    series = _by_kind(_build(h2h_schedule=meetings))["season_series"]

    assert series.headline == "Philadelphia Phillies lead the season series 2-1"
    assert "2 of 3 meetings decided by one run" not in series.facts  # only game 1 was by one run
    assert "1 of 3 meetings decided by one run" in series.facts
    assert "Last meeting on 2026-07-01: Philadelphia Phillies won 5-2" in series.facts
    assert [p.value for p in series.series[0].points] == [1, 0, 1]  # away club's running lead


def test_first_meeting_is_reported_without_a_chart():
    series = _by_kind(_build(h2h_schedule=_schedule()))["season_series"]
    assert series.headline.startswith("First meeting of the season")
    assert series.series == []


def test_starter_form_uses_baseball_innings_and_excludes_the_previewed_game():
    logs = [
        _start("2026-08-30", 18, 0, pk=10),
        _start("2026-09-04", 17, 1, pk=11),
        _start("2026-09-10", 21, 1, pk=12),
        _start(GAME_DATE, 3, 8, pk=GAME_PK),  # the game being previewed
        {"date": "2026-09-12", "isGameOver": True, "game": {"gamePk": 13},
         "stat": {"gamesStarted": 0, "outs": 3, "earnedRuns": 4}},  # relief outing
    ]
    starters = [{"id": 7, "name": "Ace Starter", "logs": logs},
                {"id": 8, "name": "Thin Sample", "logs": logs[:2]}]

    starter = _by_kind(_build(starters=starters))["starter_form"]

    # 2 ER over 56 outs (18.2 IP) = 0.96 ERA
    assert starter.facts == ["Ace Starter: 0.96 ERA over his last 3 starts (18.2 IP, 15 K, 3 BB)"]
    assert starter.stakes == "high"
    assert [p.value for p in starter.series[0].points] == [0, 1, 1]


def test_storylines_rank_by_stakes_and_every_headline_number_is_a_fact():
    standings = _standings(_team_record(PHI, 88, 70, 1, "-"), _team_record(NYM, 87, 71, 2, "1.0"))
    away = _streak_schedule(PHI, wins=6, losses=4)
    home = _streak_schedule(NYM, wins=5, losses=5)
    meetings = _schedule(_game(1, "2026-05-01", PHI, 3, NYM, 2))
    starters = [{"id": 7, "name": "Ace", "logs": [_start(f"2026-09-0{i}", 18, 3, pk=i) for i in range(1, 6)]}]

    storylines = _build(standings=standings, away_schedule=away, home_schedule=home,
                        h2h_schedule=meetings, starters=starters)

    assert [s.kind for s in storylines] == ["race", "form", "season_series", "starter_form"]
    assert [s.stakes for s in storylines] == ["high", "high", "low", "low"]
    for storyline in storylines:
        evidence = set(NUMERIC_LITERAL.findall(" ".join(storyline.facts)))
        assert set(NUMERIC_LITERAL.findall(storyline.headline)) <= evidence, storyline.headline


def test_postseason_games_have_no_race_or_season_series():
    schedule = _streak_schedule(PHI, wins=3, losses=0)
    storylines = build_storylines(
        game_pk=GAME_PK, game_date=GAME_DATE, game_type="D", away=AWAY, home=HOME,
        standings=_standings(), away_schedule=schedule, home_schedule=schedule, h2h_schedule=_schedule(),
    )
    assert [s.kind for s in storylines] == ["form"]


# ---------------------------------------------------------------- narrative

def _story():
    away = _streak_schedule(PHI, wins=6, losses=4)
    return PreviewStory(
        game_id=GAME_PK, away=StoryTeam(**AWAY), home=StoryTeam(**HOME),
        storylines=_build(away_schedule=away, home_schedule=_schedule()),
    )


@pytest.fixture
def provider(monkeypatch):
    with patch.dict(os.environ, {}, clear=True):
        settings = Settings(_env_file=None, database_url="postgresql://test:test@localhost/test",
                            anthropic_api_key="test", copilot_model_retries=0)
    monkeypatch.setattr(preview_narrative, "get_settings", lambda: settings)
    monkeypatch.setattr(rate_limiter, "get_settings", lambda: settings)
    limiter = rate_limiter.RateLimiter()
    monkeypatch.setattr(preview_narrative, "get_rate_limiter", lambda: limiter)
    monkeypatch.setattr(preview_narrative, "_narratives", preview_narrative.TTLCache(maxsize=8, ttl=60))
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    client = SimpleNamespace(messages=SimpleNamespace(create=AsyncMock()), close=AsyncMock())
    monkeypatch.setattr(anthropic, "AsyncAnthropic", MagicMock(return_value=client))
    return SimpleNamespace(create=client.messages.create, limiter=limiter)


async def test_grounded_narrative_is_used_and_cached_per_evidence(provider):
    provider.create.return_value = provider_message(
        "The Philadelphia Phillies arrive having won 6 straight, 6-4 over their last 10 games.")
    story = _story()

    first = await preview_narrative.narrate(story, "1.2.3.4")
    second = await preview_narrative.narrate(story, "1.2.3.4")

    assert first == second == (
        "The Philadelphia Phillies arrive having won 6 straight, 6-4 over their last 10 games.", "model")
    provider.create.assert_awaited_once()
    assert "Copy every number exactly" in provider.create.await_args.kwargs["system"]


@pytest.mark.parametrize("reply", [
    provider_message("The Phillies have won 7 straight."),  # invented number
    provider_message("See https://example.com for more."),
    provider_message("The Phillies have won 6 straight and", stop_reason="max_tokens"),
])
async def test_ungrounded_or_truncated_narrative_falls_back_to_template(provider, reply):
    provider.create.return_value = reply
    story = _story()

    narrative, source = await preview_narrative.narrate(story, "1.2.3.4")

    assert source == "template"
    assert narrative == "Philadelphia Phillies have won 6 straight."


async def test_provider_failure_falls_back_without_leaking(provider, caplog):
    provider.create.side_effect = RuntimeError("secret-provider-body")
    narrative, source = await preview_narrative.narrate(_story(), "1.2.3.4")
    assert source == "template" and narrative
    assert "secret-provider-body" not in caplog.text


async def test_rate_limited_callers_get_the_template_without_a_provider_call(provider, monkeypatch):
    monkeypatch.setattr(provider.limiter, "is_allowed", lambda identity: (False, {}))
    _, source = await preview_narrative.narrate(_story(), "1.2.3.4")
    assert source == "template"
    provider.create.assert_not_awaited()


# ---------------------------------------------------------------- endpoint

def _log_split(date, pk, outs, earned):
    team = {"id": PHI, "name": "Philadelphia Phillies", "abbreviation": "PHI", "link": ""}
    return GameLogSplit(
        season="2026", team=team, opponent={**team, "id": ATL}, date=date, isHome=True, isWin=True,
        isGameOver=True, game={"gamePk": pk, "link": ""},
        stat={"gamesStarted": 1, "outs": outs, "earnedRuns": earned, "strikeOuts": 6, "baseOnBalls": 2},
    )


def _upstream(state="Preview", standings_error=False):
    game = {
        "gamePk": GAME_PK, "gameType": "R", "season": "2026", "officialDate": GAME_DATE,
        "gameDate": f"{GAME_DATE}T23:05:00Z", "status": {"abstractGameState": state, "detailedState": "Scheduled"},
        "teams": {
            "away": {"team": {"id": PHI, "name": AWAY["team_name"]},
                     "probablePitcher": {"id": 7, "fullName": "Ace Starter", "pitchHand": {"code": "L"}}},
            "home": {"team": {"id": NYM, "name": HOME["team_name"]}},
        },
    }
    standings = _standings(_team_record(PHI, 88, 70, 1, "-"), _team_record(NYM, 87, 71, 2, "1.0"))
    return SimpleNamespace(
        get_preview_game_schedule=AsyncMock(return_value=_schedule(game)),
        get_league_standings=AsyncMock(side_effect=RuntimeError("down") if standings_error else None,
                                       return_value=standings),
        get_team_season_schedule=AsyncMock(side_effect=lambda team_id, season: _streak_schedule(team_id, 6, 4)),
        get_head_to_head_schedule=AsyncMock(return_value=_schedule(_game(1, "2026-05-01", PHI, 3, NYM, 2))),
        get_player_gamelogs=AsyncMock(return_value={"pitchingSplits": [
            _log_split(f"2026-09-0{i}", i, 18, 2) for i in range(1, 4)]}),
    )


@pytest.fixture
def story_api():
    def use(upstream):
        app.dependency_overrides[get_mlb_client] = lambda: upstream
        return TestClient(app)
    yield use
    app.dependency_overrides.clear()


def test_story_endpoint_returns_ranked_storylines_with_template_narrative(story_api, monkeypatch):
    narrate = AsyncMock()
    monkeypatch.setattr("app.routers.preview.narrate", narrate)
    upstream = _upstream()

    response = story_api(upstream).get(f"/games/{GAME_PK}/preview/story")

    assert response.status_code == 200
    body = response.json()
    assert [s["kind"] for s in body["storylines"]] == ["race", "form", "starter_form", "season_series"]
    assert body["narrative_source"] == "template"
    assert body["narrative"].startswith("NL East rivals meet 1 game apart.")
    narrate.assert_not_awaited()  # No model call unless asked for.
    upstream.get_league_standings.assert_awaited_once_with(2026)


def test_story_endpoint_narrates_only_on_request(story_api, monkeypatch):
    narrate = AsyncMock(return_value=("Model text.", "model"))
    monkeypatch.setattr("app.routers.preview.narrate", narrate)

    body = story_api(_upstream()).get(f"/games/{GAME_PK}/preview/story?include_narrative=true").json()

    assert (body["narrative"], body["narrative_source"]) == ("Model text.", "model")
    assert narrate.await_args.args[1] == "testclient"  # Server-derived identity.


def test_one_failed_upstream_drops_only_its_storyline(story_api):
    body = story_api(_upstream(standings_error=True)).get(f"/games/{GAME_PK}/preview/story").json()
    assert [s["kind"] for s in body["storylines"]] == ["form", "starter_form", "season_series"]


def test_final_games_have_no_story(story_api):
    response = story_api(_upstream(state="Final")).get(f"/games/{GAME_PK}/preview/story")
    assert response.status_code == 409
    assert response.json()["detail"] == "story_unavailable_for_final_game"


def test_unknown_game_is_404(story_api):
    upstream = _upstream()
    upstream.get_preview_game_schedule.return_value = {"dates": []}
    assert story_api(upstream).get("/games/1/preview/story").status_code == 404
