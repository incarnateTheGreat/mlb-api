# Evidence-backed selected-appearance descriptions and rule explanations

Updated December 6, 2026 — **backend description slice implemented** in the
existing copilot endpoint. General rule explanations, pitch/out-mechanism details,
and frontend selection UI remain future work. Live readiness is not established.

## Implemented API

Send `POST /analysis/copilot/query` with the existing CSRF protection:

```json
{
  "query": "Describe this plate appearance",
  "mode": "auto",
  "context": { "game_pk": 824833, "at_bat_index": 51 }
}
```

Use the exact zero-based `at_bat_index` returned by the feed/inning evidence, not
the position in a filtered UI list. The example IDs are illustrative, not a live
feed certification. `game_id` is also accepted as the existing game alias.

- Both `auto` and `tool` modes support an explicit selection; `rag` and `hybrid`
  are rejected for this first description slice. Game ID is required. Indices must
  be nonnegative integers; booleans/strings and season/date filters are rejected.
- Existing policy classification runs first, using the new `selected_appearance`
  intent. Refusal, ambiguity, unsupported questions, and conflicting intents prevent
  lookup. An explicit description request without an index asks for a selection;
  the backend never extracts or substitutes an index from prose.
- The allowlisted `get_selected_appearance` tool fetches one feed, validates its
  game and bounded contiguous appearance identities, and resolves the exact index.
  Raw descriptions and pitch commentary are excluded. Scoring details reuse
  existing inning reconciliation. A truncated inning recap can still leave an
  exact recorded outcome usable, but does not supply scoring attribution.
- Responses include `appearance_evidence`, a tool citation scoped to game/index,
  and deterministic prose. The evidence retains the event code, inning/half,
  selected appearance, fetch time, and source timestamp when supplied. No RAG or
  generative synthesis runs for this view; the existing policy model call remains.
- Completed allowlisted outcomes return `answered` for this bounded description,
  not a claim that every play detail is known. Missing scoring details shorten the
  description; they never become zero RBI or an inferred cause. A live unfinished
  appearance returns `partial` with no completed outcome. Missing, invalid, unknown,
  or unresolved feed selections return `insufficient_evidence`.
- The full selector participates in the existing 10-second cache. Hits retain
  original fetch provenance; refresh can pick up feed corrections. Retry,
  cancellation, and deep-copy isolation use the existing registry behavior.

Implementation: [appearance evidence](app/services/appearance_evidence.py),
[answer orchestration](app/services/appearance_answers.py),
[contracts](app/models/game_evidence.py), and [tools](app/services/tools.py).

Frontend work remains: provide selection using the real appearance index, send it
with the game ID, clear it when changing views, and display citations, fetch time,
and partial/unavailable states. This backend workspace does not implement that UI.

## Readable descriptions and score impact — December 6

The same request now returns natural deterministic sentences rather than a
technical row dump. IDs and timestamps remain in `appearance_evidence` and the
citation instead of leading the answer. Clients should continue displaying fetch
time so a cached snapshot is not mistaken for a live update.

`appearance_evidence.score_impact` is an optional scoring transition containing
the selected index, inning/half, before/after away and home scores, runs added,
and `change`: `tying`, `go_ahead`, `lead_extended`, or `deficit_reduced`.
It comes from the existing scoreboard-reconciled scoring history, not the final
score alone or a model inference. The response boundary checks its identity,
scores, run delta, and change classification against the selected appearance.

For a synthetic fixture based on the reported Bregman appearance, the answer is:

> Alex Bregman hit a two-run home run in the bottom of the ninth. During this
> appearance, the home side tied the game at 2–2. The batter was credited with
> 2 RBI. Alex Bregman and Pete Crow-Armstrong scored on the home run. [1]

Safeguards and limits:

- A solo/two-/three-/four-run home-run label requires verified scoring movements,
  matching run/RBI counts, and every scoring runner credited to the home run.
  A score delta alone cannot supply that label.
- Score impact is a separate sentence about the appearance. A hit plus an error
  can change the lead without every run being attributable to the hit. Mixed
  scoring causes and non-RBI runs remain separate in the description.
- Missing/contradictory score history omits impact while retaining a usable
  recorded outcome. The existing scoring snapshot returns only its first 20
  scoring transitions: targets beyond that cap have no impact label. A null
  `score_impact` means unavailable or no scoring transition, not proof of no change.
- Being tied after a scoreless appearance does not make that appearance a tying
  event. A lead change alone does not establish a walk-off or the eventual winner;
  the additional final-game checks below are required.
