"""Historical playoff formats, ported from the frontend format catalog."""

from app.models.postseason import PostseasonFormat, PostseasonRound, PostseasonRoundFormat

FIRST_POSTSEASON_YEAR = 1903


def _description(year: int) -> str:
    if year < 1969:
        return "League champions meet in the World Series"
    if year == 1981:
        return "Split-season playoffs · 8 teams"
    if year == 2020:
        return "Expanded postseason · 16 teams"
    if year >= 2022:
        return "12 teams · Top two seeds in each league receive a first-round bye"
    if year >= 2012:
        return "10 teams · Single-game Wild Cards"
    if year >= 1995:
        return "8 teams · Division Series opening round"
    return "4 teams · League Championship Series opening round"


def get_postseason_format(year: int) -> PostseasonFormat:
    if type(year) is not int or year < FIRST_POSTSEASON_YEAR:
        raise ValueError("Postseason coverage begins in 1903")
    if year in (1904, 1994):
        reason = "No World Series was played in 1904. The National League champion New York Giants declined to participate."
        if year == 1994:
            reason = "The 1994 postseason was canceled because of the players’ strike. No World Series champion was crowned."
        return PostseasonFormat(description="No postseason played", rounds=[], no_postseason=reason)
    rounds: list[PostseasonRoundFormat] = []

    def add(round: PostseasonRound, title: str, count: int, best_of: int) -> None:
        rounds.append(PostseasonRoundFormat(round=round, title=title, per_league=count, best_of=best_of))

    if year >= 2012:
        if year == 2020:
            add("F", "Wild Card Series", 4, 3)
        elif year >= 2022:
            add("F", "Wild Card Series", 2, 3)
        else:
            add("F", "Wild Card Game", 1, 1)
    if year == 1981 or year >= 1995:
        add("D", "Division Series", 2, 5)
    if year >= 1969:
        add("L", "Championship Series", 1, 5 if year < 1985 else 7)
    add("W", "World Series", 0, 9 if year == 1903 or 1919 <= year <= 1921 else 7)
    return PostseasonFormat(description=_description(year), rounds=rounds)
