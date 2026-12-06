# Statistics retrieval baseline — December 4, 2026

This measures **passage retrieval**, not generated answers. No provider, embedding
model, database connection, or model download is involved. The canonical answer
evaluation CLI remains unchanged.

## Reproduce

From the repository root, with application dependencies installed:

```bash
venv/bin/python -m eval.retrieval
venv/bin/python -m eval.retrieval --output eval/results/retrieval-new-run.json
venv/bin/python -m pytest tests/test_retrieval_eval_offline.py tests/test_corpus_quality.py -q
```

An output path is optional and must not exist. Generated reports are ignored by
Git. The baseline uses pinned settings, never deployment environment values:
top-k **4**, minimum cosine similarity **0.18**, section chunk soft target **700
characters**. These match current defaults. The production retriever is unchanged:
normalized term-frequency vectors, **not TF-IDF or neural embeddings**.

Exit codes: **0** means measurement completed, even with misses; **1** means one
or more query errors; **2** means invalid labels/configuration or report failure.
There is no tuned quality pass gate or production-readiness verdict.

## Dataset and grader

[datasets/retrieval_stats_v1.json](datasets/retrieval_stats_v1.json) contains 24
development questions: 20 supported and four unsupported. The supported labels
identify a statistics section, all required supporting text fragments, and its
citation URL suffix. They must match **the same passage**. Missing corpus labels
fail before queries run, rather than quietly becoming retrieval failures.

The labels are editorial expectations awaiting human review, not semantic proof.
They deliberately pin prose fragments; revise them with factual corpus edits.
Reports also retain actual chunk IDs and full returned passages for inspection.
These cases include author-developed examples and are **not held-out validation**.

- **Hit rate@4:** fraction of supported questions whose expected passage appears
  among the returned top four. Below-threshold passages are not returned.
- **MRR@4:** mean reciprocal rank of the first supporting passage, with zero for
  misses/errors. A first-place hit earns 1; second place earns 1/2.
- Unsupported questions are excluded from those two metrics and reported
  separately. Nonempty retrieval is not itself an unsupported answer.
- Per-query errors remain in the denominator and are stored by exception class
  only. No raw exception messages are recorded.

Reports record dataset, ingested corpus/citation, and retriever source hashes;
the actual settings; per-query ranks, scores, and elapsed times; and pending review.
Ingestion is timed separately. Query caches are cleared between questions so
cached hits do not distort the timings. Timings are local observations, not SLOs.

## Observed lexical result

| Category                           | Expected passage found | Hit rate@4 |      MRR@4 |
| ---------------------------------- | ---------------------: | ---------: | ---------: |
| Direct terminology                 |                  5 / 6 |      83.3% |     0.8333 |
| Distinctions / misleading premises |                  8 / 8 |       100% |     0.9375 |
| Paraphrases                        |                  4 / 6 |      66.7% |     0.5417 |
| **Supported total**                |            **17 / 20** |    **85%** | **0.7875** |

No query errors occurred. Misses are preserved, not marked as passing tests:

1. `babip_definition`: “What does BABIP measure?”
2. `woba_plain_language`: “Which stat accounts for walks and gives extra credit
   for more valuable hits?”
3. `fip_prediction`: “Can fielding independent pitching promise next year's
   earned run average?”

Three of four unsupported questions returned related passages: current OPS+
leader, exact 2026 wOBA coefficients, and next-month player BABIP. The unrelated
plumbing question returned none. Definitions cannot supply those missing facts;
answer-layer abstention and live-tool routing must still be tested separately.

The current tokenizer also drops punctuation, making isolated `OPS` and `OPS+`
queries identical vectors. Context can help rank passages, but moving the same
vectors into pgvector cannot repair that information loss. This is a future
retrieval experiment, not a tokenizer change made in this pass.

## Next experiment and decision gates

**December 5 preparation:** the comparison runner and synthetic tests are ready.
The user selected a **personal machine only** for model download/execution. Follow
[LOCAL_RETRIEVAL.md](LOCAL_RETRIEVAL.md) for candidate review, pinned download,
local execution, and interpreting the lexical/semantic/hybrid comparison. The
company laptop was used only for code preparation and offline tests.

Semantic and hybrid comparison is **not yet run**. Before running a local model:

1. Approve an environment, model license, pinned revision, download, and resource
   budget. Do not silently substitute a hosted embedding API.
2. Freeze corpus and labels, add human-written held-out questions, and compare
   lexical, semantic, and hybrid rankings on the same evidence. Keep acronym
   distinctions, citations, unsupported cases, latency, and per-case regressions.
3. Calibrate each method on development data; lexical cosine **0.18** is not a
   transferable threshold for neural embeddings.
4. Adopt pgvector only for demonstrated retrieval/operational benefit. A local
   exact vector comparison can precede persistence. Approximate indexes trade
   recall for speed and are a later measured decision, not an automatic upgrade.

The source inventory and rights/review gates are in
[../CORPUS_SOURCE_INVENTORY.md](../CORPUS_SOURCE_INVENTORY.md). No model quality,
legal approval, semantic entailment, or pgvector benefit is established by this run.
