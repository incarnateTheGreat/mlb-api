# Local retrieval comparison — personal machine only

**December 5, 2026: code prepared; real embedding comparison NOT run.**
The user selected a **personal machine only** for model downloads and execution.
This company laptop may run inspection and synthetic tests, not a real embedding
model. Approval flags are explicit acknowledgements, not hardware enforcement.

## What this experiment answers

Can semantic or hybrid search find better supporting passages than the current
keyword search? All methods use the same corpus and expected-passage labels.
No answer-generation model, hosted embedding API, database, or pgvector is used.

The first candidate is
[sentence-transformers/all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2):
a compact English sentence-embedding model, used here with **384 dimensions**,
**256-token maximum**, CPU execution, no prompt prefix, and normalized embeddings.
It is a candidate, not a demonstrated winner or a baseball-specific model.

The model site/API returned HTTP 403 from the research reader. No access controls
were bypassed. **No commit revision or current model license was verified here.**
On the personal machine, review the model card/license and select its full commit
SHA. The downloader requires that SHA, verifies the returned revision and Apache-2.0
license metadata, and fails on any mismatch. Metadata checks do not replace reading
the license or establish rights to corpus material.

Budget disk/memory for the Python ML dependencies as well as the model weights;
the dependencies can be much larger than the model. No GPU is required by this
runner. Actual installation size, speed, and compatibility remain unmeasured.

## Safe inspection on this laptop

With the existing application environment:

```bash
venv/bin/python -m eval.retrieval_compare --inspect
venv/bin/python -m pytest tests/test_retrieval_compare_offline.py -q
```

Inspection validates the dataset labels and prints the plan without importing
Sentence Transformers, PyTorch, Transformers, or Hugging Face Hub. Tests use
synthetic one-hot vectors and fake model/downloader objects, with network access
blocked. Their results prove machinery behavior, **not semantic retrieval quality**.

The inspected snapshot has **24 questions and 49 passages**. Current settings are
top-k 4, hybrid candidate depth 20 per method, and RRF constant 60. Reinspect if
the corpus or labels change.

## Personal-machine steps

Run these only on the approved personal machine, from the repository root.
First transfer the intended code/corpus revision through your normal Git workflow.
Uncommitted and untracked files on this laptop are not included in a clone/pull.
No commit or push was performed by the assistant.

### 1. Install into a separate experiment environment

Create a fresh environment (do not reuse this name if it already contains work):

```bash
python3.12 -m venv .venv-retrieval
.venv-retrieval/bin/python -m pip install -r requirements.txt -r eval/requirements-embeddings.txt
.venv-retrieval/bin/python -m eval.retrieval_compare --inspect
```

[requirements-embeddings.txt](requirements-embeddings.txt) is optional and is NOT
part of production dependencies or CI installation. It pins the two direct
experiment dependencies, not the entire transitive environment. Reports record
key runtime versions; dependency installation and real-model integration still
need verification on this machine. No application API key or database URL is needed.

### 2. Review and download one pinned model revision

Review the model card, license, and [commit history](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/commits/main).
Replace `REVIEWED_MODEL_COMMIT_SHA` below with the actual lowercase 40-character
SHA. It is intentionally not filled with an invented or unverified revision.

```bash
.venv-retrieval/bin/python -m eval.local_embeddings \
  --approve-personal-machine-download \
  --revision REVIEWED_MODEL_COMMIT_SHA \
  --model-dir eval/models/minilm-reviewed
```

This is the explicit network step. It requests only the pinned safetensors weights,
required tokenizer/configuration files, model card, and license file if present.
No saved authentication token is supplied; TLS verification is never disabled.
It does not execute the model or send corpus text to a model provider.

The destination must be new. A manifest records revision/license metadata and file
hashes. Incomplete downloads leave an incomplete directory: inspect it and use a new
destination for a retry, rather than treating it as a ready model. Do not copy model
artifacts back to the work laptop. The default model directory is Git-ignored.

### 3. Run the local comparison

```bash
.venv-retrieval/bin/python -m eval.retrieval_compare \
  --run-local --approve-personal-machine-run \
  --model-dir eval/models/minilm-reviewed \
  --output eval/results/local-retrieval-first.json
```

The loader checks local hashes/module types, uses local files only, disables Hub
telemetry, and refuses remote model code and pickle-weight fallback. The run does
not download missing files. It checks token lengths **before inference** and fails
rather than silently truncating evidence or a question. Use a fresh process for
download versus execution; offline library controls are set before imports.

