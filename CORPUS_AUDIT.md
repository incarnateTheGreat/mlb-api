# Existing RAG corpus audit — corrective passes

Audit date: **2026-12-02**. Scope: the existing eight local documents, not expansion.
This is a factual/editorial pass, **not a completed legal review or production certification**.
No live model calls were made. Public reference pages were inspected read-only; no
external page bodies were stored in the corpus. Some candidate URLs returned 404 or
no usable text. They are not counted as verified sources.

## Findings and disposition

| Document          | Finding                                                                                                                    | Action / remaining review                                                                                                                                                                                                                                                                                         |
| ----------------- | -------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Infield fly       | Core conditions were present, but purpose, first-only counterexample, declaration, and runner consequences needed context. | Added conditions, fair/foul rolls, ordinary effort and outfielder catches, first-touch tag-up timing, and separate dead-ball caveats. Edge cases checked against the 2026 rulebook definition.                                                                                                                    |
| Designated hitter | Basic overview did not explain the starting pitcher/DH exception or effective seasons.                                     | Verified 2026 Rule 5.11 and the 2022 adoption announcement. Added substitutions, DH termination, separate starting-pitcher/DH roles, and initial-lineup limitations. Distinguished lineup rules from two-way roster eligibility.                                                                                  |
| Strikes/balls     | Claimed any swing or fair bunt was a strike; implied all third strikes automatically retired the batter.                   | Corrected swing/contact distinction; added caught foul-tip and uncaught-third-strike conditions. Verified two-strike foul bunts and the caught-foul-fly scoring exception against Rules 5.09(a)(4) and 9.15(a)(4). Season-specific ABS/automatic penalty coverage remains outside this pass.                      |
| Double plays      | Force mechanics were incomplete and examples confused force, tag, and appeal outs.                                         | Added order-of-outs example, force removal, and catch/appeal distinction.                                                                                                                                                                                                                                         |
| Sabermetrics      | FIP used 'strikes' and omitted hit-by-pitches; fixed OPS/WAR quality bands were presented as universal.                    | Corrected FIP components, explained WAR provider differences, removed universal thresholds, added a labelled OPS arithmetic example. No predictive certainty claims.                                                                                                                                              |
| World Series      | Very thin overview, no historical exceptions.                                                                              | Added 1903/1919–1921 best-of-nine context and missing 1904/1994 editions; avoid inferring season winners or current title totals.                                                                                                                                                                                 |
| Records           | Unqualified rate records, era-dependent pitching records, and a regular-season streak under postseason.                    | Removed the unverified leaderboard. Restored four Hall of Fame-sourced counting records (Ichiro hits, Ryan strikeouts, Young wins, Rivera saves) with regular-season scope and review dates. Added Rule 9.22(a) batting-title qualification and its shortfall exception. Unverified rate leaders remain excluded. |
| League structure  | Two Wild Cards per league, fixed 19-game division schedule, and stale Athletics naming.                                    | Added the 2022-onward 12-team bracket and three Wild Cards per league; removed fixed opponent counts and city/team list. Current team names/locations should use current references rather than speculation about a future relocation.                                                                            |

## References inspected

These are references for facts, not an assertion of source reuse permissions. URLs
are mapped to the relevant section where supported by the registry. Additional
references below supply context beyond the single URL in the API citation contract.

