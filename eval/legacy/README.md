# Historical evaluation artifacts

Preserved unchanged during the December 2026 consolidation:

- [eval_dataset.py](eval_dataset.py): old 15-case Python dataset, formerly under `app/`.
- [evaluation_dataset.json](evaluation_dataset.json): old 40-prompt v1 dataset.
- [eval_results.json](eval_results.json): historical 15/15 report, formerly at repository root.

These are not current benchmarks. The old report does not establish model, code, prompt,
or execution provenance. Some old prompts use context fields rejected by today's request
contract or ask for unsupported capabilities. The old scorer confused citation presence with
groundedness, awarded correctness from generic word overlap, and skipped errored cases.

The consolidated runner intentionally rejects this legacy schema rather than silently
changing its meaning. Migrate useful cases individually into the version-2 suite with valid
selectors, explicit expectations, fixed evidence when relevant, and a semantic review rubric.
Historical milestone documents retain their original claims and commands; follow
[the current guide](../README.md) instead.
