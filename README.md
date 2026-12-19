# mlb-api

FastAPI backend service for MLB stats and AI-powered analysis. Works alongside the mlb-remix frontend.

## Architecture

```
mlb-remix (Remix frontend) → mlb-api (this service) → MLB Stats API
                                                     → Anthropic API
                                                     → Neon Postgres (cache)
```

## Features

- **Grounded Baseball Copilot**: Policy-gated tool/RAG/hybrid answers, validated citations,
  explicit abstention, and bounded execution. See [AI safety roadmap](AI_SAFETY_ROADMAP.md)
  for current safeguards, breaking API changes, limitations, and corpus/pgvector milestones.
- **Game Summaries**: AI-generated recaps with headlines, key moments, and player highlights
- **Player Stats**: Basic stats plus advanced sabermetrics (wOBA, wRC+, OPS+, FIP, etc.)
- **Scouting Reports**: AI-generated player analysis
- **Matchup Analysis**: Batter vs pitcher predictions
- **Caching**: Two-tier caching (in-memory + Postgres) to reduce latency and API costs

## Quick Start

### Prerequisites

- **Python 3.11+** is required
- On macOS, check your version with `python3 --version`

#### Installing Python 3.11+ on macOS

The system Python on macOS is often outdated. We recommend using **pyenv** to manage Python versions:

```bash
# Install pyenv via Homebrew
brew install pyenv

# Install Python 3.12 (compiles from source, avoids library conflicts)
pyenv install 3.12.3

# Use pyenv's Python to create your venv (see below)
```

### Setup

```bash
# Clone and enter directory
cd mlb-api

# Create virtual environment using pyenv's Python
~/.pyenv/versions/3.12.3/bin/python -m venv venv

# Activate the virtual environment
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# If you get SSL certificate errors (common with corporate VPNs), see
# "SSL certificate errors" under Troubleshooting below. Do not use
# --trusted-host; it disables verification instead of fixing trust.

# Set up environment variables
cp .env.example .env
# Edit .env with your actual values

# Run the development server
uvicorn app.main:app --reload

# Open http://localhost:8000/docs for interactive API documentation
```

### Troubleshooting

**`python -m venv venv` fails with ensurepip error**
Your Python installation may have library conflicts. Use pyenv instead (see Prerequisites above).

**SSL certificate errors during `pip install`**

This means a TLS-inspecting proxy (corporate VPN) is re-signing traffic with a
root CA that your OS trusts but `certifi` — the bundle pip ships with — does not.

Do **not** use `--trusted-host`. That flag turns verification off and exposes the
install to package tampering. Instead, hand pip a bundle that includes your
organisation's root:

```bash
# Export the roots your Mac already trusts, and append them to certifi's bundle
security find-certificate -a -p /Library/Keychains/System.keychain > /tmp/a.pem
security find-certificate -a -p \
  /System/Library/Keychains/SystemRootCertificates.keychain > /tmp/b.pem
cat "$(python -m certifi)" /tmp/a.pem /tmp/b.pem > /tmp/combined-ca.pem

pip install --cert /tmp/combined-ca.pem -r requirements.txt
```

Application traffic needs no such workaround: the MLB client verifies against
the OS trust store via `truststore`, so it already trusts the proxy root.

**`uvicorn: command not found`**
Make sure you've activated the virtual environment: `source venv/bin/activate`

## API Endpoints

### Games

| Method | Endpoint                    | Description               |
| ------ | --------------------------- | ------------------------- |
| GET    | `/games/{game_id}/boxscore` | Raw boxscore data         |
| GET    | `/games/{game_id}/summary`  | AI-generated game summary |
| GET    | `/games/schedule`           | Game schedule by date     |
| GET    | `/games/all-star`           | Historical All-Star games |

`GET /games/all-star` returns a minimal payload for listing pages:

```json
{
  "games": [
    {
      "gamePk": 747805,
      "officialDate": "2024-07-16",
      "result": "American League 5-3 National League",
      "pitchers": "W: Tanner Houck (1-0) | L: Shota Imanaga (0-1) | SV: Emmanuel Clase (1)",
      "location": "Globe Life Field (Arlington)"
    }
  ]
}
```