- [MLB infield fly](https://www.mlb.com/glossary/rules/infield-fly): conditions, purpose, declaration, runners.
- [MLB strike zone](https://www.mlb.com/glossary/rules/strike-zone): vertical limits and stance.
- [MLB strikeout](https://www.mlb.com/glossary/standard-stats/strikeout): foul strikes and uncaught-third-strike conditions.
- [MLB foul tip](https://www.mlb.com/glossary/rules/foul-tip): legal catch, third strike, live ball.
- [MLB foul ball](https://www.mlb.com/glossary/rules/foul-ball): fair/foul context.
- [MLB double play](https://www.mlb.com/glossary/standard-stats/double-play) and [force play](https://www.mlb.com/glossary/rules/force-play): outs, examples, and removal of force.
- [MLB FIP](https://www.mlb.com/glossary/advanced-stats/fielding-independent-pitching): strikeouts, walks, HBP, home runs.
- [MLB WAR](https://www.mlb.com/glossary/advanced-stats/wins-above-replacement): replacement level and provider differences.
- [MLB OPS](https://www.mlb.com/glossary/standard-stats/on-base-plus-slugging): OBP + SLG.
- [MLB exit velocity](https://www.mlb.com/glossary/statcast/exit-velocity) and [launch angle](https://www.mlb.com/glossary/statcast/launch-angle): contact measurements.
- [MLB World Series history](https://www.mlb.com/postseason/history/world-series): format history and absent editions.
- [MLB playoff format FAQ](https://www.mlb.com/news/mlb-playoff-format-faq): format introduced in 2022, byes, bracket, no reseeding.
- [MLB club directory](https://www.mlb.com/team): current club reference, including Athletics/Sutter Health Park; no claim of a completed Las Vegas move.
- [MLB terms](https://www.mlb.com/official-information/terms-of-use): rights are reserved; the previous public-domain assertion was unsupported.
- [2026 Official Baseball Rules](https://mktg.mlbstatic.com/mlb/official-information/2026-official-baseball-rules.pdf): edition and rights notice verified; PDF pages 54 (foul bunt), 74–77 (DH), 145 (strikeout scoring), 156 (batting-title qualification), and 166 (Infield Fly definition) inspected. Citation fragments use PDF page numbers, not printed rulebook page numbers.
- [MLB 2022 rule changes](https://www.mlb.com/news/mlb-rule-changes-for-2022): universal DH adoption and initial starting-pitcher/DH arrangement.
- National Baseball Hall of Fame profiles: [Ichiro Suzuki](https://baseballhall.org/hall-of-famers/suzuki-ichiro), [Nolan Ryan](https://baseballhall.org/hall-of-famers/ryan-nolan), [Cy Young](https://baseballhall.org/hall-of-famers/young-cy), and [Mariano Rivera](https://baseballhall.org/hall-of-famers/rivera-mariano). Each record passage retains its own source, scope, and December 2, 2026 review date.

The general [MLB statistics landing page](https://www.mlb.com/stats) is a navigation
reference for the records document, not a verified leaderboard snapshot. The previously
used official-rules landing URL returned 404 during follow-up. The current PDF was
located through [MLB official information](https://www.mlb.com/official-information).
Only the DH document has document-level version `2026`; mixed-reference documents
retain section-specific rulebook URLs without claiming that all content has one edition.

## Retrieval changes and checks

- Whole paragraphs are packed within sections, with title/heading context. The
  configured chunk size is a soft target; no sentence or conditional clause is sliced.
- Source IDs remain unchanged. Chunk IDs now use a 20-hex-character SHA-256 prefix
  of the passage, so unrelated insertions do not renumber existing passages.
- Citation sections name the actual section; OPS, WAR, and force-play passages can
  use their own reference URLs rather than the document's default URL.
- Thirty-one question-to-passage cases cover definitions, paraphrases, misleading
  premises, and season-dependent questions. Additional tests cover paragraph
  preservation, stable IDs, metadata, citation URLs, record scope/review dates, and
  missing leaderboard evidence.
- The first follow-up run missed the first-touch tag-up passage in the top four.
  Separating tag-up timing from dead-ball exceptions improves topic focus without
  changing the retrieval threshold or weakening the supporting-passage assertion.
- The existing infield-fly HTTP regression now chooses the supporting passage's
  evidence ID rather than assuming it is always the first retrieval hit.

Validation after the follow-up: **53 focused tests passed**, then **215 tests passed**
across the corpus, evidence, policy, diagnostics, safety, service, provider, and endpoint
regressions. Tests used offline fixtures, not live model calls. All 31 question-to-passage
cases passed with unchanged retrieval defaults. `git diff --check` passed. Existing
`datetime.utcnow()` deprecation warnings and unrelated ingestion-file static-analysis
warnings remain; these results are not a full-project or live semantic evaluation.

## December 4 follow-up — OBP and SLG foundations

The existing statistics document explained OPS without defining its two components.
Added short factual summaries for OBP and SLG, their different treatment of walks and
hit-by-pitches, OBP exclusions (errors, fielder's choices, dropped third strikes, and
sacrifice bunts), SLG hit weights, and a clearly labelled synthetic worked example.
The example separates four hits from eight total bases in ten at-bats; it is not a
player-stat lookup or a prediction. No live scores or player statistics were added.

References inspected read-only on **December 4, 2026**:

- [MLB OBP](https://www.mlb.com/glossary/standard-stats/on-base-percentage): credited
  times on base and exclusions. This pass does not add a full OBP denominator formula.
- [MLB SLG](https://www.mlb.com/glossary/standard-stats/slugging-percentage): total bases
  per at-bat, hit weights, exclusion of walks/HBP, and bases versus actual run value.

Each added section has a specific glossary citation. FIP's existing default reference
is also explicitly mapped, so adding sections cannot accidentally repoint its citation.
The same eight topic IDs remain in use; no source article bodies were stored or copied.
`reference_only` and the pending human rights/factual review requirements are unchanged.

Thirteen new offline tests cover retrieval of definitions, paraphrases, misleading
premises, exclusions, citation URLs, and keeping the worked example's arithmetic and
illustrative label in one passage. **207 focused tests passed** across corpus quality,
the evaluation harness, and player comparisons, with unchanged retrieval defaults.
These tests verify passage retrieval and application behavior, not real-model prose.

## December 4 statistics expansion and retrieval baseline

See [CORPUS_SOURCE_INVENTORY.md](CORPUS_SOURCE_INVENTORY.md) for the bounded source
inventory, references inspected, pending reviews, and research-only candidates.
Added original factual summaries for wOBA, its season-dependent calculation scope,
wRC+, OPS+, BABIP, and BABIP interpretation. WAR provider differences now have
their own passage, including fWAR/bWAR/rWAR aliases; the general WAR definition
remains separate. FIP's existing summary is retained. No seasonal coefficients,
live leaderboards, copied article bodies, or universal quality bands were added.

Seven section citation mappings were added under the existing statistics topic;
all eight document/topic IDs remain unchanged. Statistics attribution now names
MLB, rather than also naming SABR without a corresponding source reference.
The initial fWAR/bWAR retrieval miss was fixed by separating provider methodology
from the general WAR definition, not by changing the query or lowering thresholds.

**59 corpus tests passed**, including nine new regressions. The separate 24-question
development benchmark retrieved expected passages for **17 of 20 supported
questions** (hit rate@4 **85%**, MRR@4 **0.7875**), with no query errors. Three of
four unsupported questions retrieved related text; this is not evidence that the
answer layer abstains correctly. Known misses remain visible. See
[eval/RETRIEVAL_BASELINE.md](eval/RETRIEVAL_BASELINE.md) for methodology, results,
and the unrun semantic/hybrid comparison. Human factual/rights review is still
pending. No embedding downloads, provider calls, or database changes were made.

Final targeted offline validation: **550 tests passed**, with 243 existing
`datetime.utcnow()` deprecation warnings. This includes 15 retrieval-evaluator
tests, 59 corpus tests, and the existing evaluation, game-evidence, safety,
provider-fake, and endpoint suites. `git diff --check` passed. Unrelated existing
ingestion-file diagnostics remain; this is not a full-project or live-model run.

## Still pending before completing this milestone

- Human factual review of all rewritten prose, including the verified primary-rulebook
  summaries and their season applicability. These summaries are not exhaustive rules guides.
- Additional record-by-record verification beyond the four restored counting records,
  with modern league coverage and explicit qualification rules. Do not silently restore
  the old list or infer unsupported rate leaders from batting-title qualifications.
- Human rights/terms decision; `reference_only` is not a license grant. The existing
  runtime topic allowlist does not yet enforce a separate reviewed/superseded lifecycle.
- Source-version/content-hash manifest and effective-season filters. Passage hashes
  are implemented, but they are not a full provenance/versioning system.
- Live answer-entailment and abstention evaluation. Offline retrieval tests do not
  prove semantic correctness, and unknown-record guidance can still be retrieved.
- Broader retrieval benchmark and threshold calibration after the corpus changes.
  The existing top-k and minimum-score defaults have not been retuned.

Deployment/restart rebuilds the in-memory index from local Markdown. No database or
pgvector migration is required. Historical ingestion/evaluation JSON reports have not
been regenerated and must not be treated as results for this revision.
