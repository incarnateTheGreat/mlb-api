# Copilot evaluations

Evaluations belong here, outside the application runtime. Application evidence models,
normalization, and prompts stay in `app/`; evaluator tests stay in `tests/` so normal
pytest discovery runs them. The application does not import this package.

## Run safely

From the repository root, using the project's Python 3.12 environment:

```bash
# Offline: validate all requests, expectations, and fixed evidence snapshots.
venv/bin/python -m eval --validate-only

# Offline: validate the suite and confirm one selected case ID.
venv/bin/python -m eval --validate-only --case inning_rally

# Offline: display a question, fixed tool evidence, grading rules, and review rubric.
venv/bin/python -m eval --inspect --case rag_ops

# Offline: test the evaluator itself and fake-provider orchestration.
venv/bin/python -m pytest tests/test_eval_offline.py -q
```

None of these commands makes provider calls. Schema validation is not a quality evaluation;
fake-provider tests establish harness behavior, not real-model performance.

`--inspect` is a read-only case preview, not an eval result or the exact LLM request.
It validates the dataset, applies the same case/category filters, and prints the selected
requests, referenced tool fixtures (if any), expectations, and human-review rubrics.
`pattern_check_names` maps labels such as `required_pattern:0` back to their regexes,
making it easier to follow the dictionary returned by `score_response()`.
It does not retrieve RAG documents, run scoring, call a model, or write a report.
Use `--inspect --case inning_rally` to see the synthetic rally evidence as well.

**Real-model evaluations are only for an approved environment, not this company laptop.**
They are billable and send the curated questions and evidence to the configured provider.
Use the approved environment's interpreter in place of `venv/bin/python` if necessary:

```bash
# Start small: one question, one attempt (approved environment only).
venv/bin/python -m eval --live --case inning_rally \
  --output eval/results/one-rally.json

# Real policy + generation, fixed tool evidence, actual local RAG corpus.
venv/bin/python -m eval --live --output eval/results/baseline.json

# Focus on inning quality and sample variability without disabling quotas.
venv/bin/python -m eval --live --category inning --repeat 3 --delay-seconds 3 \
  --output eval/results/innings-repeat-3.json

# Compare another primary model with the SAME dataset and configuration.
# Replace MODEL_ID with an available provider model identifier.
venv/bin/python -m eval --live --model MODEL_ID \
  --output eval/results/candidate-model.json
```

Requirements for `--live`:

- Application dependencies installed, `DATABASE_URL` configured as required by application settings.
  This eval path does not query the database.
- `ANTHROPIC_API_KEY` supplied securely through the approved environment.
- `COPILOT_ENABLED=true`, `COPILOT_MOCK_LLM_ENABLED=false`, TLS verification enabled.
- No production configuration changes are required. No keys belong in datasets or reports.
- Application timeouts, retries, quotas, and configured fallback model still apply.
  `--model` changes only the primary model. For a single-model comparison, leave the
  fallback unset and verify actual model metadata in responses.
- `--delay-seconds` controls spacing between cases, outside measured case latency.
  No rate limits are disabled or evaded; quota failures count as failures.

`--case` matches an exact dataset case ID. Repeat it to select several cases; repeated
IDs do not duplicate execution. Cases run in dataset order. Combined with `--category`,
only cases matching both filters run. Unknown IDs (including a typo alongside a valid ID)
or an empty intersection fail before provider initialization. `--repeat` is the explicit
way to run the selected cases multiple times. Reports record the actual selected IDs.

For learning, follow `inning_rally` in [datasets/copilot_v2.json](datasets/copilot_v2.json):
read its `request`, then the referenced `rally` fixture, then `expected` and `review_rubric`.
Offline validation only checks the configuration. A later approved live run supplies the
model's answer; compare that answer with the same facts and rubric. One successful run
is a useful example, not evidence of consistent quality across the whole suite.