### Postseason

`GET /postseason/{year}` is a public, read-only normalized bracket for 1903 through
the current UTC year. Invalid seasons return 422. The camelCase response includes
`schemaVersion: 1`, ordered AL/NL `leagues`, historical `format`, `series`,
`qualifiers`, `champion`, `notices`, `hasLiveGames`, and a stable UTC `fetchedAt`.
Unknown seeds and winners are explicitly null; standings never project opponents.

HTTP 200 domain states are `ready`, `pending`, `partial`, `unavailable`, and `none`.
Only 1904 and 1994 are `none`, with no upstream requests. Series and optional raw
standings requests run independently with 12-second deadlines; cancellation
propagates. Historical standings failures preserve games but suppress caching.
This does not change the existing BDF standings endpoint.

Validated successful brackets use separate bounded per-worker caches (256 entries
each): current ready/pending results for 30 seconds, historical ready results for
24 hours. Partial/unavailable responses and source failures are never cached.
Responses use `Cache-Control: no-store`; cache hits retain the source timestamp.
No migration or new database dependency is required (normal app startup still
initializes PostgreSQL). The frontend remains on its existing implementation until
the separately deployed adoption PR.

The pure functions `empty_bracket(year, now)`,
`normalize_postseason(year, payload, now)`, and `add_qualifiers(bracket, payload)`
live in `app/services/postseason/normalize.py`; `add_postseason_seeds(bracket,
payload)` lives in `app/services/postseason/seeds.py`. They are also re-exported
by the package. Brackets are `PostseasonBracket` Pydantic models with snake_case
attributes; serialize with `model_dump(mode="json", by_alias=True)`. Enrichers
mutate the supplied bracket and return None. Clocks accept timezone-aware datetimes.

Offline tests cover domain, seeds, service/cache, transport/router, and OpenAPI.
Optional read-only consistency audits in `tests/test_postseason_audit.py` require
both the `integration` marker selection and `POSTSEASON_LIVE_AUDIT=1`. They audit
all completed seasons and seeds since 2000; current incomplete seasons are reported
separately. They are not independent historical verification. Export the schema
using the existing `scripts/export_openapi.py` for frontend contract adoption.

### Players

| Method | Endpoint                                      | Description                                     |
| ------ | --------------------------------------------- | ----------------------------------------------- |
| GET    | `/players/{player_id}`                        | Player bio information                          |
| GET    | `/players/{player_id}/stats`                  | Season stats with sabermetrics                  |
| GET    | `/players/{player_id}/scouting-report`        | AI-generated scouting report                    |
| GET    | `/players/{player_id}/hot-cold-zones?season=` | Season batting average by zone (hot/cold chart) |

### Matchups

| Method | Endpoint                                | Description                |
| ------ | --------------------------------------- | -------------------------- |
| GET    | `/matchups/{batter_id}/vs/{pitcher_id}` | Batter vs pitcher analysis |

### Analysis

| Method | Endpoint           | Description                     |
| ------ | ------------------ | ------------------------------- |
| POST   | `/analysis/custom` | Custom AI analysis with context |

### Search

| Method | Endpoint  | Description                           |
| ------ | --------- | ------------------------------------- |
| GET    | `/search` | Fuzzy search across players and teams |

Query parameters: `q` (required) and `limit` (default 10).

Unlike every other endpoint, this one does not read from the MLB Stats API —
that API has no name search, so results come from `player_index` and
`team_index` in Postgres, matched with `pg_trgm`. Those tables are populated
by `scripts/sync_player_index.py`, which runs weekly from
`.github/workflows/sync-player-index.yml`. A freshly deployed database has
the tables but no rows until that workflow runs at least once.

## Example: Calling from Remix

```typescript
// app/routes/game.$gameId.tsx
import { json, type LoaderFunctionArgs } from "@remix-run/node";

const API_URL = process.env.MLB_API_URL || "http://localhost:8000";

export async function loader({ params }: LoaderFunctionArgs) {
  const response = await fetch(`${API_URL}/games/${params.gameId}/summary`);

  if (!response.ok) {
    throw new Response("Game not found", { status: 404 });
  }

  const summary = await response.json();
  return json({ summary });
}
```

