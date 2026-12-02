# RAG Corpus Policy

## Overview

This document defines the source whitelist, metadata contract, and governance for the MLB API RAG knowledge base. All ingested sources must comply with this policy.

## December 2026 audit clarification

See [CORPUS_AUDIT.md](CORPUS_AUDIT.md) for verified references, corrections, and pending
reviews. The registry is a topic allowlist, **not a legal permission grant**. Publicly
accessible material is not necessarily public domain or freely reusable. MLB rules
are not U.S. government regulations. MLB's published terms reserve rights in its content.
Local documents are concise factual summaries; do not bulk-copy source articles or
rulebooks. Attribution alone does not establish permission. A human rights/terms review
is still required before claiming that production ingestion is legally approved.

## Approved Sources

### Category 1: Official MLB Rules & Regulations

- **MLB Official Rules** (rulebook sections)
  - References: MLB glossary and [2026 Official Baseball Rules](https://mktg.mlbstatic.com/mlb/official-information/2026-official-baseball-rules.pdf)
  - Edition: verified for the DH summary; mixed-source documents use section-specific citations
  - Usage classification: `reference_only`; no public-domain claim or copying permission
  - Attribution: "MLB Official Rules"

### Category 2: Public Statistical Data

- **MLB StatsAPI Public Data**
  - URL pattern: `https://statsapi.mlb.com/api/v1`
  - Usage: Publicly reachable endpoint; verify applicable terms, not an open-license assumption
  - Attribution: "MLB StatsAPI"

### Category 3: Historical Baseball Knowledge

- **National Baseball Hall of Fame player profiles**
  - URL pattern: `https://baseballhall.org/hall-of-famers/`
  - Usage classification: `reference_only`; factual verification is not copying permission
  - Attribution: "National Baseball Hall of Fame profiles"
  - Current scope: four individually verified counting records with regular-season scope and review dates; not a complete leaderboard

- **Baseball Reference (public sections)**
  - URL pattern: `https://www.baseball-reference.com/`
  - Usage: Public access does not imply an open license; verify terms and permissions
  - Attribution: "Baseball Reference"

## Metadata Contract

Every ingested source must include:

```python
{
    "source_id": "rules_infield_fly",           # Stable snake_case identifier
    "title": "Infield Fly Rule",                # Human-readable title
    "url": "https://...",                       # Source URL (HTTPS)
    "section": "Rule 5.09",                     # Section/heading within source
    "license_type": "reference_only",          # Classification, not permission to copy
    "attribution": "MLB Official Rules",        # Attribution text
    "ingested_date": "2026-09-15",              # ISO 8601 date
    "version": None,                           # Never invent a source edition
}
```

## Non-Whitelisted Categories

❌ **Prohibited** (do not ingest):

- Paywalled content (ESPN+, MLB.TV subscriber-only)
- User-generated content (Reddit, fan blogs)
- Copyrighted commentary or analysis
- Real-time data requiring license agreements
- Personal player opinions or quotes (without explicit permission)
- Predictive models or proprietary algorithms

## Ingestion Process

1. **Source Validation**
   - Verify source is in approved list
   - Check license compliance
   - Confirm HTTPS availability

2. **Metadata Attachment**

- Maintain metadata in `APPROVED_SOURCES` (frontmatter is not currently parsed)
- Validate all required fields present
- Record ingestion timestamp

3. **Chunking & Embedding**

- Pack whole paragraphs within Markdown sections (700-character soft target)
- Keep oversized paragraphs intact; orchestration enforces its hard context budget
- Use normalized term-frequency vectors and cosine similarity (not neural embeddings)
- Use source ID plus passage SHA-256 prefix for stable content-addressed chunk IDs
- Include document/section headings in passages and citations
- Legacy character-overlap configuration is not used by section-based chunking

4. **Quality Checks**
   - Verify chunks are retrievable
   - Test citation building (URLs resolve, snippets are accurate)
   - Log chunk statistics

## Citation Requirements

All RAG responses must include:

- ✓ **source_id**: Links back to corpus metadata
- ✓ **title**: Human-readable source name
- ✓ **url**: Clickable link to original source
- ✓ **snippet**: Relevant excerpt (50-200 chars)
- ✓ **source_type**: Always "document" for RAG sources

Example citation:

```json
{
  "source_id": "rules_infield_fly",
  "source_type": "document",
  "title": "Infield Fly Rule",
  "url": "https://www.mlb.com/glossary/rules/infield-fly",
  "snippet": "An infield fly is a fair fly ball that an infielder can catch with ordinary effort.",
  "section": "Rule 5.09(a)(5)"
}
```

## Versioning

- **Current Policy Version**: 1.2 (rulebook and Hall of Fame references; rights approval pending)
- **Effective Date**: December 2, 2026
- **Last Updated**: December 2, 2026

Future major versions will be documented in git commit history with breaking change notes.

## Governance

- Policy changes require approval from the AI engineering team
- Source additions require explicit whitelist modification
- Quarterly audit of ingested sources against this policy
- Any compliance violations result in immediate source removal