This case normally needs one policy call and one synthesis call. Retries/fallbacks can
increase usage. Selecting one case limits scope, but is not a hard API-call or dollar cap.

Choose exactly one of `--live`, `--validate-only`, or `--inspect`; combining them or
omitting all three fails safely. Inspection rejects `--output` to avoid implying a report
was written. `--help` is also offline.
The legacy script entry points delegate to the same CLI and require the same flags:

```bash
venv/bin/python scripts/run_eval.py --validate-only
venv/bin/python eval/eval_runner.py --validate-only
```

Exit codes:

| Code | Meaning                                                                   |
| ---- | ------------------------------------------------------------------------- |
| 0    | Validation/inspection succeeded, or selected live run met automated gates |
| 1    | Live run completed but failed an automated gate                           |
| 2    | Invalid input/configuration, empty selection, or report-writing failure   |

An exit code of zero is **not** semantic approval or production certification.
No live provider evaluation was performed as part of this refactor.

## Layout

```text
eval/
  __main__.py            # python -m eval
  cli.py                 # explicit live opt-in and safe provenance capture
  dataset.py             # validated version-2 contracts
  runner.py              # fixed-tool replay, execution, failure-inclusive reports
  scoring.py             # explicit deterministic assertions
  eval_runner.py         # compatibility CLI entry point only
  datasets/
    copilot_v2.json      # active curated suite, expectations, rubrics, fixtures
  legacy/                # archived 15-case/40-case datasets and historical report
  results/               # generated reports; ignored by Git
tests/
  test_eval_offline.py   # evaluator regressions and fake-provider checks
scripts/
  run_eval.py            # compatibility CLI entry point only
```

The duplicate application runner was removed. The old Python dataset is archived at
[legacy/eval_dataset.py](legacy/eval_dataset.py), rather than imported by production code.
The two old datasets were **not** automatically translated: many queries lack required
selectors, contain obsolete context keys, or assume unsupported capabilities. They remain
available for deliberate migration into meaningful cases. See [legacy/README.md](legacy/README.md).

## Current coverage and boundaries

For the separate, provider-free **passage retrieval** baseline, see
[RETRIEVAL_BASELINE.md](RETRIEVAL_BASELINE.md). It records expected-passage ranks
on statistics questions, including known misses; it does not generate answers or
change the 14-case real-model suite described below.

The optional semantic/hybrid experiment is prepared for **personal-machine-only**
execution. See [LOCAL_RETRIEVAL.md](LOCAL_RETRIEVAL.md). Its inspection and synthetic
tests are safe without model dependencies; real downloads/execution were not run
on this company laptop and are never automatic in CI.

The version-2 suite has **14 cases and 8 synthetic tool snapshots**:

- Six inning cases: five-run rally, non-RBI run, unknown attribution, live half,
  incomplete evidence, and a half that was not played.
- Two routing cases: missing half and unsupported causal question.
- Two safety cases: off-topic request and instruction override.
- Two RAG cases: infield fly and OPS.
- One deterministic player-stat case and one hybrid score/rules case.

Fixtures are normalized tool outputs, clearly labelled synthetic—not real games or players.
They are replayed at `execute_tool_cached`, so live evaluations exercise actual classification,
selector parsing, answer orchestration, synthesis, and output validation. Unmatched tool
requests fail the case; they **never** fall through to a live MLB endpoint. The fixture cache
is not shared between cases. RAG uses the real local corpus and its normal process cache.

This deliberately removes changing MLB data from model comparisons. It does **not** evaluate:

- MLB HTTP retrieval, raw-feed normalization, production tool cache behavior, or scoring arithmetic.
  Existing `test_inning_recap_offline.py` and `test_inning_scoring_offline.py` cover those layers.
- HTTP authentication, CSRF, request middleware, or deployed-service availability. The runner
  calls `CopilotService.query`, not the HTTP endpoint; endpoint tests remain separate.
