# Selected-appearance rule explanations: proposed first slice

December 5, 2026 — investigation/design only. No new selector, tool, intent,
endpoint, or runtime explanation has been enabled.

## Why an appearance, not an arbitrary play?

The existing [evidence models](app/models/game_evidence.py) identify plate appearances
with `at_bat_index`. The [normalizer](app/services/inning_recap.py) validates ordered,
contiguous feed entries and exposes bounded outcomes, completion, batter labels,
post-appearance scores/outs, and separately reconciled scoring information.

It does not establish a pitch-by-pitch sequence, legal catch of strike three,
pre-play base occupancy, or umpire reasoning. A display outcome is not a proof of
all conditions in a rule. The current recap synthesis also omits the appearance
index from its model payload; adding prose there is not a selected-play contract.

## Recommended minimum behavior

Offer **“Explain this recorded outcome”**, initially for a completed `strikeout`
or ordinary `walk`. Exclude compound outcomes and intentional walks from this first
allowlist until their separate behavior is specified. Use deterministic facts plus
a reviewed rule passage; a new generative synthesis step is unnecessary initially.

Render three clearly separated sections:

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

## Proposed identity and evidence contract

- Require strict positive `game_pk` and nonnegative integer `at_bat_index` selectors;
  reject booleans, strings, extra fields, and conflicting selected game context.
- If inning/half are supplied as cross-checks, require both and verify them against
  the exact entry. Never choose a nearby entry or guess “last play.” Missing or
  ambiguous user selection needs clarification before lookup.
- Resolve against one bounded, validated feed snapshot. Retain the allowlisted raw
  event code separately from the display label, plus identity, completion, and
  provenance. Do not parse `result.description` to fill missing facts.
- A future selected-appearance cache key must include the full selector. Keep
  original fetch/source provenance, short live-game freshness, and explicit missing
  fields; do not silently relabel a cached snapshot as current. Feed corrections
  require revalidation on refresh, not a promise that the index is an immutable ID.
- Invalid/duplicate/noncontiguous IDs, wrong games, mismatched inning/half, missing
  selections, incomplete appearances, or capped data that prevents resolution must
  not yield a completed-outcome explanation. Distinguish invalid input, needed
  clarification, and unavailable evidence rather than converting them to guesses.

## Rule evidence and exclusions

The existing [balls/strikes document](app/rag_corpus/rules_strikes_balls.md) has
relevant “Strikeouts and an uncaught third strike” and “Reading the count” sections.
Use explicit event-to-topic eligibility and verify the actual supporting passage;
a high lexical score or a related definition alone is insufficient. Cite the
current passage identity rather than hardcoding a content hash that can become stale.

If the required passage is missing or ineligible, retain only the recorded fact
and say the rule explanation is unavailable. Do not synthesize the missing rule.
Human factual, applicability, and source-rights review remain release gates.

Not supported by the first slice:

- “Why did the umpire call that?” or whether a call was correct.
- Whether a third strike was caught, whether first was occupied beforehand, or
  whether the batter was retired solely because `eventType` says `strikeout`.
- Infield-fly eligibility, catch/no-catch adjudication, force/tag/appeal mechanics,
  intent, or a runner's legal entitlement to advance.
- HBP-specific justification: the current balls/strikes passage does not supply
  the necessary rule coverage.
- A selected pitch, replay review, compound outcome, or unsupported event code.

Post-appearance `outs` cannot substitute for a verified pre-play state or individual
out mechanism. Do not infer these details from raw commentary or a model's knowledge.

## Implementation and acceptance order

1. Add a strict selector and bounded selected-appearance evidence builder with
   exact-match tests; preserve current score/inning/comparison behavior.
2. Add narrow event-to-rule eligibility and deterministic rendering with separate
   fact/rule citations and explicit missing-condition language.
3. Add explicit routing and frontend selection. Never silently change an existing
   inning-summary request into a rule explanation or widen policy capabilities.
4. Add offline fixtures for completed strikeouts (including safe-reaching cases),
   walks, incomplete/unknown/compound outcomes, missing/mismatched/duplicate IDs,
   corrections and cache provenance, absent/wrong passages, injected commentary,
   policy refusals, and cancellation. Assert both required text and forbidden claims.
5. Review the fact/rule distinction in the UI and approved staging; test any future
   model routing separately from deterministic evidence correctness.

This is the recommended next feature slice, not an implemented capability. It does
not depend on embeddings, pgvector, database migrations, or a new model-provider call.
