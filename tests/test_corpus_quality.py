"""Offline corpus/retrieval regressions; not a model semantic-accuracy evaluation."""

import pytest

from app.services.corpus_ingestion import APPROVED_SOURCES, RULEBOOK_2026_URL, CorpusValidator
from app.services.rag_service import RAGService
from tests.test_copilot_service import offline_service


@pytest.fixture
def rag(monkeypatch):
    service = offline_service(monkeypatch)
    monkeypatch.setattr("app.services.rag_service.get_settings", lambda: service.settings)
    return RAGService()


@pytest.mark.parametrize("query,source,phrase", [
    ("Explain the infield fly rule.", "rules_infield_fly", "fewer than two outs"),
    ("Does an infield fly apply with a runner on first alone?", "rules_infield_fly", "first alone is not enough"),
    ("Must runners tag up on an infield fly that is not caught?", "rules_infield_fly", "if it is not caught"),
    ("What happens on an uncaught third strike?", "rules_strikes_balls", "first base is unoccupied or when there are two outs"),
    ("Can a caught foul tip be strike three?", "rules_strikes_balls", "even with two strikes"),
    ("Does retiring a trailing runner remove the force play?", "rules_double_play", "force on a runner ahead can disappear"),
    ("Does FIP use strikes or strikeouts?", "stats_sabermetrics", "strikeouts, walks, hit-by-pitches, and home runs"),
    ("How do I calculate OPS from OBP and SLG?", "stats_sabermetrics", ".350 and SLG of .450"),
    ("How does pitching WAR differ by provider?", "stats_sabermetrics", "Baseball-Reference uses runs allowed"),
    ("Was the 1903 World Series best of seven?", "history_world_series", "1903 as a best-of-nine"),
    ("Why was no World Series played in 1994?", "history_world_series", "1994 World Series was not played"),
    ("How many Wild Card teams qualify since 2022?", "structure_league_teams", "three Wild Card teams"),
    ("Are teams reseeded after the Wild Card Series?", "structure_league_teams", "not reseeded"),
    ("What scope and qualifications are needed for batting average records?", "history_records_achievements", "minimum playing-time qualifications"),
])
def test_questions_retrieve_supporting_passage(rag, query, source, phrase):
    results = rag.retrieve(query)
    assert any(hit.source_id == source and phrase in hit.text for hit in results), [
        (hit.source_id, hit.section, round(hit.score, 3)) for hit in results
    ]


def test_paragraphs_and_section_labels_survive_small_chunk_target(rag):
    rag.chunk_size = 60
    paragraph = "A condition must remain with its exception. " * 5
    chunks = rag._section_chunks("# Rule\n\n## Conditions\n\n" + paragraph + "\n\n## Example\n\nExample text.")
    assert len(chunks) == 2
    assert chunks[0][0] == "Rule > Conditions"
    assert paragraph.strip() in chunks[0][1]
    assert len(chunks[0][1]) > rag.chunk_size  # A soft target, never a sentence cut.
    assert chunks[1][0] == "Rule > Example"


def test_chunk_ids_stable_when_unrelated_section_added(rag, tmp_path):
    rag.corpus_dir = tmp_path
    path = tmp_path / "rules_infield_fly.md"
    path.write_text("# Rule\n\n## Conditions\n\nOriginal paragraph.", encoding="utf-8")
    rag.ensure_ingested()
    original = rag._chunks[0].chunk_id
    path.write_text(path.read_text() + "\n\n## Example\n\nNew paragraph.", encoding="utf-8")
    rag._ingested = False
    rag.ensure_ingested()
    assert rag._chunks[0].chunk_id == original
    assert len({chunk.chunk_id for chunk in rag._chunks}) == 2


def test_metadata_does_not_invent_public_domain_or_rulebook_year(rag):
    validator = CorpusValidator()
    for source in APPROVED_SOURCES:
        metadata = validator.build_metadata(source)
        assert metadata.license_type == "reference_only"
        assert metadata.version == ("2026" if source == "rules_designated_hitter" else None)
        assert validator.validate_source(source, vars(metadata)) == (True, [])
    rag.ensure_ingested()
    assert {chunk.source_id for chunk in rag._chunks} == set(APPROVED_SOURCES)
    assert all(chunk.section for chunk in rag._chunks)


def test_section_citation_uses_relevant_reference(rag):
    hits = rag.retrieve("OPS OBP SLG slugging")
    ops = next(hit for hit in hits if "OPS:" in hit.section)
    assert ops.url.endswith("on-base-plus-slugging")


