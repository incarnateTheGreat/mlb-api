# Statistics source inventory

Reference inspection date: **2026-12-04**. Scope: statistics definitions and
interpretation, not live player data or a comprehensive baseball encyclopedia.

This is a research inventory, **not permission to copy or production approval**.
The runtime topic allowlist and `reference_only` classification are not rights
decisions. Human factual review and human rights/terms review remain **pending**
for the local summaries. No external article bodies, comments, historical player
examples, or rating tables are imported.

## Official references for this bounded expansion

| Topic        | Reference                                                                            | Facts inspected / scope                                                                                                   | Local disposition                                                                |
| ------------ | ------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------- |
| OBP          | [MLB OBP](https://www.mlb.com/glossary/standard-stats/on-base-percentage)            | Credited times on base and exclusions; inspected in the earlier December 4 pass                                           | Existing concise summary                                                         |
| SLG          | [MLB SLG](https://www.mlb.com/glossary/standard-stats/slugging-percentage)           | Hit-base weights versus run value; inspected in the earlier December 4 pass                                               | Existing summary and synthetic arithmetic example                                |
| OPS          | [MLB OPS](https://www.mlb.com/glossary/standard-stats/on-base-plus-slugging)         | OBP + SLG; earlier December 2 audit, not rechecked in this pass                                                           | Existing summary                                                                 |
| wOBA         | [MLB wOBA](https://www.mlb.com/glossary/advanced-stats/weighted-on-base-average)     | Weighted batting outcomes; unintentional walks, HBP, hits; season-dependent factors; denominator includes sacrifice flies | Added definition and season/denominator caveat, not a table of constants         |
| wRC+         | [MLB wRC+](https://www.mlb.com/glossary/advanced-stats/weighted-runs-created-plus)   | League-average 100 scale; park/era context; batting run creation                                                          | Added interpretation with synthetic scale example, not a calculation engine      |
| OPS+         | [MLB OPS+](https://www.mlb.com/glossary/advanced-stats/on-base-plus-slugging-plus)   | League/park-adjusted index with average 100                                                                               | Added definition; do not infer a raw OPS ratio from the page's shorthand example |
| BABIP        | [MLB BABIP](https://www.mlb.com/glossary/advanced-stats/babip)                       | Excludes home runs and strikeouts; applies to hitters and pitchers; skill can influence results                           | Added definition and interpretation limits, no fixed regression guarantee        |
| WAR variants | [MLB WAR](https://www.mlb.com/glossary/advanced-stats/wins-above-replacement)        | fWAR versus bWAR/rWAR; pitching FIP versus RA9                                                                            | Retained distinction in focused provider passage; added abbreviations            |
| FIP          | [MLB FIP](https://www.mlb.com/glossary/advanced-stats/fielding-independent-pitching) | HR, BB, HBP, K, IP and scaling constant                                                                                   | Retain existing bounded summary                                                  |

MLB pages were read directly over verified HTTPS after the webpage reader returned
unrelated tracker URLs. Those tracker URLs were not followed. Source pages may
change: this date is an inspection date, **not a source edition or effective season**.
Passage content hashes exist at runtime; a full source-version manifest is still
future work. Citation URLs are maintained in
[app/services/corpus_ingestion.py](app/services/corpus_ingestion.py).

## Research candidates — not newly allowlisted or ingested

| Candidate                                                                                                                                      | Potential value                                                                     | Status / required next action                                                                                         |
| ---------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| [FanGraphs wOBA library entry](https://library.fangraphs.com/offense/woba/)                                                                    | Detailed formula and annual coefficients; underlying article inspected December 4   | Candidate only. Older examples and rating bands must not be presented as current or universal. Comments are excluded. |
| [FanGraphs descriptive/predictive guide](https://library.fangraphs.com/the-beginners-guide-to-understanding-descriptive-and-predictive-stats/) | Explain why describing past results is different from predicting future performance | Library index inspected; detailed article verification and rights decision still needed.                              |
| [FanGraphs Library](https://library.fangraphs.com/)                                                                                            | Small samples, splits, provider methodology                                         | Select individual pages; do not crawl or bulk-import the library.                                                     |

The [FanGraphs terms endpoint](https://www.fangraphs.com/about/terms-of-service)
returned HTTP 403 during this pass. No access controls were bypassed, and its terms
are **not verified**. A human must obtain and review applicable terms/permissions
before approving reuse. [MLB terms](https://www.mlb.com/official-information/terms-of-use)
were inspected in the December 2 audit; no new permission or open license is assumed.
See [CORPUS_POLICY.md](CORPUS_POLICY.md).

## Content and review checklist

- Prefer a focused definition, calculation scope, and limitation over many pages.
- Keep a caveat with the fact it qualifies; never split a formula from its season
  or provider context merely to meet a chunk-size target.
- Mark invented arithmetic examples as illustrative, not actual player results.
- Keep league averages and seasonal coefficients out unless versioned and verified.
- Never combine provider-specific WAR values as if their methods were identical.
- Test precise abbreviations and paraphrases; retain misses rather than rewriting
  every question to match the corpus vocabulary.
- Treat expected passages as editorial judgments awaiting human review, not an
  independent semantic gold standard.

## Retrieval experiment and pgvector decision

1. Establish a reproducible lexical baseline on the expanded corpus, including
   exact terms, paraphrases, near-neighbor confusions, and unsupported questions.
2. In an approved environment, select a locally runnable embedding model after
   checking its license, pinned revision, disk/memory needs, and download approval.
   No model has been downloaded or approved by this inventory.
3. Compare lexical, semantic, and hybrid keyword/semantic retrieval on the **same**
   passages and questions. Record per-query misses, rank, citation correctness,
   latency, model revision, corpus hash, and thresholds. Reserve new human-written
   held-out questions before tuning; current development cases are not held out.
4. Use pgvector only after retrieval benefits or persistence/concurrency needs are
   demonstrated. Semantic quality comes from embeddings and ranking, not moving
   identical vectors into a database. Start with exact search; add approximate
   indexing only when measured latency warrants its recall trade-off.

Keep provider calls, database migrations, production retrieval settings, and paid
infrastructure unchanged during the offline baseline. A local embedding comparison
is still a model execution and is deferred until the environment/model is approved.
