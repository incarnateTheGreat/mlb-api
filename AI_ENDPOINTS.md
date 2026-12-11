# AI Endpoints

Which endpoints call the AI model (Anthropic), which ones search the reference
passages, what parameters they take, and what each call costs.

Last checked against the code: December 10, 2026.

## Quick summary

| Endpoint                                    | Calls the AI                                                    | Searches reference passages      | Saved copy (cache)                |
| ------------------------------------------- | --------------------------------------------------------------- | -------------------------------- | --------------------------------- |
| `POST /analysis/copilot/query`              | Yes, 1 or 2 calls per question                                  | Only in `rag` and `hybrid` modes | No                                |
| `POST /analysis/copilot/trace`              | Same as above (local only)                                      | Same as above                    | No                                |
| `GET /games/{game_id}/summary`              | Only for finished games with no saved copy                      | No                               | Yes, 30 days in the database      |
| `GET /players/{player_id}/scouting-report`  | Only when no saved report exists (or `regenerate` is honored)   | No                               | Yes, 30 days in the database      |
| `GET /matchups/{batter_id}/vs/{pitcher_id}` | Only when the numbers changed (unless `include_analysis=false`) | No                               | Write-up only, 24 hours in memory |
| `GET /games/{game_id}/preview/story`        | Only with `include_narrative=true`                              | No                               | Yes, 6 hours in memory            |
| `GET /analysis/health`                      | No                                                              | No                               | n/a                               |
| `GET /health/retrieval`                     | No                                                              | Yes (debug only)                 | n/a                               |
| `POST /analysis/custom`                     | No (retired, always returns 410)                                | No                               | n/a                               |

All other endpoints (schedules, standings, teams, players, search, notifications)
return MLB data only and never call the AI.

## Two different meanings of "hybrid"

| Name                                                   | Where it is set      | What it controls                                                                      |
| ------------------------------------------------------ | -------------------- | ------------------------------------------------------------------------------------- |
| `RAG_RETRIEVAL_MODE` = `lexical` / `shadow` / `hybrid` | Railway variable     | **How** reference passages are searched: word matching, or word matching plus meaning |
| `mode` = `auto` / `tool` / `rag` / `hybrid`            | Copilot request body | **What evidence** the copilot uses: live MLB data, reference passages, or both        |

---

## Copilot

### `POST /analysis/copilot/query`

Answers a baseball question using live MLB data, reference passages, or both.

**Security:** call `GET /auth/bootstrap` first. It sets a `csrf_token` cookie;
send the same value back in the `X-CSRF-Token` header. The app's `apiFetch()`
does this for you.

**Request body**

| Field         | Type                               | Default  | Notes                                                            |
| ------------- | ---------------------------------- | -------- | ---------------------------------------------------------------- |
| `query`       | string                             | required | 1-2000 characters                                                |
| `mode`        | `auto` / `tool` / `rag` / `hybrid` | `auto`   | See the table below                                              |
| `context`     | object                             | none     | Selects a game, team, or player (see below)                      |
| `max_tokens`  | integer                            | 1024     | 100-4096; the server also caps it at `COPILOT_MAX_TOKENS` (2048) |
| `temperature` | number                             | 0.7      | 0.0-1.0                                                          |
| `session_id`  | string                             | none     | Up to 128 characters; for logging only, not identity             |

**`context` fields** (all optional)

| Field                    | Notes                                                                                                       |
| ------------------------ | ----------------------------------------------------------------------------------------------------------- |
| `game_pk` or `game_id`   | Selects a game; both must match if both are sent                                                            |
| `at_bat_index`           | One plate appearance in the selected game; needs a game, and `mode` `auto` or `tool`                        |
| `team_id`                | Selects a team; use with `start_date` and `end_date` for a schedule                                         |
| `player_id`              | Selects a player; use with `season` for stats                                                               |
| `season`                 | 1900-2100                                                                                                   |
| `comparison_season`      | Compares a player's `season` with a later season; needs `player_id`, and `mode` `auto`, `hybrid`, or `tool` |
| `split_type`             | `season`, `hitting`, `pitching`, or `pitcher`                                                               |
| `start_date`, `end_date` | `YYYY-MM-DD`; at most 366 days apart                                                                        |

Only one of game, team, or player can be selected at a time.

**`mode` values**

| `mode`   | Live MLB data            | Reference passages       | AI writes the answer                  |
| -------- | ------------------------ | ------------------------ | ------------------------------------- |
| `tool`   | Yes                      | No                       | No; the answer is built from the data |
| `rag`    | No                       | Yes                      | Yes, if passages were found           |
| `hybrid` | Yes                      | Yes                      | Yes, if passages were found           |
| `auto`   | Picked from the question | Picked from the question | Depends on the path                   |

How `auto` picks:

- **A game is selected:** uses the game view (score, scoring changes, half-inning recaps, one plate appearance).
- **The question has a data word** ("live", "score", "stats", "game", "player", "today") **and an explanation word** ("rule", "history", "explain", "how", "why", "definition"): `hybrid`.
- **Explanation word only:** `rag`.
- **Anything else:** `tool`.