No output file may already exist. Generated reports and model files are ignored
by Git. Reports contain curated questions and local corpus passages, not credentials,
environment dumps, raw exceptions, or model-directory paths. Review before sharing.

### 4. Review the report before tuning

The report contains four rows representing three search approaches plus a control:

| Method              | Purpose                                                                  |
| ------------------- | ------------------------------------------------------------------------ |
| `lexical`           | Unchanged current behavior: term-frequency cosine, cutoff 0.18, top four |
| `lexical_rank_only` | Same lexical vectors, cutoff removed; isolates cutoff effects            |
| `semantic`          | Exact in-memory cosine over local embeddings; top four                   |
| `hybrid`            | Equal-weight reciprocal rank fusion of lexical and semantic candidates   |

Hybrid takes up to 20 candidates from each list. Its lexical candidates retain the
0.18 cutoff. Its semantic candidates have no cutoff by default. RRF adds
`1 / (60 + rank)` for each candidate's position in each list, rather than adding
incompatible lexical and semantic similarity scores. Duplicate passages are merged;
RRF and semantic ties use stable chunk IDs. All methods return at most four passages.

**Important:** with no semantic cutoff, nearest passages are returned even for
unsupported questions. This first experiment measures ranking, not readiness to
answer or reliable abstention. Compare against both lexical rows, inspect every
new regression, and do not declare a winner merely because more passages returned.

Check:

- Hit rate@4, MRR@4, category results, and individual ranks/citations.
- `changes_vs_lexical`: improvements, regressions, unchanged cases, and errors.
- The three known misses in [RETRIEVAL_BASELINE.md](RETRIEVAL_BASELINE.md).
- Unsupported questions: a definition cannot supply a current leader, missing
  seasonal coefficients, or next month's exact performance.
- Model revision/file hashes, dependency versions, dataset/corpus/source hashes.
- Model load and document embedding time separately from per-query time. Query
  time includes query embedding and exact search; hybrid also includes lexical
  retrieval. Local cold/warm CPU timings are not production latency guarantees.

Model errors are not silently replaced with lexical success. Per-query errors
stay in the denominator. Indexing/preflight failure aborts the comparison. Exit 0
means measurement completed, **not a quality gate**; 1 means query errors; 2 means
preflight, model setup/indexing, or report failure. Exception classes, not raw
messages, are printed. Consult the guidance below for common failures.

## Calibration and held-out questions

Current questions remain a **development set**, not held out. Before tuning or
claiming generalization, have a human write additional questions and label the
supporting section, all essential phrases, and citation URL. Keep unsupported
questions, abbreviations, and misleading premises. Do not let a model generate
the expected answer and call it independent ground truth.

The `--dataset` option accepts a separate file with the same schema as
[datasets/retrieval_stats_v1.json](datasets/retrieval_stats_v1.json). Freeze and review
that set before scoring. Reports conservatively retain `development_not_held_out`;
record any independent review separately rather than assuming a filename proves it.

An optional `--semantic-min-score` accepts a finite cosine cutoff from -1 to 1
for semantic candidates in both semantic and hybrid search. Calibrate on development
data only and rerun held-out questions once settings are fixed. **Do not transfer
the lexical 0.18 cutoff to embeddings.** The fused RRF score has no calibrated
answerability threshold. Production retrieval settings are untouched.

## Troubleshooting without weakening safeguards

- `ModuleNotFoundError`: install the optional dependencies in the personal experiment
  environment, not the work-laptop or deployed application environment.
- Download metadata/revision `ValueError`: check the reviewed SHA, current license,
  and required files; do not replace the SHA with `main` or bypass validation.
- HTTP/TLS errors: use normal trusted network/certificate configuration. Do not
  disable certificate verification, use someone else's credentials, or bypass 403s.
- `FileExistsError`: use a new model directory or report filename.
- Local `FileNotFoundError`/`ValueError`: verify the completed snapshot/manifest;
  do not silently fall back to a network model ID or remove hash/module checks.
- `InputTooLongError`: inspect passage/query token length on the personal machine.
  Review a larger-context model or deliberate corpus chunking change; do not silently
  drop text or raise this model's limit and label the run comparable.

No semantic/hybrid result or pgvector benefit is established yet. Review the real
comparison first; consider pgvector afterward for measured quality or persistence/
concurrency needs. Human corpus factual and rights reviews remain open.

## Preparation validation

**589 targeted offline tests passed**, including 39 new comparison/adapter tests;
243 existing `datetime.utcnow()` warnings remain. Inspection passed without model
dependencies. No ML packages or weights were installed here, and no real-model
installation, download, inference, or personal-machine integration was tested.