- The generic umpire warning is removed. Strikeouts retain their specific
  retirement/pitch limitations; out outcomes retain an out-mechanism limitation;
  unverified scoring attribution retains its own warning. A verified home run
  does not get an unrelated out-mechanism warning.
- The request body, citation contract, cache TTL, and policy gate are unchanged.
  No additional model calls or retrieval are needed. General rule explanations
  and pitch-specific details are still not implemented.

Rendering templates live in
[app/services/appearance_rendering.py](app/services/appearance_rendering.py).
The fixture is constructed offline; it is not a downloaded full history of the
reported game and does not independently verify its eventual result.

## Verified walk-off endings — December 6

Descriptions now identify game-ending wins when the selected appearance is a
verified walk-off. For a synthetic fixture based on the reported Durbin single:

> Caleb Durbin hit a walk-off single in the bottom of the 13th. The home side
> won 12–11. The batter was credited with 1 RBI. Nick Sogard scored on the single. [1]

The scorer and batter remain distinct: this does not say Durbin scored the run.
The request body and endpoint are unchanged. A new optional
`appearance_evidence.walk_off` object retains the checked final-game context:
game state/detail, last appearance index, scheduled innings, final inning/state,
final outs, and away/home final scores. Null means a walk-off is **not established**,
not a definitive statement that the event was not a walk-off.

The same feed must establish all of the following:

- Abstract and detailed game states both equal `Final`. If present, coded state
  and status code must equal `F`. `Game Over`, incomplete, suspended, forfeited,
  and exceptional/early-completion labels are deliberately not accepted.
- The selected completed appearance is the last entry in the validated, bounded
  play list, not just the last scoring transition.
- Its bottom-half inning equals the final linescore inning and is at or beyond
  the explicitly supplied `scheduledInnings`. There is no nine-inning default;
  scheduled seven-inning games are supported when the field establishes that length.
- A validated go-ahead transition changes a tied or trailing home score into a
  home lead. Its post-appearance scores match both the appearance and final scoreboard.
- Final linescore state is `Bottom` or `End`, and final outs are below three and
  match the selected appearance's outs. A supplied top-half flag must be false.

The normalized context is checked again against the appearance and transition at
the tool-response boundary. Missing or contradictory final-game evidence preserves
the earlier, more limited description instead of guessing a winner. The existing
scoring-transition cap also applies: no available transition means no walk-off claim.

**Win evidence is separate from hit attribution.** “Walk-off single” (or another
hit) additionally requires verified scoring attribution, matching run/RBI counts,
and every scoring runner credited to that hit. If an error, wild pitch, or other
cause supplies the winning run, the description instead says the home side won on
a walk-off during the appearance and retains the separate recorded outcome and
available scoring causes. This does not implement retrospective “game-winning hit”
labels for earlier go-ahead plays that stood up through later innings.

Implementation: [app/services/appearance_walk_off.py](app/services/appearance_walk_off.py).
Cache hits retain their original finality evidence; confirmation or corrections
take effect on refresh, not by relabeling a cached live snapshot. No new upstream
or model requests are introduced. The user-provided appearance response did not
contain all these final-game fields, so the reported deployed example still needs
retesting after deployment; the full feed was not fetched during implementation.

## Why an appearance, not an arbitrary play?

The existing [evidence models](app/models/game_evidence.py) identify plate appearances
with `at_bat_index`. The [normalizer](app/services/inning_recap.py) validates ordered,
contiguous feed entries and exposes bounded outcomes, completion, batter labels,
post-appearance scores/outs, and separately reconciled scoring information.

Neither the recap nor the new selected-appearance description establishes a
pitch-by-pitch sequence, legal catch of strike three,
pre-play base occupancy, or umpire reasoning. A display outcome is not a proof of
all conditions in a rule. The current recap synthesis also omits the appearance
index from its model payload; adding prose there is not a selected-play contract.

## Goal: describe this appearance using verified evidence

The goal is more than displaying “out” or attaching a generic rule definition.
Describe what the selected feed entry establishes, adding detail only when its
supporting structured evidence has been validated. “Verified” here means checked
against the feed and internal consistency requirements, not independently verified
against video or an umpire's judgment. Feed corrections can change the account.