@pytest.mark.parametrize("query,phrase,url_suffix", [
    ("What does OBP on-base percentage measure?", "hits, walks, or hit-by-pitches", "on-base-percentage"),
    ("Do walks and hit-by-pitches count for OBP?", "OBP includes walks and hit-by-pitches", "on-base-percentage"),
    ("Does reaching on an error improve on-base percentage?", "does not count as a successful time on base", "on-base-percentage"),
    ("Does a fielder's choice count as reaching base for OBP?", "fielder's choice", "on-base-percentage"),
    ("Are sacrifice bunts included in OBP?", "Sacrifice bunts are excluded", "on-base-percentage"),
    ("How is slugging percentage SLG calculated?", "total bases from hits divided by at-bats", "slugging-percentage"),
    ("Do walks and hit-by-pitches count in slugging?", "Walks and hit-by-pitches do not count", "slugging-percentage"),
    ("How much do doubles and triples count for SLG?", "a double as two, a triple as three", "slugging-percentage"),
    ("Is slugging percentage the same as batting average?", "not the percentage of at-bats that produce a hit", "slugging-percentage"),
    ("Show a worked example of SLG with singles doubles and a home run.", "SLG is 8 / 10 = .800", "slugging-percentage"),
    ("Does a double's SLG weight mean twice the run value of a single?", "not run value", "slugging-percentage"),
])
def test_on_base_and_slugging_definitions_retrieve_with_sources(rag, query, phrase, url_suffix):
    hits = rag.retrieve(query)
    assert any(hit.source_id == "stats_sabermetrics" and phrase in hit.text
               and hit.url.endswith(url_suffix) for hit in hits), [
        (hit.source_id, hit.section, round(hit.score, 3)) for hit in hits
    ]


def test_slg_example_keeps_arithmetic_and_illustrative_label_together(rag):
    rag.ensure_ingested()
    chunks = [chunk for chunk in rag._chunks if "SLG worked example:" in chunk.section]
    assert len(chunks) == 1
    assert "Illustrative example, not a real player's statistics" in chunks[0].text
    assert "8 / 10 = .800" in chunks[0].text
    assert "4 / 10 = .400" in chunks[0].text
    assert chunks[0].url.endswith("slugging-percentage")


def test_fip_citation_remains_specific_after_statistics_expansion(rag):
    hits = rag.retrieve("Does FIP use strikes or strikeouts?")
    assert any("FIP:" in hit.section and hit.url.endswith("fielding-independent-pitching") for hit in hits)


@pytest.mark.parametrize("query,section,phrase,url_suffix", [
    ("What is weighted on-base average wOBA?", "wOBA: weighted on-base average",
     "average contribution to scoring runs", "weighted-on-base-average"),
    ("Are intentional walks included in the wOBA calculation?", "wOBA calculation: season-specific weights",
     "excluded from both numerator and denominator", "weighted-on-base-average"),
    ("Do wOBA weights change by season?", "wOBA calculation: season-specific weights",
     "do not reuse one year's weights", "weighted-on-base-average"),
    ("What does a wRC+ of 120 mean?", "wRC+: weighted runs created plus",
     "20 percent above average", "weighted-runs-created-plus"),
    ("Does OPS+ adjust for league and ballpark context?", "OPS+: adjusted on-base plus slugging",
     "100 representing league average", "on-base-plus-slugging-plus"),
    ("Do home runs count in BABIP?", "BABIP: batting average on balls in play",
     "excluding home runs", "babip"),
    ("Does a high BABIP prove a hitter was lucky?", "BABIP interpretation: skill and small samples",
     "does not prove", "babip"),
    ("How do fWAR and bWAR differ?", "WAR provider variants: fWAR and bWAR",
     "fWAR identifies FanGraphs", "wins-above-replacement"),
])
def test_advanced_statistics_retrieve_specific_support(rag, query, section, phrase, url_suffix):
    hits = rag.retrieve(query)
    assert any(hit.section.split(" > ")[-1] == section and phrase in hit.text
               and hit.url.endswith(url_suffix) for hit in hits), [
        (hit.section, round(hit.score, 3)) for hit in hits
    ]


def test_statistics_sections_have_explicit_citations_and_intact_caveats(rag):
    rag.ensure_ingested()
    chunks = [chunk for chunk in rag._chunks if chunk.source_id == "stats_sabermetrics"]
    for chunk in chunks:
        assert chunk.section.split(" > ")[-1] in APPROVED_SOURCES["stats_sabermetrics"]["section_urls"]
    calculation = [chunk for chunk in chunks if "wOBA calculation:" in chunk.section]
    assert len(calculation) == 1
    assert "AB + unintentional BB + SF + HBP" in calculation[0].text
    assert "season-specific" in calculation[0].text
    assert "no current-season coefficients" in calculation[0].text
    babip = [chunk for chunk in chunks if "BABIP: batting average" in chunk.section]
    assert len(babip) == 1
    assert "Illustrative example, not a real player's statistics" in babip[0].text
    assert "3 / 12 = .250" in babip[0].text