## Database Setup

This project uses Neon Postgres for caching. Tables are created automatically on startup.

### Cache Tables

- `cached_responses`: Stores API responses and AI-generated content with TTL
- `ai_generations`: Tracks AI generation metrics for analytics

## Caching

The service uses a two-tier caching strategy:

### In-Memory Cache (TTLCache)

Fast, per-instance caching for high-frequency MLB API data. Implemented in `app/services/memory_cache.py`.

| Cache        | TTL    | Max Size | Use Case                       |
| ------------ | ------ | -------- | ------------------------------ |
| Game Feed    | 10 sec | 500      | Live game data (scores, plays) |
| Game Content | 90 sec | 200      | Highlights and videos          |
| Schedule     | 2 min  | 50       | Daily game schedules           |

**Trade-offs:**

- Fast (nanoseconds vs milliseconds)
- Not persistent (lost on restart)
- Per-instance (not shared across workers)

### Postgres Cache (CacheService)

Persistent caching for expensive-to-compute data. Implemented in `app/services/cache_service.py`.

**Use for:**

- AI-generated content (summaries, scouting reports)
- Data that should survive restarts
- Shared state across multiple workers

## Sabermetrics

The service calculates advanced stats not provided by the MLB API:

### Batting

- **wOBA** (Weighted On-Base Average): Values each hit type by run value
- **wRC+** (Weighted Runs Created Plus): Run production normalized to 100
- **OPS+**: OPS adjusted for park/league (100 = average)
- **ISO** (Isolated Power): SLG - AVG, measures raw power
- **BABIP**: Batting average on balls in play (luck indicator)

### Pitching

- **FIP** (Fielding Independent Pitching): What ERA "should" be
- **ERA+**: ERA adjusted for park/league (higher = better)
- **K/9, BB/9, HR/9**: Rate stats per 9 innings

## Development

```bash
# Run tests
pytest

# Run with auto-reload
uvicorn app.main:app --reload

# Check types (optional)
pip install mypy
mypy app/
```

## Environment Variables

For Copilot quality checks and approved-environment model evaluation, see the
[evaluation guide](eval/README.md). Offline validation: `venv/bin/python -m eval --validate-only`.
Real-provider evaluation requires explicit `--live` authorization; it is not run from this laptop.

| Variable                 | Required | Description                                                 |
| ------------------------ | -------- | ----------------------------------------------------------- |
| `DATABASE_URL`           | Yes      | Neon Postgres connection string                             |
| `ANTHROPIC_API_KEY`      | Yes      | Anthropic API key for Claude                                |
| `MLB_STATS_API_BASE_URL` | No       | MLB API base URL (default: https://statsapi.mlb.com/api/v1) |
| `DEBUG`                  | No       | Enable debug mode (default: false)                          |
| `CACHE_TTL_SECONDS`      | No       | Default cache TTL (default: 300)                            |

> **Note:** For `DATABASE_URL`, just paste the connection string from Neon as-is. The app automatically converts it for asyncpg compatibility (handles `sslmode`, `channel_binding`, and other parameters).

## Project Structure

```
mlb-api/
├── app/
│   ├── main.py              # FastAPI app entry point
│   ├── config.py            # Environment configuration
│   ├── database.py          # Postgres connection
│   ├── routers/
│   │   ├── games.py         # Game endpoints
│   │   ├── players.py       # Player endpoints
│   │   ├── matchups.py      # Matchup endpoints
│   │   └── analysis.py      # Analysis endpoints
│   ├── services/
│   │   ├── mlb_client.py    # MLB Stats API wrapper
│   │   ├── ai_service.py    # Anthropic integration
│   │   ├── sabermetrics.py  # Stat calculations
│   │   ├── cache_service.py # Postgres caching
│   │   └── memory_cache.py  # In-memory TTL caching
│   └── models/
│       ├── game.py          # Game Pydantic models
│       ├── player.py        # Player Pydantic models
│       ├── analysis.py      # Analysis models
│       └── cache.py         # SQLAlchemy ORM models
├── requirements.txt
├── .env.example
└── README.md
```