**When the AI is called**

1. **Safety check: every question, in every mode.** A short call (up to 128
   output tokens, `COPILOT_POLICY_MAX_TOKENS`) confirms the question is about
   baseball. If it is refused or unclear, the request stops here.
2. **Answer call: only when needed.**

| Situation                                     | Answer call?                              |
| --------------------------------------------- | ----------------------------------------- |
| `tool` mode                                   | No                                        |
| `rag` or `hybrid` mode, passages found        | Yes                                       |
| `rag` or `hybrid` mode, no passages found     | No; the copilot says it can't answer      |
| `hybrid` mode, MLB data found but no passages | No; returns the data answer               |
| Game view: score or scoring changes           | No                                        |
| Game view: half-inning recap                  | Yes                                       |
| Game view: one selected plate appearance      | No                                        |
| Player season comparison                      | No (may attach the OPS reference passage) |

So a question costs **1 call** (safety check only) or **2 calls** (safety check
plus answer). If the model fails, the app retries up to `COPILOT_MODEL_RETRIES`
(2) times and can try `COPILOT_FALLBACK_MODEL`, so a failing request can make
extra calls.

**Response fields worth knowing**

| Field                          | Meaning                                                                                |
| ------------------------------ | -------------------------------------------------------------------------------------- |
| `status`, `reason`             | `answered`, `partial`, `refused`, `clarification_required`, or `insufficient_evidence` |
| `query_mode`                   | The mode actually used (after `auto` picks one)                                        |
| `citations[]`                  | Sources used in the answer, matching `[1]`, `[2]` in the text                          |
| `citations[].chunk_id`         | Passage ID (reference citations only); matches `rag_chunk_embeddings.chunk_id` in Neon |
| `citations[].retrieval_method` | `lexical` or `hybrid`: how the passage was found                                       |
| `policy_tokens`                | Tokens used by the safety check                                                        |
| `model_info`                   | Tokens used by the answer call                                                         |
| `timing`                       | Time spent per stage, in milliseconds                                                  |

**Limits:** `COPILOT_RATE_LIMIT_REQUESTS_PER_MINUTE` (30) and `..._PER_HOUR`
(300) per client; `COPILOT_GLOBAL_REQUESTS_PER_MINUTE` (120) and
`..._PER_HOUR` (1200) across everyone; 30-second total time limit.

### `POST /analysis/copilot/trace`

Same request body and AI calls as `/analysis/copilot/query`, plus a
step-by-step timing breakdown. **Always returns 404 on Railway.** Works
locally only with `COPILOT_TRACE_ENABLED=true`.

---

## Other AI features

These call the AI but never search the reference passages, so
`RAG_RETRIEVAL_MODE` has no effect on them.

### `GET /games/{game_id}/summary`

AI-written recap of a finished game: headline, recap, key moments, player of the game.

| Parameter    | Where | Default  | Notes                                                              |
| ------------ | ----- | -------- | ------------------------------------------------------------------ |
| `game_id`    | path  | required | MLB game ID                                                        |
| `regenerate` | query | `false`  | Forces a new recap; honored at most once per game every 10 minutes |

**When the AI is called:** only when the game is **final** and there is no
saved recap (or `regenerate` is honored). Recaps are saved in the database for
30 days. Unfinished games return a simple text summary with no AI call. Up to
1024 output tokens.

### `GET /players/{player_id}/scouting-report`

AI-written scouting report from the player's hitting stats.

| Parameter    | Where | Default  | Notes                                                                                  |
| ------------ | ----- | -------- | -------------------------------------------------------------------------------------- |
| `player_id`  | path  | required | MLB player ID                                                                          |
| `season`     | query | 2024     | 1900-2100; each season has its own saved report                                        |
| `regenerate` | query | `false`  | Replaces the saved report; honored at most once per player and season every 10 minutes |

**When the AI is called:** only when there is no saved report for that player
and season, or when `regenerate` is honored. Reports are saved in the database
for 30 days; `metadata.cached` is `true` when the saved copy is returned. A
failed generation is never saved. Up to 1024 output tokens.

### `GET /matchups/{batter_id}/vs/{pitcher_id}`

Batter vs. pitcher stats (calculated without AI) plus an optional AI write-up.

| Parameter          | Where | Default  | Notes                           |
| ------------------ | ----- | -------- | ------------------------------- |
| `batter_id`        | path  | required | MLB player ID                   |
| `pitcher_id`       | path  | required | MLB player ID                   |
| `season`           | query | 2026     | 1900-2100                       |
| `include_analysis` | query | `true`   | `false` skips the AI completely |

**When the AI is called:** only when the numbers sent to the AI are new.
The write-up is reused for identical numbers (in memory, up to 24 hours,
cleared on restart); `metadata.cached` is `true` and `metadata.tokens_used` is
0 when it is reused. Any change in the stats produces a new write-up. The stats
themselves are fetched fresh on every request and never reused. Output that
can't be read is never reused. Up to 1024 output tokens. If the AI fails, the
stats are still returned, with `analysis_error`.

