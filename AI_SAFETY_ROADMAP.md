# Baseball-only copilot: safeguards and evidence roadmap

Updated December 2, 2026. **Milestone 1 implemented; live readiness not established.**
This document supersedes production-readiness claims in the historical milestone notes.

## Current checkpoint — December 4, 2026

The milestone descriptions below retain historical context. Current priority is to finish
the offline eval tooling, then improve corpus quality/coverage; live model runs are deferred
until an approved environment is available. pgvector remains deferred.

- [x] Consolidate evaluation code under `eval/`, preserve legacy datasets, count failures,
      and support single-case selection and offline inspection. See [eval/README.md](eval/README.md).
      All **72 offline evaluator tests passed**; the 14-case dataset validates. This is
      harness verification, not a successful live-model quality evaluation.
- [ ] Run actual model baselines and semantic review in an approved environment (deferred).
- [x] Add half-inning narrative synthesis with backend-calculated totals and reconciled
      scoring attribution. See [GAME_QUESTIONS.md](GAME_QUESTIONS.md). Deployment prose
      quality still needs confirmation; no claim of semantic entailment verification.
- [x] Add source-backed OBP/SLG foundations to the existing statistics document, with
      precise citations, exclusions, an illustrative example, and 13 retrieval regressions.
      See [CORPUS_AUDIT.md](CORPUS_AUDIT.md).
- [ ] Continue corpus improvements: source-review lifecycle/provenance, remaining
      statistics and interpretation coverage, then additional rule/competition topics.
      Human factual and rights reviews remain open; source accessibility is not a license.
- [x] Inventory statistics references and add bounded wOBA, wRC+, OPS+, BABIP, and
      WAR-provider coverage. See [CORPUS_SOURCE_INVENTORY.md](CORPUS_SOURCE_INVENTORY.md).
- [x] Establish an offline expected-passage retrieval baseline: **17/20 supported
      questions retrieved at top four**, with known misses and four unsupported probes.
      See [eval/RETRIEVAL_BASELINE.md](eval/RETRIEVAL_BASELINE.md). This is development
      evidence, not held-out model-quality validation.
- [ ] Compare local semantic and hybrid retrieval after environment/model/download
      approval; preserve the lexical baseline and add human-written held-out questions.
      Decide on pgvector from measured benefits or operational needs, not corpus size.

No live provider calls, database changes, or paid evaluation infrastructure were added
in this checkpoint. Existing safeguards and retrieval thresholds remain unchanged.

## Goals and agreed order

### December 5 — personal-machine retrieval experiment prepared

- [x] Prepare optional exact semantic and hybrid RRF comparison, preserving the
      current lexical baseline and adding a threshold-free lexical control. See
      [eval/LOCAL_RETRIEVAL.md](eval/LOCAL_RETRIEVAL.md).
- [x] Validate inspection, approval gates, local snapshot loading controls, rank
      metrics, and failure accounting with synthetic vectors. **589 targeted offline
      tests passed**; no model packages or weights were installed or executed here.
- [ ] On the approved **personal machine only**, review the candidate model license
      and immutable revision, install optional dependencies, download, and run. Real
      model integration remains unverified; human-written held-out questions and review
      are still required before tuning/generalization claims. No pgvector change yet.

### December 5 — reliability cleanup and selected-appearance investigation

Evaluation tooling and the focused corpus improvements are applied; the prepared
personal-machine retrieval experiment is deferred while application work continues.

- [x] Fix returned-failure retries, sanitize upstream errors, and isolate nested
      cached evidence from callers. **627 targeted offline tests passed**, including
      38 reliability tests. See [TOOL_RELIABILITY.md](TOOL_RELIABILITY.md) for scope
      and remaining work; no live-provider readiness claim.
- [x] Inspect selected-appearance evidence and document a narrow fact/general-rule
      design. See [SELECTED_PLAY_RULES.md](SELECTED_PLAY_RULES.md).
- [ ] Implement that selected-appearance slice with explicit identity, relevant
      passage citations, and missing-condition limits. No new rule-explanation
      runtime behavior is enabled by the investigation.

### December 6 — selected-appearance descriptions implemented

- [x] Add strict game/index selection, an allowlisted short-cached tool, policy-gated
      routing, typed evidence, and deterministic feed-cited descriptions through the
      existing copilot endpoint. Include scoring/RBI details only when existing
      reconciliation succeeds. See [SELECTED_PLAY_RULES.md](SELECTED_PLAY_RULES.md).