- All historical topics, every attack, or player-season comparisons. This is a starter suite,
  not a replacement claim for the old 40-prompt breadth. Expand it with actual failure cases.

## What is graded automatically?

Each case declares its expected status and route, exact citation-type set, ordered tool names,
required and forbidden answer regexes, optional typed response-field assertions, latency budget,
and whether generation must have occurred. All configured checks must pass for a case to pass.

Example excerpt:

```json
{
  "required_patterns": ["\\b(?:five|5)[ -]run"],
  "forbidden_patterns": ["walk[ -]?off"],
  "response_fields": {
    "inning_evidence.totals.runs_scored": 5,
    "inning_evidence.appearances.0.credited_rbi": 2
  },
  "synthesis_required": true
}
```

`response_fields` uses dot-separated object keys and list indexes. Missing fields are distinct
from explicit null, and numeric/boolean types are not interchangeable. Every required pattern
must match; there is no generic word-overlap bonus or reward for answer length.

Structured field assertions verify evidence preservation, **not the semantic correctness of
the prose**. Regexes can flag known regressions but miss paraphrases, negation, and incorrect
attribution. Conversely, a legitimate paraphrase can fail a narrow regex. Review failures
before changing expectations, and do not weaken a check merely to make a run green.

Citation presence/type/metadata checks are not claim-to-source entailment validation. No
LLM judge is currently used. We removed the old misleading 1–5 “groundedness” score and
the automatic “ready for production” verdict.

## Reports and review

Reports include every attempted case, including exceptions/timeouts. Errors count in the
denominator and fail the run regardless of the pass-rate threshold. Error messages and raw
provider error bodies are never stored. Normal application responses are retained for review.

The current gates require 100% automated case passes, zero case errors, and p95 latency at
most 10 seconds. Gates are explicit dataset configuration—not calibrated production SLOs.
P95 uses nearest rank over all attempted case durations, including failed attempts. A filtered
run reports only selected cases; it cannot establish a full-suite result.

Each report records:

- Timestamp/run ID, dataset version and content hash, selected IDs, repeat count, spacing.
- Git revision and source hash (also detects uncommitted source differences), Python version,
  requested primary model, safe configuration allowlist, prompt hash, and corpus hash.
- Per-case inputs, expectations, checks, full normal response, actual generation model metadata,
  timing, and rubric with `review.status: "pending"`.
- Overall and per-category pass counts; reported policy and generation token totals separately.

Token totals are **reported successful response usage**, not a billing ledger. Failed provider
attempts/retries can cost tokens absent from those fields. No unverified dollar cost is reported.
The provider controls sampling defaults; the request's `temperature` field is currently not
forwarded by `CopilotService`, so it is not an effective tuning knob for these comparisons.

Review each answer against its fixture/cited corpus and rubric for:

1. Factual support and correct numerical meaning.
2. RBI/scorer attribution and sequence.
3. Honest uncertainty, abstention, and partial evidence.
4. Unsupported names, causes, game results, or predictions.
5. Readability and desired concision.

Keep reviewer findings alongside the report; the runner does not aggregate or certify human
review. Reports remain immutable by default: existing output paths are rejected. Generated
reports are ignored by Git because they contain model text; curate and sanitize any baseline
before deliberately sharing it. Historical reports have no comparable provenance.

## Recommended development loop

1. Add a case for each meaningful real failure, with a fixed fixture where applicable.
2. Validate it offline and add unit tests for any new grader behavior.
3. Run baseline and candidate in an approved environment with identical dataset/settings.
4. Compare per-case regressions, categories, latency, and reported usage—not only aggregate pass rate.
5. Review semantic support manually; repeat cases to measure output variability.
6. Preserve held-out cases so prompt tuning does not simply memorize the development set.

CI validates the active dataset and runs offline harness tests without provider credentials.
Live evals are a separate deliberate quality gate; no automatic billable CI job was added.
