"""
RAG Corpus Ingestion Pipeline

Loads, validates, and processes markdown sources into the vector store.
Handles metadata extraction, chunking, embedding, and citation building.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
import json

RULEBOOK_2026_URL = "https://mktg.mlbstatic.com/mlb/official-information/2026-official-baseball-rules.pdf"
INFIELD_FLY_DEFINITION_URL = RULEBOOK_2026_URL + "#page=166"


@dataclass
class SourceMetadata:
    """Source metadata from the registry, not Markdown frontmatter."""
    source_id: str
    title: str
    url: str
    section: str
    license_type: str  # reference_only does NOT grant permission to copy source text
    attribution: str
    ingested_date: str
    version: Optional[str] = None


# Approved sources (whitelist)
APPROVED_SOURCES = {
    # === Official MLB Rules & Regulations ===
    "rules_infield_fly": {
        "title": "Infield Fly Rule",
        "url": "https://www.mlb.com/glossary/rules/infield-fly",
        "section_urls": {
            "Fair or foul near a baseline": INFIELD_FLY_DEFINITION_URL,
            "Ordinary effort and the fielder's position": INFIELD_FLY_DEFINITION_URL,
            "Tagging up after first touch": INFIELD_FLY_DEFINITION_URL,
            "Separate dead-ball events": INFIELD_FLY_DEFINITION_URL,
        },
        "license_type": "reference_only",
        "attribution": "MLB Official Rules",
        "category": "Official MLB Rules & Regulations",
    },
    "rules_designated_hitter": {
        "title": "Designated Hitter Rule",
        "url": RULEBOOK_2026_URL + "#page=74",
        "version": "2026",
        "section_urls": {
            "Purpose and season scope": "https://www.mlb.com/news/mlb-rule-changes-for-2022",
            "Substitutions and the batting order": RULEBOOK_2026_URL + "#page=75",
            "Losing the designated hitter": RULEBOOK_2026_URL + "#page=76",
            "Starting pitcher also serving as DH": RULEBOOK_2026_URL + "#page=77",
            "Limits of the starting pitcher exception": RULEBOOK_2026_URL + "#page=77",
        },
        "license_type": "reference_only",
        "attribution": "MLB Official Rules",
        "category": "Official MLB Rules & Regulations",
    },
    "rules_strikes_balls": {
        "title": "Strike Zone and Strikes Rule",
        "url": "https://www.mlb.com/glossary/rules/strike-zone",
        "section_urls": {
            "Swings, contact, and foul tips": "https://www.mlb.com/glossary/rules/foul-tip",
            "Strikeouts and an uncaught third strike": "https://www.mlb.com/glossary/standard-stats/strikeout",
            "Foul bunts with two strikes": RULEBOOK_2026_URL + "#page=145",
        },
        "license_type": "reference_only",
        "attribution": "MLB Official Rules",
        "category": "Official MLB Rules & Regulations",
    },
    "rules_double_play": {
        "title": "Double Play Rule",
        "url": "https://www.mlb.com/glossary/standard-stats/double-play",
        "section_urls": {"Force plays and the order of outs": "https://www.mlb.com/glossary/rules/force-play"},
        "license_type": "reference_only",
        "attribution": "MLB Official Rules",
        "category": "Official MLB Rules & Regulations",
    },
    # === Historical Baseball Knowledge ===
    "history_world_series": {
        "title": "World Series History",
        "url": "https://www.mlb.com/postseason/history/world-series",
        "license_type": "reference_only",
        "attribution": "MLB Official Records",
        "category": "Historical Baseball Knowledge",
    },
    "history_records_achievements": {
        "title": "Baseball Records and Scoped Historical Achievements",
        "url": "https://www.mlb.com/stats",
        "section_urls": {
            "Ichiro Suzuki: single-season hits": "https://baseballhall.org/hall-of-famers/suzuki-ichiro",
            "Nolan Ryan: career strikeouts": "https://baseballhall.org/hall-of-famers/ryan-nolan",
            "Cy Young: career wins": "https://baseballhall.org/hall-of-famers/young-cy",
            "Mariano Rivera: regular-season and postseason saves": "https://baseballhall.org/hall-of-famers/rivera-mariano",
            "Batting-title qualification is not every record's qualification": RULEBOOK_2026_URL + "#page=156",
        },
        "license_type": "reference_only",
        "attribution": "National Baseball Hall of Fame profiles; MLB Official Baseball Rules",
        "category": "Historical Baseball Knowledge",
    },
    # === Baseball Statistics & Analytics ===
    "stats_sabermetrics": {
        "title": "Sabermetrics and Advanced Baseball Statistics",
        "url": "https://www.mlb.com/glossary/advanced-stats/fielding-independent-pitching",
        "section_urls": {
            "WAR: wins above replacement": "https://www.mlb.com/glossary/advanced-stats/wins-above-replacement",
            "WAR provider variants: fWAR and bWAR": "https://www.mlb.com/glossary/advanced-stats/wins-above-replacement",
            "OPS: on-base plus slugging": "https://www.mlb.com/glossary/standard-stats/on-base-plus-slugging",
            "OBP: on-base percentage": "https://www.mlb.com/glossary/standard-stats/on-base-percentage",
            "SLG: slugging percentage": "https://www.mlb.com/glossary/standard-stats/slugging-percentage",
            "SLG worked example: total bases, not hits": "https://www.mlb.com/glossary/standard-stats/slugging-percentage",
            "FIP: fielding independent pitching": "https://www.mlb.com/glossary/advanced-stats/fielding-independent-pitching",
            "wOBA: weighted on-base average": "https://www.mlb.com/glossary/advanced-stats/weighted-on-base-average",
            "wOBA calculation: season-specific weights": "https://www.mlb.com/glossary/advanced-stats/weighted-on-base-average",
            "wRC+: weighted runs created plus": "https://www.mlb.com/glossary/advanced-stats/weighted-runs-created-plus",
            "OPS+: adjusted on-base plus slugging": "https://www.mlb.com/glossary/advanced-stats/on-base-plus-slugging-plus",
            "BABIP: batting average on balls in play": "https://www.mlb.com/glossary/advanced-stats/babip",
            "BABIP interpretation: skill and small samples": "https://www.mlb.com/glossary/advanced-stats/babip",
            "Exit velocity and launch angle": "https://www.mlb.com/glossary/statcast/exit-velocity",
        },
        "license_type": "reference_only",
        "attribution": "MLB Official Information",
        "category": "Baseball Statistics & Analytics",
    },
    # === League Structure & Organization ===
    "structure_league_teams": {
        "title": "MLB League Structure and Postseason",
        "url": "https://www.mlb.com/news/mlb-playoff-format-faq",
        "section_urls": {"Leagues and divisions": "https://www.mlb.com/team"},
        "license_type": "reference_only",
        "attribution": "MLB Official Organization",
        "category": "League Structure & Organization",
    },
}


class CorpusValidator:
    """Validates ingested sources against policy."""

    def validate_source(self, source_id: str, metadata: dict) -> tuple[bool, list[str]]:
        """
        Validate source metadata against corpus policy.
        
        Returns:
            (is_valid, error_messages)
        """
        errors = []

        # Check whitelist
        if source_id not in APPROVED_SOURCES:
            errors.append(f"Source '{source_id}' not in approved whitelist")
            return False, errors

        # Check required fields
        required_fields = ["title", "url", "section", "license_type", "attribution"]
        for field in required_fields:
            if field not in metadata or not metadata[field]:
                errors.append(f"Missing required field: {field}")

        # Check URL is HTTPS
        if metadata.get("url") and not metadata["url"].startswith("https://"):
            errors.append("URL must use HTTPS")

        # Check license type is valid
        valid_licenses = ["public_domain", "cc_by", "public_data", "reference_only"]
        if metadata.get("license_type") not in valid_licenses:
            errors.append(f"Invalid license_type (must be one of {valid_licenses})")

        return len(errors) == 0, errors

    def build_metadata(self, source_id: str) -> SourceMetadata:
        """Build validated metadata from whitelist."""
        approved = APPROVED_SOURCES.get(source_id)
        if not approved:
            raise ValueError(f"Source {source_id} not in whitelist")

        return SourceMetadata(
            source_id=source_id,
            title=approved["title"],
            url=approved["url"],
            section=approved["title"],
            license_type=approved["license_type"],
            attribution=approved["attribution"],
            ingested_date=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            # A source year must be verified, not inferred from a filename.
            version=approved.get("version"),
        )


class CorpusIngestionStats:
    """Statistics from corpus ingestion run."""

    def __init__(self):
        self.sources_processed: int = 0
        self.sources_ingested: int = 0
        self.sources_failed: list[tuple[str, str]] = []
        self.total_chunks: int = 0
        self.total_tokens: int = 0
        self.ingestion_start: datetime = None
        self.ingestion_end: datetime = None

    @property
    def ingestion_duration_ms(self) -> int:
        if self.ingestion_start and self.ingestion_end:
            return int((self.ingestion_end - self.ingestion_start).total_seconds() * 1000)
        return 0

    def to_dict(self) -> dict:
        """Export stats as dictionary."""
        return {
            "sources_processed": self.sources_processed,
            "sources_ingested": self.sources_ingested,
            "sources_failed": len(self.sources_failed),
            "failed_sources": self.sources_failed,
            "total_chunks": self.total_chunks,
            "total_tokens_approx": self.total_tokens,
            "ingestion_duration_ms": self.ingestion_duration_ms,
            "timestamp": self.ingestion_end.isoformat() if self.ingestion_end else None,
        }

    def to_json(self) -> str:
        """Export stats as JSON."""
        return json.dumps(self.to_dict(), indent=2)

    def print_summary(self):
        """Print human-readable summary."""
        print(f"\n{'='*70}")
        print(f"CORPUS INGESTION SUMMARY")
        print(f"{'='*70}")
        print(f"Sources processed:    {self.sources_processed}")
        print(f"Sources ingested:     {self.sources_ingested}")
        print(f"Sources failed:       {len(self.sources_failed)}")
        if self.sources_failed:
            print(f"\nFailed sources:")
            for source_id, error in self.sources_failed:
                print(f"  • {source_id}: {error}")
        print(f"\nChunking stats:")
        print(f"  Total chunks:       {self.total_chunks}")
        print(f"  Approx tokens:      {self.total_tokens}")
        print(f"  Ingestion time:     {self.ingestion_duration_ms}ms")
        print(f"{'='*70}\n")


def estimate_token_count(text: str) -> int:
    """Rough estimate: 1 token ≈ 4 chars (Claude tokenization)."""
    return len(text) // 4