- [x] Verify the description slice and existing regression suites offline:
      **703 tests passed**; existing datetime deprecation warnings remain.
- [x] Add readable deterministic templates, validated before/after score impact,
      and outcome-specific caveats. Home-run sizing requires reconciled attribution,
      not just score changes. **736 targeted offline tests passed**; no additional
      synthesis calls. IDs/fetch timestamps remain in the structured evidence.
- [x] Identify verified walk-off endings using explicit final-game status,
      scheduled innings, last-appearance identity, outs, and reconciled final scores.
      Keep winning-run evidence separate from hit attribution. **791 targeted
      offline tests passed**; reported deployed examples still need retesting with
      the additional final-game checks. No live requests were made for this extension.
- [ ] Add frontend selection and approved-staging checks of real feed compatibility
      and classifier routing. No live provider calls were made during implementation.
- [ ] Add specific pitch/out-mechanism details only after structured evidence is
      verified; add separate reviewed general-rule passages later. Neither is
      implied by the completed recorded-outcome description slice.

### Agreed order

1. Protect the backend and prefer abstention over unsupported answers.
2. Audit and improve the existing eight corpus documents before adding volume.
3. Expand reviewed coverage of rules, statistics meanings, interpretation, and competition structure.
4. Integrate pgvector in existing Neon PostgreSQL and benchmark against the lexical baseline.

No corpus content, database schema, or production configuration was changed in milestone 1.

## Milestone 1 — implemented

- Strict request contract: trimmed question of 1–2,000 characters, allowed modes,
  session label of at most 128 characters, explicit typed context, no extra fields.
- Context IDs are positive integers (not booleans or coerced strings). Conflicting
  selectors/aliases and invalid or reversed dates are rejected. Schedule ranges
  span at most 366 days. Missing selectors/dates trigger clarification, not invented dates.
- Analysis POST bodies are limited to 16 KiB, both declared and actually streamed,
  before JSON parsing. Total body-read deadline is 5 seconds. CSRF remains enabled.
- Atomic identity and aggregate minute/hour quotas, bounded identity storage, and
  fail-fast concurrency limit. All checks precede any paid policy classification.
- Shared service-level gate for HTTP, traces, and direct service callers. Body
  `session_id` is metadata, never quota identity. HTTP uses the ASGI client address;
  direct callers without an identity share the anonymous bucket.
- Bounded baseball-only policy classification returns allow/refuse/clarify. Invalid,
  truncated, timed-out, or unavailable classifier output fails closed with HTTP 503.
  The classifier has no tools and cannot grant capabilities. Refused requests execute
  no data tools, retrieval, or answer generation. Policy classification itself costs tokens.
- Only three fixed read-only MLB tools are dispatchable. Their arguments are
  revalidated at the registry, including before cache hits.
- Async Anthropic calls, coordinated retry limits (SDK retries disabled), monotonic
  total/model/policy deadlines, asynchronous backoff, and client cleanup. Cleanup
  has a separate maximum 1-second allowance after execution/cancellation.
- TLS verification stays on. Use the OS trust store by default; an explicit
  `ANTHROPIC_CA_BUNDLE_PATH` or `SSL_CERT_FILE` selects a CA bundle. No insecure fallback.
- Trusted system instructions are separate from JSON question/evidence data.
- Retrieval supplies full passages separately from display snippets. Whole passages
  must fit a bounded character budget; no partial passage silently loses conditions.
- Structured answer claims must cite supplied evidence IDs. Empty/contradictory
  answers, unknown citations, HTML/HTTP links, and novel numeric literals are rejected.
- Only cited sources are returned. The server assigns citation numbers.
- No evidence means no synthesis. Failed tools are not evidence. Missing stats/scores
  are not fabricated as zero. Pitching summaries use ERA/SO/IP, not batting fields.
- Explicit synthesis fallback retains only actual tool citations, never unused documents.
- Generated answers are at most medium confidence; partial hybrid evidence is low.
  These labels describe evidence sufficiency, not a probability of correctness.
- Provider/tool exceptions and validation inputs are not echoed. Policy failure logs
  record allowlisted stage/response metadata and exception types, not raw questions,
  provider responses, credentials, exception messages, or tracebacks.

### Current flow