def test_unverified_leaderboard_numbers_are_not_evidence(rag):
    text = (rag.corpus_dir / "history_records_achievements.md").read_text()
    assert "does not supply a complete current leaderboard" in text
    assert ".424" not in text
    assert ".366" not in text
    # Retrieval may return methodological guidance, but it contains no winner.
    hits = rag.retrieve("Who holds the highest career batting average record?")
    assert hits
    assert not any("Ty Cobb" in hit.text or "Rogers Hornsby" in hit.text for hit in hits)


@pytest.mark.parametrize("query,source,phrase,url", [
    ("Can a starting pitcher remain as DH after being replaced on the mound?",
     "rules_designated_hitter", "may remain as DH but may not pitch again", RULEBOOK_2026_URL + "#page=77"),
    ("Can a starting pitcher keep pitching after being replaced as DH?",
     "rules_designated_hitter", "may keep pitching but may no longer bat for himself", RULEBOOK_2026_URL + "#page=77"),
    ("Can a substitute inherit the starting pitcher DH exception?",
     "rules_designated_hitter", "only on the initial lineup card", RULEBOOK_2026_URL + "#page=77"),
    ("Does moving the pitcher DH to another defensive position end the DH?",
     "rules_designated_hitter", "defensive position other than pitcher", RULEBOOK_2026_URL + "#page=77"),
    ("Does a pinch runner replacing the DH become the new DH?",
     "rules_designated_hitter", "becomes the new DH", RULEBOOK_2026_URL + "#page=75"),
    ("When did MLB adopt the universal designated hitter in both leagues?",
     "rules_designated_hitter", "2022 season", "https://www.mlb.com/news/mlb-rule-changes-for-2022"),
    ("Is an uncaught foul bunt with two strikes a strikeout?",
     "rules_strikes_balls", "uncaught foul bunt on the third strike is scored as a strikeout", RULEBOOK_2026_URL + "#page=145"),
    ("Is a caught foul bunt with two strikes scored as a strikeout?",
     "rules_strikes_balls", "caught foul fly, not a strikeout", RULEBOOK_2026_URL + "#page=145"),
    ("Does an untouched infield fly rolling foul before first base count?",
     "rules_infield_fly", "foul ball, not an infield-fly out", RULEBOOK_2026_URL + "#page=166"),
    ("Can an outfielder catch an infield fly?",
     "rules_infield_fly", "An outfielder may make the catch", RULEBOOK_2026_URL + "#page=166"),
    ("When can runners tag up on an infield fly after first touch?",
     "rules_infield_fly", "after the ball is first touched", RULEBOOK_2026_URL + "#page=166"),
    ("Who holds the MLB single-season hits record?",
     "history_records_achievements", "262 hits", "https://baseballhall.org/hall-of-famers/suzuki-ichiro"),
    ("How many career strikeouts did Nolan Ryan have?",
     "history_records_achievements", "5,714 regular-season strikeouts", "https://baseballhall.org/hall-of-famers/ryan-nolan"),
    ("Who holds the career pitching wins record?",
     "history_records_achievements", "511 pitching wins", "https://baseballhall.org/hall-of-famers/young-cy"),
    ("Does Mariano Rivera's 652 saves include his postseason saves?",
     "history_records_achievements", "separately reports 42 postseason saves", "https://baseballhall.org/hall-of-famers/rivera-mariano"),
    ("How many plate appearances qualify for a batting title?",
     "history_records_achievements", "502 plate appearances", RULEBOOK_2026_URL + "#page=156"),
    ("Can a player short of the plate appearance minimum win a batting title?",
     "history_records_achievements", "adding hitless at-bats for the shortfall", RULEBOOK_2026_URL + "#page=156"),
])
def test_remaining_document_conditions_and_sources(rag, query, source, phrase, url):
    hits = rag.retrieve(query)
    assert any(hit.source_id == source and phrase in hit.text and hit.url == url for hit in hits), [
        (hit.source_id, hit.section, round(hit.score, 3)) for hit in hits
    ]


def test_record_passages_keep_scope_and_review_date(rag):
    rag.ensure_ingested()
    records = [chunk for chunk in rag._chunks if chunk.url.startswith("https://baseballhall.org/")]
    assert len(records) == 4
    for record in records:
        assert "December 2, 2026" in record.text
        assert "regular-season" in record.text or "regular season" in record.text