### `GET /games/{game_id}/preview/story`

Pre-game storylines (standings race, recent form, season series, starting
pitchers) with facts and chart data. Template text is always included.

| Parameter           | Where | Default  | Notes                                   |
| ------------------- | ----- | -------- | --------------------------------------- |
| `game_id`           | path  | required | MLB game ID; finished games return 409  |
| `include_narrative` | query | `false`  | `true` asks the AI for a short write-up |

**When the AI is called:** only when **all** of these are true:

- `include_narrative=true`
- the game is not finished and has at least one storyline
- no saved write-up for the same facts (saved in memory for 6 hours, cleared on restart)
- the per-client rate limit allows it

Up to 300 output tokens. On any failure, or if the write-up uses a number not
in the facts, the template text is returned instead (`narrative_source:
"template"`).

---

## Status and debug (no AI calls)

| Endpoint                | Parameters                       | What it shows                                                                                                                                                            |
| ----------------------- | -------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `GET /analysis/health`  | none                             | Whether the AI key and copilot are configured; does not call the AI                                                                                                      |
| `GET /health/retrieval` | `q` (optional, 1-300 characters) | Retrieval mode, vector index status, and with `q`, the lexical, semantic and hybrid rankings side by side. On Railway, returns 404 unless `RETRIEVAL_DEBUG_ENABLED=true` |
| `POST /analysis/custom` | none                             | Retired; always returns 410                                                                                                                                              |

---

## Retrieval mode and token usage

`RAG_RETRIEVAL_MODE` only affects copilot questions that search reference
passages (`rag` and `hybrid` copilot modes). Turning text into vectors runs
inside the app, so it uses **no AI tokens**.

| `RAG_RETRIEVAL_MODE` | Passages the copilot sends to the AI                             | AI tokens                                         | Other costs                                                        |
| -------------------- | ---------------------------------------------------------------- | ------------------------------------------------- | ------------------------------------------------------------------ |
| `lexical`            | 0-4 (only passages that match well enough)                       | Baseline                                          | None                                                               |
| `shadow`             | Same as `lexical`                                                | **Same as `lexical`**                             | Loads the model (memory, startup); the debug page queries Neon     |
| `hybrid`             | 4 whenever word matching finds at least one passage; 0 otherwise | About **+100 input tokens** per answered question | One extra Neon query and one local vector calculation per question |

What stays the same in every mode:

- The number of AI calls (the safety check is unaffected by retrieval).
- Questions with no word match still get no answer call, because hybrid only
  runs when word matching finds something.
- Output tokens, which are capped by `max_tokens`.

Where the +100 comes from, measured offline on the 24 test questions:

- Lexical sends 3.2 passages on average; hybrid always sends 4.
- Passages are 289-670 characters (about 500 on average), so the extra 0.8
  passages are about 400 characters, roughly 100 tokens.
- Worst case, when lexical finds only 1 passage, hybrid adds 3 passages,
  about 500 tokens.

**Comparing hybrid without spending tokens:** set `RAG_RETRIEVAL_MODE=shadow`
and `RETRIEVAL_DEBUG_ENABLED=true`, then open `GET /health/retrieval?q=...`.
It shows the hybrid ranking the copilot _would_ use, with no AI call. Turn
`RETRIEVAL_DEBUG_ENABLED` off again afterwards.

---

## Season-start checklist (Spring Training / Opening Day)

Current setting (December 2026): `RAG_RETRIEVAL_MODE=lexical`. Hybrid was
tested and works, but was turned off until real users ask questions.

1. **Compare again with real questions.** Set `RAG_RETRIEVAL_MODE=shadow` and
   `RETRIEVAL_DEBUG_ENABLED=true`. Wait until `/health/retrieval` shows
   `"state": "ready"` (about 10 seconds; the saved vectors are still in Neon).
2. **Score it.** Run
   `venv/bin/python -m eval.retrieval_remote --base-url https://web-production-5d4f51.up.railway.app`,
   and try questions fans are actually asking in `/health/retrieval?q=...`.
   December 2026 baseline: lexical 17/20, hybrid 17/20 with better ordering,
   semantic 19/20.
3. **Decide.** Switch to `hybrid` only if it clearly helps (about +100 input
   tokens per answered copilot question). Otherwise go back to `lexical`.
4. **Turn the debug page off.** `RETRIEVAL_DEBUG_ENABLED=false`.
5. **Check the default seasons.** `GET /players/{player_id}/scouting-report`
   and `GET /players/{player_id}/stats` default to `season=2024`, and
   `GET /matchups/...` defaults to `season=2026`. Make sure the app sends the
   current season.
6. **Refresh scouting reports as needed.** Saved reports reflect the stats when
   they were written; `regenerate=true` replaces one.