```mermaid
flowchart TD
    A[Analysis POST request] --> B[Body byte limit and read deadline]
    B --> C[CSRF and strict request validation]
    C --> D[Identity and aggregate quotas; concurrency slot]
    D --> E[Bounded baseball-only policy classifier]
    E -->|refuse or clarify| F[Fixed safe response; no evidence access]
    E -->|unavailable or invalid| G[503; no evidence access]
    E -->|allow| H{Requested or inferred mode}
    H -->|tool| I[Validated read-only MLB tool]
    H -->|rag| J[Retrieve full approved-source passages]
    H -->|hybrid| K[MLB tool then document retrieval]
    I --> L[Deterministic summary or clarification/abstention]
    J --> M{Evidence available?}
    K --> M
    M -->|no| N[Insufficient evidence; no synthesis]
    M -->|tool only| O[Partial deterministic tool answer]
    M -->|document evidence| P[Bounded async synthesis]
    P --> Q[Validate claim schema, evidence IDs and numeric literals]
    Q -->|valid| R[Cited answer or declared insufficient evidence]
    Q -->|invalid or unavailable| S[Tool-only fallback or abstention]
```

### API changes and migration

`POST /analysis/copilot/query` still accepts the same four modes. Context is now
typed; unknown fields, invalid modes, ambiguous selectors, and oversized questions
return 422. Positive numeric IDs must be JSON numbers. Remove unsupported fields
from clients rather than relying on silently ignored inputs.

Responses add:

- `status`: `answered`, `partial`, `insufficient_evidence`, `refused`,
  `clarification_required`, or `unavailable` (reserved for future response use).
- `reason`: machine-readable policy/evidence outcome, or null.
- `policy_tokens`: classifier input + output usage, separate from synthesis usage
  in `model_info`. Tool-only mode can have policy usage and zero synthesis usage.

Render the status/warnings, not only the answer text. Refusals/clarifications are
safe 200 responses. Invalid inputs return 422, body overflow 413, body timeout 408,
quota/concurrency rejection 429, and unavailable policy/provider/execution 503.
Errors use safe codes; schema errors deliberately do not echo user input.

`POST /analysis/custom` now returns **410** in every environment. It is not safe to
leave an unrestricted context/question path beside the guarded copilot. Migrate
callers to copilot with public MLB identifiers; do not send private custom context.

`POST /analysis/copilot/trace` is disabled by default (404). It can be enabled locally
with `COPILOT_TRACE_ENABLED=true`, but is always disabled when `RAILWAY_ENVIRONMENT`
is set, until developer authorization exists. Local traces use the same policy,
quota, and evidence path once, share its request ID, and report actual timings.
The old synthetic eight-step trace and per-chunk scoring response are retired.

`GET /analysis/health` reports configuration status only, not live provider health.

The `temperature` input remains for client compatibility but is not forwarded to
the policy or synthesis model. No claim is made that changing it affects output.

### Operational requirements

| Setting                                  | Default | Scope                                           |
| ---------------------------------------- | ------: | ----------------------------------------------- |
| `COPILOT_MAX_REQUEST_BYTES`              |   16384 | Analysis POST request body                      |
| `COPILOT_REQUEST_BODY_TIMEOUT_MS`        |    5000 | Total body read                                 |
| `COPILOT_MAX_TOTAL_LATENCY_MS`           |   30000 | Policy + tool + retrieval + synthesis execution |
| `COPILOT_POLICY_TIMEOUT_MS`              |    3000 | Classifier call                                 |
| `COPILOT_POLICY_MAX_TOKENS`              |     128 | Classifier output                               |
| `COPILOT_MODEL_TIMEOUT_MS`               |   12000 | Synthesis incl. retries/fallback                |
| `COPILOT_MAX_CONCURRENT_REQUESTS`        |       4 | Per process, no waiting queue                   |
| `COPILOT_RATE_LIMIT_REQUESTS_PER_MINUTE` |      30 | Per identity token bucket                       |
| `COPILOT_RATE_LIMIT_REQUESTS_PER_HOUR`   |     300 | Per identity token bucket                       |
| `COPILOT_GLOBAL_REQUESTS_PER_MINUTE`     |     120 | Aggregate per-process token bucket              |
| `COPILOT_GLOBAL_REQUESTS_PER_HOUR`       |    1200 | Aggregate per-process token bucket              |
| `RAG_MAX_CONTEXT_CHARS`                  |   12000 | Full retrieved passage budget                   |
| `COPILOT_TRACE_ENABLED`                  |   false | Local only                                      |