| Description                                             | Required evidence                                                                                                  | Current readiness                                                               |
| ------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------- |
| “The feed records a single.”                            | Completed appearance and allowlisted `result.eventType`                                                            | Already normalized for inning recaps                                            |
| “The feed records a grounded-into-double-play outcome.” | That exact recorded event code, not a generic out label                                                            | Already normalized; does not identify which runners were retired or how         |
| “The batter singled and was credited with two RBI.”     | Recorded single, reconciled score changes and scoring movements, and verified `credited_rbi = 2`                   | Already available when inning scoring reconciliation succeeds                   |
| “The batter struck out swinging.”                       | Strikeout outcome plus a validated, linked terminal pitch event establishing a swing and miss                      | Additional normalization and tests required; retirement is a separate claim     |
| “The batter was retired at first.”                      | Explicit out movement tied to the batter's identity and selected event, consistent with the recorded outs          | Additional normalization and tests required; do not infer from a strikeout code |
| “The runner was tagged out at second.”                  | Identified runner, explicit out/base evidence, and structured evidence distinguishing a tag from a force or appeal | Not established by the current normalized evidence                              |

These are conditional examples, not promises that every feed supplies all the
necessary fields. Missing detail must shorten the description or produce an
explicit limit, never invite a model to fill in a plausible account. Do not call a
recorded result an explanation of the physical mechanism unless that mechanism is
also supported.

Existing [inning scoring reconciliation](app/services/inning_scoring.py) separates
score changes from RBI and verifies scoring runner identities, movements, and
event attribution. Reuse those checks where applicable. A two-run score change
alone does not establish a two-RBI hit: an error or wild pitch can also contribute.
Likewise, a double-play outcome does not identify the two retired players, and a
strikeout does not automatically mean the batter was retired.

## Recommended minimum behavior

First offer **“Describe this plate appearance”** using an exact selection and the
existing allowlisted recorded outcomes. Add scoring/RBI details only when the
existing reconciliation succeeds. Compound outcomes can be reported as recorded
labels, but not expanded into an unsupported sequence of outs or runner movements.
Do not require RAG merely to describe a tool-backed fact.

Separately offer a general rule explanation, initially for a completed `strikeout`
or ordinary `walk`. Exclude compound outcomes and intentional walks from this first
rule allowlist until their separate behavior is specified. Use deterministic facts
plus a reviewed rule passage; a new generative synthesis step is unnecessary initially.

For the rule-explanation view, render three clearly separated sections:

1. **Recorded fact:** the selected feed entry records the outcome, identified by
   game, appearance, inning/half, and fetch time, with a tool citation.
2. **General rule:** a relevant corpus passage, with its own passage/source citation.
3. **Limit:** what the evidence does not establish about this particular appearance.

Illustrative strikeout wording:

> The feed records a strikeout for this appearance. In general, three strikes
> produce a strikeout, but a strikeout does not always retire the batter. This
> snapshot does not establish whether the third strike was legally caught or
> whether the batter reached first.

The second and third sentences must not be presented as a verified account of an
uncaught third strike on this play. For a walk, the general four-ball rule likewise
does not prove that four physical pitches were thrown or explain a particular ball
call.

## Identity and evidence contract

- Require strict positive `game_pk` and nonnegative integer `at_bat_index` selectors;
  reject booleans, strings, extra fields, and conflicting selected game context.
- Inning/half cross-check inputs are not implemented; they are rejected as extra
  fields. A future extension must require both and verify them against the exact
  entry. Never choose a nearby entry or guess “last play.” Missing or ambiguous
  user selection needs clarification before lookup.
- Resolve against one bounded, validated feed snapshot. Retain the allowlisted raw
  event code separately from the display label, plus identity, completion, and
  provenance. Do not parse `result.description` to fill missing facts.
- The selected-appearance cache key includes the full selector. Keep
  original fetch/source provenance, short live-game freshness, and explicit missing
  fields; do not silently relabel a cached snapshot as current. Feed corrections
  require revalidation on refresh, not a promise that the index is an immutable ID.
- Invalid/duplicate/noncontiguous IDs, wrong games, mismatched inning/half, missing
  selections, incomplete appearances, or capped data that prevents resolution must
  not yield a completed-outcome explanation. Distinguish invalid input, needed
  clarification, and unavailable evidence rather than converting them to guesses.

## Planned rule evidence and exclusions

The existing [balls/strikes document](app/rag_corpus/rules_strikes_balls.md) has
relevant “Strikeouts and an uncaught third strike” and “Reading the count” sections.
Use explicit event-to-topic eligibility and verify the actual supporting passage;
a high lexical score or a related definition alone is insufficient. Cite the
current passage identity rather than hardcoding a content hash that can become stale.

If the required passage is missing or ineligible, retain only the recorded fact
and say the rule explanation is unavailable. Do not synthesize the missing rule.
Human factual, applicability, and source-rights review remain release gates.

