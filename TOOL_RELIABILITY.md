# Copilot tool reliability

December 5, 2026 — bounded cleanup implemented and verified offline.

## Confirmed defects and fixes

Three regression tests failed before the changes:

1. A real tool wrapper caught an upstream timeout and returned a failure dictionary;
   the registry returned immediately instead of applying configured retries.
2. Cache copies were shallow. Clearing a response's nested scoring transitions
   changed later responses from the same cache entry.
3. Legacy tools included raw upstream exception text in their returned errors.

[app/services/tool_failures.py](app/services/tool_failures.py) now classifies failures
by exception type and HTTP status. [app/services/tools.py](app/services/tools.py)
uses that metadata for both returned failures and exceptions escaping a wrapper.
Cache reads and writes use deep copies.

## Retry contract

| Failure                                | Behavior                                                                       |
| -------------------------------------- | ------------------------------------------------------------------------------ |
| Python/HTTPX timeout                   | Retry within configured attempt count                                          |
| HTTPX network or remote-protocol error | Retry, except a recognized certificate-verification failure in its cause chain |
| HTTP 408, 429, 500, 502, 503, 504      | Retry subject to `Retry-After`                                                 |
| Other HTTP status errors               | Do not retry                                                                   |
| Invalid data or unclassified exception | Do not retry                                                                   |
| Successful partial evidence            | Preserve it; do not treat it as a transport failure                            |
| Cancellation during fetch or backoff   | Propagate cancellation; do not cache a result                                  |

- Attempts remain `copilot_tool_retries + 1`; backoff is deterministic exponential
  backoff, capped at five seconds, not jittered.
- A numeric or HTTP-date `Retry-After` is honored when its delay is at most five
  seconds. Wait for the greater of that delay and configured backoff. Excessive,
  nonfinite, or unparseable hints stop retries rather than causing an early retry.
- Failure responses contain generic text, an allowlisted `error_code`, the attempt
  number, and safe attempt/code history. Arbitrary failed payload data and raw
  exception messages are discarded at the registry boundary.
- Tool argument validation still precedes dispatch and cache lookup.
- Existing per-upstream timeouts and the orchestration deadline remain unchanged.
  No equal-duration outer tool timeout was added: it could race per-season timeout
  handling and discard a successful half of a two-season comparison.
- TLS verification is unchanged. There is no insecure retry path.

## Evidence and cache semantics

The 10-second scoring/inning cache and 180-second general cache keep their existing
TTLs and bounds. Cache hits retain the original fetch timestamp and retry history;
`cached=true` does not mean a fresh upstream fetch occurred.

A valid scoreboard with incomplete play data can still be cached briefly with its
explicit incompleteness. A caller cannot mutate that stored snapshot through a
returned nested dictionary or list. Failed results are not cached. Two-season
comparisons still preserve one-sided evidence and cache only complete comparisons;
their per-season unavailable results are not retried by this change.

## Validation and limits

[tests/test_tool_reliability_offline.py](tests/test_tool_reliability_offline.py)
contains **38 passing tests**, exercising real wrappers and the registry with fake
upstream clients and blocked external transports. Coverage includes typed/status
classification, attempt limits, server delay hints, cancellation during fetch and
backoff, error sanitization, nested cache isolation, and partial/provenance behavior.

The targeted regression run passed **627 tests**, with 243 existing
`datetime.utcnow()` deprecation warnings. Editor diagnostics and `git diff --check`
were clean. This is not a full-project test run, live transport test, or live-model
quality evaluation. No model calls, downloads, database changes, or deployment were
performed.

Not implemented in this cleanup: retry-configuration bounds, per-season retries,
concurrent cache-miss coalescing, changes to general game-summary freshness, new
missing-stat normalization, or broader operational metrics. Those need separate
evidence and scope; they are not implied by the passing regression suite.