**These are process-local quotas, not deployment-wide limits.** Multiple workers or
replicas multiply them. Use a single worker initially and add a trusted shared
gateway/store before scaling. Process restarts reset buckets. A token bucket permits
bursts; these are not exact sliding-window counts. IP limits can group users behind NAT.

Configure the ASGI server's proxy trust allowlist to match only the actual ingress;
never trust arbitrary forwarded headers. The application does not parse those headers.
CSRF tokens and caller-chosen session IDs are not authenticated identities. Add real
authorization before exposing traces or any non-public capabilities.

Even tool-only queries now require a working policy provider and API key. Mock
synthesis does **not** disable classification: offline tests inject a fake provider.
Mock synthesis reports zero actual synthesis tokens and simulated output; it is
rejected entirely on Railway. Existing demo/evaluation scripts are not proof of
live safety or accuracy and may need updated expectations for these contracts.

Specialized game-summary/scouting/matchup routes were not migrated in this milestone.
They still require a separate resource-control/provider consistency review before
claiming all AI traffic is guarded by these copilot controls.

### Diagnosing policy failures on Railway

Search **Deploy Logs** for `Copilot policy unavailable` or `copilot_policy_failure`.
The warning contains a single-line `diagnostics` JSON object, even with the existing
plain-text log formatter. HTTP access logs alone cannot identify the cause.

| `stage`                 | Meaning / next investigation                                                                                                                                 |
| ----------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `client_initialization` | Missing API key, rejected TLS configuration, CA setup, or client construction. An allowlisted `configuration_error` identifies known configuration failures. |
| `request_serialization` | Building the outbound policy payload failed locally.                                                                                                         |
| `provider_request`      | Provider call, network, timeout, or SDK response decoding failed. `provider_status` and `provider_request_id` are included when available on HTTP errors.    |
| `text_extraction`       | Inspecting/extracting message text failed; `stop_reason=max_tokens` indicates truncated output.                                                              |
| `usage_extraction`      | Provider usage metadata could not be read.                                                                                                                   |
| `policy_json_parsing`   | Text was extracted, but the decision could not be decoded or validated.                                                                                      |

Each failure includes the app-generated `request_id`, configured `model`, elapsed time,
policy timeout/token budget, and exception class. The app ID is **not** Railway's edge
request ID and is not currently returned in error responses. Once a message is available,
logs include allowlisted stop reason/block types and block count. Once text is extracted,
they include character count and a shape label (`empty`, `markdown_fence`, `object_like`,
`array_like`, or `other`). These labels describe syntax only; they do not prove valid JSON.
JSON failures include numeric line/column/position; validation failures include only
allowlisted error types/counts. Unknown metadata is replaced rather than echoed.

For example, `JSONDecodeError` at `provider_request` points to SDK/provider response
decoding; the same exception at `policy_json_parsing` points to classifier text.
The December 2 deployment diagnostic identified `policy_json_parsing` with
`response_shape=markdown_fence` and `stop_reason=end_turn`: a completed provider
message was rejected during local parsing. The parser now tolerates one complete
`json` or unlabelled Markdown code fence around the JSON object. Surrounding prose,
multiple blocks, malformed JSON, and invalid decisions still fail closed. JSON error
positions for normalized fenced output refer to the inner text, while response length
and shape describe the original output. No arbitrary prose-to-JSON extraction is used.
Use the provider request ID for provider support when available. Do not enable raw
HTTP/SDK debug logging, dump exception bodies, disable TLS, or bypass the policy gate.
The public response remains HTTP 503 with `policy_unavailable`, and failures still
prevent tools, retrieval, and synthesis. These diagnostics do not themselves fix
the deployed decoding failure; retest after deploying and inspect the new stage.

### Diagnosing synthesis failures on Railway

Keep `COPILOT_MOCK_LLM_ENABLED=false`. The mock-synthesis shortcut skips output parsing
and evidence validation; it cannot diagnose production synthesis failures. Do not enable
the local trace endpoint in production or HTTP/SDK debug logging to inspect raw output.

