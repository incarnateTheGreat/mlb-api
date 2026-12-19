# Contextual hitter comparisons — first backend slice

Implemented December 3, 2026. Frontend wiring and approved-environment live evaluation
remain separate. This is one hitter, two ordered MLB regular seasons; no pgvector,
new database tables, or unconstrained model-generated statistical analysis.

## Request contract

Use the existing CSRF-protected `POST /analysis/copilot/query` endpoint. Supply the
selected player and seasons from the player page; do not extract them with a model.
Example (player ID is illustrative):

```json
{
  "query": "How did OBP and SLG contribute to the change in OPS?",
  "mode": "auto",
  "context": {
    "player_id": 123,
    "season": 2024,
    "comparison_season": 2025
  }
}
```

- `season` is the earlier baseline; `comparison_season` must be later, distinct,
  and no later than the server's current calendar year. Both must be strict integers
  in the existing supported range beginning at 1900. A current-year snapshot is not
  necessarily a completed season.
- `player_id` and both seasons are required for comparison. No concurrent game/team
  selector, date range, pitching split, or browser-supplied statistics are accepted.
  `split_type` may be omitted or `season`/`hitting`.
- `auto` is recommended. `hybrid` also accepts comparison requests. The actual
  `query_mode` reflects the selected intent: a numerical comparison can be tool-only.
- Explicit `tool` mode returns only statistics; an OPS-explanation request becomes
  partial with `explanation_requires_hybrid`. `rag` with a comparison selector is
  rejected rather than silently ignoring the seasons.
- Existing requests without `comparison_season` keep their existing routes.

Suggested questions:

- "What changed between these seasons?"
- "How did OBP and SLG contribute to the change in OPS?"
- "How can AVG fall while OPS rises in these seasons?"

## Supported evidence

The new `compare_hitting_seasons` tool makes exactly two concurrent, bounded calls
to `/people/{id}/stats` with fixed `stats=season`, `group=hitting`, `gameType=R`,
and `sportIds=1`. Each call has the existing tool timeout; the orchestration's total
deadline still applies. A timeout or failure in one season retains the other season's
evidence but cannot produce a two-season delta for missing fields.

Unlike the legacy single-season method, this path preserves and validates split
metadata. Player and season must match. Explicitly conflicting game type, sport,
statistical group, or split metadata is rejected. Where game type/sport are absent
in the response, scope comes from the fixed request—not a model's inference.

For multiple team rows, a unique no-team aggregate is required. Do not silently
select the first team or sum rates. A single row from the whole-season request is
accepted; ambiguous multi-row results are unavailable. This cautious interpretation
needs verification against real single-team and traded-player responses in staging.

Fields:

- Rates: AVG, OBP, SLG, OPS.
- Counts: plate appearances, at-bats, hits, home runs, walks.
- Metadata: player ID, season, hitting group, regular-season scope, fetch time, and
  season status (`available`, `missing`, `ambiguous`, `invalid`, `unavailable`).

The optional response `player_comparison` contains `baseline`, `comparison`,
`rate_deltas`, `count_deltas`, and `complete`. Other routes leave it null. Rate values
and deltas are decimal strings, including signs on differences; do not parse them
as percentages. Differences mean **later minus earlier**. Counts are integers.

Missing/invalid fields remain null and their deltas are absent. Zero counts remain
zero. Zero plate appearances do not establish measured .000 rates. Counts are checked
for basic relationships; rates have metric-specific bounds. Published OPS inconsistent
with OBP + SLG beyond a .002 tolerance is omitted, not repaired. This tolerance accounts
for independently rounded published values; it is not proof of underlying exact rates.

## How the answer is composed

The policy classifier still runs first and supplies a constrained `player_intent`:

- `compare`: bounded numerical comparison.
- `ops_change`: comparison plus the mathematical OPS explanation.
- `unsupported`: other stats, pitchers, rankings, predictions, injuries, trades,
  causal stories, or monthly/team/opponent/postseason filters.
- `clarify`: ambiguous or conflicting identity/season references.

Refusal and clarification always take precedence. The classifier cannot select
arbitrary tools or replace validated IDs/seasons. Missing/unsupported intent causes
no MLB or RAG access. An incorrectly allowed question can still yield an irrelevant
answer; offline tests do not establish classification accuracy or jailbreak immunity.

Statistical facts and their associations are formatted directly from typed evidence.
Decimal differences are computed in code and recalculated at the response boundary,
not trusted from cached derived fields. Each available season receives a separate
StatsAPI citation with its scope and fetch time.

For `ops_change`, retrieval uses a fixed OPS concept query, not the raw user text.
Only the existing `stats_sabermetrics` OPS section with its specific reference URL
is accepted, within the RAG context budget. The response adds:

1. Actual OBP/SLG component changes, their sum, and the published OPS change.
2. Whether the selected values actually show AVG falling while OPS rises.
3. The complete retrieved local explanation, with a separate document citation.

This is **extractive Hybrid composition**, not free-form LLM synthesis: tool evidence
and RAG are combined, but there is no second generation call. The existing policy
call still consumes model tokens; synthesis usage is zero. This design prevents a
generation model from swapping statistical values or inventing causal explanations.

The corpus's worked example is explicitly labelled as **not the player's statistics**.
It is never used to fill missing values. The system does not infer league ranking,
qualification, mechanics, injury effects, or future performance from these numbers.

## Partial answers and caching

| Condition                                            | Result                                                     |
| ---------------------------------------------------- | ---------------------------------------------------------- |
| Both season lines complete, supported comparison     | `answered`                                                 |
| Complete OPS comparison plus relevant passage        | `answered`, tool and document citations                    |
| Missing fields or one unavailable season             | `partial`; no fabricated values or deltas                  |
| Neither season has usable values / identity mismatch | `insufficient_evidence`                                    |
| OPS passage disabled/missing/over budget             | `partial`; statistics only, no unrelated document citation |
| Unsupported or unclear question                      | Explicit limitation or clarification, no data fetch        |

Complete comparison evidence uses the registry's **180-second, process-local cache**.
The key includes tool name, player ID, baseline season, and comparison season. Cache
hits preserve original season fetch times. Partial/failed comparisons are not cached,
allowing missing data to recover on the next request. Policy checks still run each time;
final answers and policy decisions are not cached. Separate workers do not share cache
state, and simultaneous misses are not consolidated. This does not change the game's
10-second scoring cache or frontend offline behavior.

Show timestamps, partial states, missing values, and citations in the UI. If the frontend
serves a saved answer offline, label it as an older snapshot rather than current data.
Render output as escaped text or sanitized Markdown, never raw HTML.

## Validation and release gates

December 3 validation: **348 targeted offline tests passed**, including **85 new
comparison tests**, using fake classifier responses, fake MLB transport, real tool
normalization and local corpus retrieval, with HTTP transports blocked. The suite also
covers existing game, corpus, policy, safety, provider, diagnostics, and API contracts.
Existing `datetime.utcnow()` deprecation warnings remain. These are not full-project
or live-model results.

Before release in an approved staging environment:

- Verify StatsAPI metadata/aggregate conventions with single-team, traded-player,
  no-appearance, missing-season, and current-season samples.
- Evaluate natural wording for supported questions, false premises, conflicting
  player/year references, mixed unsupported requests, and malicious inputs.
- Check that "Why did he improve?" does not become an unsupported causal story.
- Measure classifier errors, partial rates, latency, and policy-token cost under a cap.
- Wire season selection and the free-text/suggested-question input in the frontend.

Do not call model providers from the company laptop. No deployment setting changes,
new dependencies, migrations, or direct local model calls were needed to implement
or run the offline tests.