Not supported by the initial rule-explanation slice:

- “Why did the umpire call that?” or whether a call was correct.
- Whether a third strike was caught, whether first was occupied beforehand, or
  whether the batter was retired solely because `eventType` says `strikeout`.
- Infield-fly eligibility, catch/no-catch adjudication, force/tag/appeal mechanics,
  intent, or a runner's legal entitlement to advance.
- HBP-specific justification: the current balls/strikes passage does not supply
  the necessary rule coverage.
- A selected pitch, replay review, rule justification for a compound outcome, or
  an unsupported event code. A known compound outcome may still be described as
  the feed's recorded label in the description view.

Post-appearance `outs` cannot substitute for a verified pre-play state or individual
out mechanism. Do not infer these details from raw commentary or a model's knowledge.

## Implementation and acceptance order

Steps 1–2 and the backend routing portion of step 3 are implemented. The remaining
items describe follow-up work, not currently supported behavior.

1. Add a strict selector and bounded selected-appearance evidence builder with
   exact-match tests; preserve current score/inning/comparison behavior. Reuse
   existing outcome and scoring reconciliation rather than interpreting raw prose.
2. Add deterministic, cited descriptions of recorded outcomes and any reconciled
   scoring/RBI details. Test that missing evidence removes detail rather than
   changing a missing value to zero or inventing a cause.
3. Add explicit routing and frontend selection. Never silently change an existing
   inning-summary request into a different feature or widen policy capabilities.
4. Extend detail only after validating the relevant structured feed fields. Link
   pitch and runner events to the exact appearance, distinguish batter and other
   runner identities, and reconcile outs. Ambiguous, duplicate, contradictory, or
   unlinked events must not establish a specific out mechanism. Validate representative
   feed samples before claiming live compatibility; synthetic fixtures alone cannot.
5. Add narrow event-to-rule eligibility with separate fact/rule citations and
   explicit missing-condition language. General rules must not establish missing
   play-specific conditions.
6. Add offline fixtures for completed strikeouts (including safe-reaching cases),
   hits with verified RBI versus runs scored on errors, walks, incomplete/unknown/
   compound outcomes, missing/mismatched/duplicate IDs, ambiguous out movements,
   corrections and cache provenance, absent/wrong passages, injected commentary,
   policy refusals, and cancellation. Assert both required text and forbidden claims.
7. Review the fact/rule distinction in the UI and approved staging; test any future
   model routing separately from deterministic evidence correctness.

The description slice does not depend on embeddings, pgvector, database migrations,
or a new synthesis call. Offline tests use fake policy responses and blocked HTTP;
they do not establish live classifier accuracy or live-feed compatibility. These
remain approved-staging review gates before broad exposure.

## Offline validation — December 6

[tests/test_selected_appearance_offline.py](tests/test_selected_appearance_offline.py)
covers strict selectors (including index zero), allowlisted outcomes, unknown and
malformed feeds, completed versus in-progress states, scored runs versus RBI,
unsafe text exclusion, policy precedence, missing selectors, exact cache keys,
feed corrections, retries, cancellation, mismatched tool evidence, and the
CSRF-protected HTTP/OpenAPI contract.

The targeted regression suite passed **703 tests**, with 265 existing datetime
deprecation warnings. Editor diagnostics and `git diff --check` were clean. This
was not a full-project or live-model evaluation. No live provider requests, model
downloads, database migrations, or deployment were performed.

After the readable-description extension, **736 targeted offline tests passed**,
with 276 existing datetime deprecation warnings. The 33 new tests in
[tests/test_appearance_narrative_offline.py](tests/test_appearance_narrative_offline.py)
cover both batting sides, all four impact labels, solo/multi-run homers, mixed or
missing attribution, inconsistent histories, transition caps, malformed tool
transitions, scoreless tied-score appearances, and cached/refreshed corrections.
Diagnostics and whitespace checks were clean. No live provider requests were made.

After the walk-off extension, **791 targeted offline tests passed**, with 289
existing datetime deprecation warnings. The 55 new cases in
[tests/test_walk_off_offline.py](tests/test_walk_off_offline.py) cover regular/extra
and scheduled seven-inning endings, strict final metadata, nonfinal and exceptional
statuses, later plays, top-half wins, final ties, lead extensions, single-versus-error
attribution, home-run sizing, inconsistent tool evidence, and cache refresh before
final confirmation. Diagnostics and whitespace checks were clean. These are
synthetic fixtures, not live-feed or live-classifier certification.