Search Deploy Logs for `Copilot synthesis rejected` / `copilot_synthesis_failure`, then
match `diagnostics.request_id` to the request ID in the API response. Failure logs include
the model, attempt (one-based per model), timeout/token limits, elapsed time, and available
provider request ID/stop reason/block metadata. `document_sources` lists only approved
corpus source IDs, accompanied by evidence count/character totals; no passages are logged.

| Stage                                             | What it identifies                                                                             |
| ------------------------------------------------- | ---------------------------------------------------------------------------------------------- |
| `request_serialization` / `client_initialization` | Local payload/client setup failure.                                                            |
| `provider_request`                                | Network, provider HTTP error, or SDK decoding failure.                                         |
| `retry_backoff` / `provider_exhausted`            | Retry delay or all attempts exhausted; `last_provider_error` retains safe last-error metadata. |
| `response_metadata` / `usage_extraction`          | Unexpected response metadata.                                                                  |
| `text_extraction`                                 | Truncated or unusable text; inspect `stop_reason`.                                             |
| `synthesis_json_validation`                       | JSON syntax or answer schema failure; inspect `response_shape` and `validation_error_types`.   |
| `status_validation`                               | `missing_claims` or `contradictory_status`.                                                    |
| `citation_validation`                             | `unknown_citation`; the actual model-supplied ID is not logged.                                |
| `claim_validation`                                | `non_plain_text_claim` or `unsupported_numeric_literal`, with zero-based `claim_index`.        |

For example, `response_shape=markdown_fence` plus `validation_error_types=["json_invalid"]`
at `synthesis_json_validation` confirms formatting rejection. An `object_like` shape alone
does not prove valid JSON. Validation errors contain only types/counts, never Pydantic
input values, field names, messages, or tracebacks. Raw answers, prompts, tool inputs,
and credentials are never dumped. No raw-data logging switch is provided.

These diagnostics do not relax synthesis validation or change fallback behavior. A model's
valid `insufficient_evidence` response is not a failure and does not emit this warning.

The December 2 synthesis log confirmed the Infield Fly document reached synthesis,
but Markdown-fenced output failed JSON parsing. Policy and synthesis now share the
same narrow envelope normalizer: one complete `json` or unlabelled code fence may be
removed before schema validation. No JSON repair or extraction from prose is performed.
Synthesis still forbids extra fields and enforces status, citation, and claim checks.
On failure, `json_envelope_unwrapped` indicates whether normalization removed a fence;
`response_shape` and character counts continue to describe the original output.

### Verification and limitations

Initial verification: **648 non-integration tests passed, 3 integration tests deselected**.
Tests cover schema/byte bounds, streaming deadlines, quota atomicity, session rotation,
endpoint parity/CSRF, policy refusal/outage, timeouts/cancellation, TLS client setup,
tool argument revalidation, missing evidence, partial failure, full passages, output
schema/citation validation, and unsupported numeric literals. Provider calls are faked;
real SDK construction is tested without network requests. Existing deprecation warnings remain.

Do not treat this as proof of hallucination elimination or jailbreak resistance:

- The model classifier may allow or refuse incorrectly. Mocked decisions only test
  enforcement, not classification accuracy. A bounded live adversarial evaluation is pending.
- A valid citation ID does not prove that the passage supports the claim.
- Numeric-literal checks are conservative: they prevent new digit sequences, but do
  not verify statistic associations, spelled-out numbers, arithmetic, causation, or rankings.
- Delimited/JSON evidence is not a security sandbox. Retrieved instructions may still
  influence model output; the backend capability boundary must remain independent.
- Similarity is relevance, not factual truth. Corpus corrective passes are documented
  in [CORPUS_AUDIT.md](CORPUS_AUDIT.md); human factual/rights reviews remain pending.
- Full passage budgeting is currently character-based, not tokenizer-based. Retrieval
  remains small, synchronous, in-memory lexical search (no vector DB yet).
- Tool evidence remains a concise bounded fact summary, not the complete structured
  StatsAPI payload. Richer schema-validated statistical evidence is a follow-on.
- Render output as escaped text or sanitized Markdown in the frontend. The small
  output checks do not replace frontend sanitization.

## Next milestone — existing corpus quality

**In progress (December 2):** corrective passes now cover all eight documents, including
2026 rulebook verification of DH, foul-bunt, Infield Fly, and batting-title details;
four scoped Hall of Fame-sourced records; reference metadata fixes; paragraph/section
chunking; and 31 question-to-passage regression cases. See [CORPUS_AUDIT.md](CORPUS_AUDIT.md).
The full milestone is not complete; legal permission and live semantic quality are
not established by the automated checks.

- [ ] Audit all eight documents against authoritative permitted sources.
- [x] Correct identified factual errors (including strikes vs. strikeouts in FIP).
- [ ] Add definitions, conditions, exceptions, and carefully labelled examples.
- [ ] Record sources, attribution/usage permissions, review date, content version/hash,
      and effective seasons. Exclude unreviewed and superseded material.
- [x] Introduce meaningful section-based chunking and stable chunk identifiers.
- [ ] Add question-to-source cases: answerable, paraphrased, ambiguous, unsupported,
      misleading-premise, and season-dependent questions.
- [ ] Verify factual support and abstention rather than only citation presence.

## Contextual inputs — game scoring and player comparisons

**Started (December 3):** the auto-mode game-page backend now routes free-text
questions to a bounded, deterministic score/scoring-progression tool after policy
classification. It includes typed snapshot evidence, score-delta checks, short
caching, timestamps, and explicit unsupported/partial outcomes. See
[GAME_QUESTIONS.md](GAME_QUESTIONS.md) for the contract, limits, and staging gate.

- [x] Add the first game-scoring backend and offline regression coverage.
- [ ] Integrate the game-page question input and suggested questions in the frontend.
- [ ] Evaluate live classifier routing and feed compatibility in an approved environment.
- [x] Add one-hitter/two-season backend comparisons with typed stats and calculated differences.
- [ ] Wire the player comparison input and validate real provider/API behavior in staging.
- [ ] Add selected-play rule explanations only with sufficient play and corpus evidence.

The comparison backend now supports extractive Hybrid OPS explanations: deterministic
statistics and arithmetic plus the retrieved local OPS passage, with separate citations
and no free-form numerical generation. See [PLAYER_COMPARISONS.md](PLAYER_COMPARISONS.md)
for scope, caching, the contract, and live-validation gates. The targeted offline suite
now passes 348 tests, including 85 comparison cases.

This does not close the corpus review gates above. The game-scoring slice requires
no synthesis or RAG calls; comparison OPS explanations add RAG only where relevant.
Vector-database implementation remains deferred.

## Then — targeted corpus expansion

- [ ] **Rules:** balks, interference/obstruction, foul balls/tips, dropped third strikes,
      replay, pitch-clock rules, with conditions and effective dates.
- [ ] **Statistics meanings:** OBP, SLG, OPS, OPS+, wRC+, ERA, FIP, WHIP, and differences
      between WAR implementations, including formulas and limitations.
- [ ] **Interpretation:** small samples, uncertainty, park/era effects, platoon splits,
      correlation vs. causation, and limits of batter-pitcher comparisons/predictions.
- [ ] **Competition structure:** qualification, postseason formats, tiebreakers,
      roster rules, and season-specific changes.

Each addition needs source verification and passage-grounded tests before approval.
AI may draft but is not an authoritative source. Keep live scores/statistics/standings
in deterministic tools. Optimize demonstrated coverage, not document count.

## Then — pgvector on Neon

- [ ] Select an embedding model and budget; version model/dimensions.
- [ ] Add migrations for corpus source/chunk/embedding storage in the existing database.
- [ ] Separate read-only corpus retrieval credentials from ingestion writers and
      unrelated shared user/private tables. Do not give the model SQL access.
- [ ] Store full reviewed passages, provenance, source version, review state and vectors.
- [ ] Start with exact cosine search; add approximate HNSW indexing only when measured.
- [ ] Compare against the lexical baseline with support/abstention, recall, latency,
      embedding cost, and Neon compute-wake cost metrics.
- [ ] Calibrate new thresholds; do not reuse sparse-vector scores for dense embeddings.
- [ ] Consider lexical + vector rank fusion after baseline measurement.

## Remaining release gates

- [ ] Run opt-in live model policy and grounded-answer evaluations under a cost cap.
- [ ] Keep exceptions in evaluation denominators; separate mock and live reports.
- [ ] Add deployment-wide quotas, trusted identity configuration, and staging load tests.
- [ ] Validate claim-to-evidence support beyond ID/numeric presence and introduce
      deterministic checks for structured statistical claims.
- [ ] Review remaining AI routes, frontend safe rendering, source freshness and telemetry.
