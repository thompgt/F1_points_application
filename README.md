# F1 Points Calculator

## About

Recalculate any Formula 1 season from 1950 onwards under a different points
system — modern, historical, or fully custom — and see how the championship
would have finished.

## Tech stack

![Python](https://img.shields.io/badge/Python_3.13-3776AB?style=for-the-badge&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white)
![Pydantic](https://img.shields.io/badge/Pydantic-E92063?style=for-the-badge&logo=pydantic&logoColor=white)
![pandas](https://img.shields.io/badge/pandas-150458?style=for-the-badge&logo=pandas&logoColor=white)
![Plotly](https://img.shields.io/badge/Plotly-3F4F75?style=for-the-badge&logo=plotly&logoColor=white)
![SQLAlchemy](https://img.shields.io/badge/SQLAlchemy-D71F00?style=for-the-badge&logo=sqlalchemy&logoColor=white)
![DuckDB](https://img.shields.io/badge/DuckDB-FFF000?style=for-the-badge&logo=duckdb&logoColor=black)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?style=for-the-badge&logo=postgresql&logoColor=white)
![Redis](https://img.shields.io/badge/Redis-DC382D?style=for-the-badge&logo=redis&logoColor=white)
![BigQuery](https://img.shields.io/badge/BigQuery-669DF6?style=for-the-badge&logo=googlebigquery&logoColor=white)
![Google Cloud](https://img.shields.io/badge/Google_Cloud-4285F4?style=for-the-badge&logo=googlecloud&logoColor=white)
![Ollama](https://img.shields.io/badge/Ollama-000000?style=for-the-badge&logo=ollama&logoColor=white)
![Gemini](https://img.shields.io/badge/Gemini-8E75B2?style=for-the-badge&logo=googlegemini&logoColor=white)
![Prometheus](https://img.shields.io/badge/Prometheus-E6522C?style=for-the-badge&logo=prometheus&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-2496ED?style=for-the-badge&logo=docker&logoColor=white)
![GitHub Actions](https://img.shields.io/badge/GitHub_Actions-2088FF?style=for-the-badge&logo=githubactions&logoColor=white)

| Layer | Tools |
|---|---|
| Environment & packaging | **Python 3.13**, pip + **pip-tools** (`requirements.in` → fully pinned `requirements.txt`), python-dotenv |
| Data sources | Kaggle mirror of the **Ergast** database (1950–2024), **Jolpica** API for 2025 onwards (`scripts/import_jolpica.py`), optional **fastf1** qualifying telemetry |
| Storage | Source CSVs → a versioned **DuckDB** lake (bronze / silver / gold as Parquet) that the app reads; **SQLAlchemy 2** over SQLite (or PostgreSQL) for caches only; **Google BigQuery** as an optional cloud copy |
| Scoring & stats | **pandas**: points systems with FIA countback, per-season driver and constructor stats cached per (system, season) with data fingerprints |
| Caching | **Redis** or database-backed head-to-head cache, in-process `lru_cache` over the loaded frames |
| Serving | **FastAPI** + **Pydantic v2** (OpenAPI docs), uvicorn, server-rendered **Jinja2** pages with plain ES-module JavaScript and **Plotly.js** (no JS build step) |
| AI | **Ollama** (`llama3.1:8b`) season reports with **ChromaDB** retrieval over Wikipedia, **Gemini** / Vertex AI / OpenAI chat assistant, **MCP** server over SSE for AI clients |
| Reports | **ReportLab** PDFs with Kaleido-rendered charts, BeautifulSoup scraping, **Google Cloud Storage** for persisted exports |
| Observability | **Prometheus** metrics (`/metrics`), health / readiness / liveness probes, structured request logging and rate limiting |
| Quality | **ruff**, **pytest** (API, scoring and stats suites), `scripts/fetch_data.py --check` data validation |
| Delivery | **Docker**, Docker Compose (Ollama), **Google Cloud Run**, **GitHub Actions** (lint and tests on every PR and push to main) |

---

## Why this matters

Formula 1 has never had one points system. A win was worth 8 points in the
1950s, 9 in the 1980s, and is worth 25 today. Only the best *n* results counted
in some eras; every result counts now. Championships were therefore won and lost
under scoring rules that no longer exist — which makes cross-era comparison of
drivers, teams and title fights fundamentally unsound unless you normalise the
scoring first.

This app does that normalisation. It replays the actual finishing order of every
race in a season and re-scores it under whichever system you pick, so you can ask
concrete questions: would the 1988 title have been closer under modern points?
Does a consistent points-finisher beat a win-or-bin driver when the tail of the
scale gets longer? The answer is rarely a proportional rescale — the *shape* of a
season changes, because how often a driver scored matters differently depending
on how deep into the field the points run.

### It isn't just a rescale

Recalculating the 1988 season under the Modern points system:

![Actual vs. modern-recalculated points, 1988 season](images/actual_vs_adjusted_1988.png)

And the race-by-race evolution of the 2021 Hamilton vs. Verstappen fight,
recalculated under the Modern system:

![Cumulative points race-by-race, 2021 season](images/cumulative_points_2021.png)

*(Both charts were generated from this repo's own data. The scoring rules behind
them live in [`scoring.py`](scoring.py), which the API and the standalone
[`adjusted_points.py`](adjusted_points.py) script both import — there is one
implementation, not a copy per entry point.)*

---

## Skills demonstrated

**Backend / API**
- **FastAPI** application with typed request models, auto-generated OpenAPI docs
  (`/api/docs`, `/api/redoc`), Jinja2 server-rendered pages and JSON APIs in one
  service.
- **Pydantic v2 validation layer** (`validators.py`): bounded season years
  (1950–2030), capped custom points arrays (max 30 entries) and driver-id
  selections (max 50), cross-field model validators (e.g. head-to-head rejects
  comparing a driver with themselves), and string sanitisation.
- **Custom ASGI middleware stack** (`middleware.py`): error handling, structured
  request logging, a per-client rate limiter (per-second burst, per-minute and
  per-hour fixed windows) and security headers. Counters live in Redis when
  `REDIS_URL` is reachable, so every instance shares one budget, and fall back
  to a bounded in-memory store (`rate_limit_store.py`) otherwise.
- **AI cost guard** (`ai_rate_limit.py`): stricter per-minute and per-day limits
  on the endpoints that call a model, plus a daily total across all users,
  counted in Redis so every instance shares them.
- **FastMCP server** (`mcp_server.py`): Model Context Protocol server exposing
  F1 championship calculations, race classifications, and head-to-head metrics
  to LLM assistants via stdio and SSE transport mounted under `/mcp`.

**Data engineering**
- **pandas** transformation pipeline: multi-frame merges (results × drivers ×
  constructors × races), `groupby`/`cumsum` for cumulative standings, and modal
  aggregation to attribute each driver to their primary constructor in a season.
- **SQLAlchemy 2.0 Core + ORM** for the cache tables, with dialect-aware engine
  construction: SQLite gets `check_same_thread=False`, server databases get
  `pool_pre_ping` / `pool_recycle`, and `postgres://` URLs are rewritten to the
  installed `psycopg3` driver.
- **Graceful degradation**: if the database is unreachable or unseeded, the app
  logs a warning and falls back to the seed CSVs so it still boots.

**AI / ML**
- **Local LLM inference** via Ollama's HTTP `/api/generate` endpoint — no
  third-party API keys, no per-token cost.
- **RAG pipeline**: Wikipedia retrieval → **ChromaDB** vector collection →
  semantic query for season context → prompt augmentation with computed
  standings → generation.
- **Web scraping** with BeautifulSoup + Pillow to pull and process season imagery.
- **PDF report generation** with ReportLab, embedding Plotly figures rasterised
  through Kaleido.

**Frontend / visualisation**
- **Race-control UI** with no CSS framework: one page with Standings, Title
  fight, Races, Head-to-head and What-if views under a shared season / points
  system strip. The standings lead with the comparison: a "title changes hands"
  verdict and a timing tower showing real vs recalculated points and places
  gained or lost. Season, system and view live in the URL, so a result is a
  shareable link. Styles in `static/css/app.css`, behaviour in small ES modules
  under `static/js/`.
- **Plotly** figures built server-side and serialised via `PlotlyJSONEncoder`,
  with every line coloured by team (`team_colors.py`; teammates share a colour
  and differ by dash). The page applies its dark theme in the browser, so the
  PDF report can render the same figures on white.

**Operations**
- **Docker Compose** for Ollama.
- **Kubernetes-style probes**: `/health`, `/ready` (returns **503** when not
  ready, not a cosmetic 200), `/live`, `/health/detailed`.
- **Prometheus observability**: `prometheus-fastapi-instrumentator` owns
  `/metrics` with route-template labels (so `/api/race/{race_id}` doesn't mint a
  time series per race), plus domain metrics in `metrics.py` — points-calculation
  latency, data-load cache hit rate, rate-limit rejections, Ollama call duration
  — and a custom lazy collector that evaluates health gauges at scrape time.
- **pytest** suite with `httpx`-backed `TestClient`, and 12-factor config via
  `.env` / `python-dotenv`. The scoring rules are covered by unit tests over
  hand-built frames plus era-level tests that reproduce Ergast's own `points`
  column exactly, row for row, for 1991–2002 and 2003–2009.
- **GitHub Actions CI** running ruff and the full suite on every push.

---

## Architecture

```mermaid
flowchart LR
    A[F1 seed CSVs<br/>results, races, drivers,<br/>seasons, constructors,<br/>driver_standings]
    A -- python -m lake.build --> B[(Parquet lake + DuckDB warehouse<br/>bronze / silver / gold)]
    B -- python -m lake.bigquery --> BQ[(Google Cloud BigQuery<br/>f1_points + f1_points_marts)]
    A -- scripts/sync_gcs.py --> GCS[(Cloud Storage GCS<br/>reports & datasets)]
    BQ -. BigQuery loader .-> C[load_data<br/>lru_cache]
    B -- staging tables --> C
    A -. CSV fallback if no warehouse .-> C
    C --> D[adjust_points +<br/>calculate_standings<br/>pandas]
    D --> E[FastAPI app<br/>main.py]
    E --> F[Jinja2 + Plotly.js UI<br/>templates/]
    E --> G[season_simulator.py]
    G --> H[Wikipedia -> ChromaDB<br/>RAG retrieval]
    G --> I[Ollama / Vertex AI<br/>LLM generation]
    H --> I
    I --> J[ReportLab PDF<br/>exports/]
    J -- upload & cache --> GCS
    E --> K[/health /ready /live<br/>/metrics/]
    E --> L[FastMCP SSE<br/>/mcp/sse]
```

### Component layout

```
F1_points_application/
├── main.py                      # FastAPI app: wires middleware, routers and the MCP server
├── config.py                    # Settings read from the environment (loads .env)
├── f1_data.py                   # Loads the datasets; builds the points-adjusted results
├── charts.py                    # Plotly chart builders
├── h2h_cache.py                 # Redis + SQL cache for head-to-head answers
├── log_config.py                # One logging setup: JSON in production, text locally, request id on every line
├── ai_rate_limit.py             # Per-client and global daily limits on the AI endpoints
├── routers/                     # One FastAPI router per area: pages, standings, head-to-head, chat, ...
├── scoring.py                   # Points rules, named systems, countback standings
├── driver_stats.py              # Per-season driver stats, teammate battles, records, streaks
├── driver_stats_store.py        # Per-(system, season) stats cache in the app database
├── constructor_stats.py         # Per-season constructor stats, line-ups, records
├── db.py                        # SQLAlchemy engine/session + cache & race ORM models
├── gcs_storage.py               # Google Cloud Storage client: signed URLs, caching & persistence
├── health.py                    # /health, /ready, /live, /health/detailed probes
├── metrics.py                   # Prometheus metric definitions + health collector
├── middleware.py                # Error handling, logging, rate limiting, security headers
├── validators.py                # Pydantic request/response models and input limits
├── team_colors.py               # Constructor display colours shared by the UI and charts
├── mcp_server.py                # FastMCP server: tools, resources, prompts for AI assistants
├── season_simulator.py          # Wikipedia RAG + Ollama + scraping + PDF report
├── adjusted_points.py           # Standalone CLI: re-score a season, write adjusted_results.csv
├── ml/                          # Race ML: tyre store, wear model, strategy, position predictor, race-notes RAG
├── ruff.toml                    # Lint config (F + E)
├── .github/workflows/ci.yml          # Lint + tests on every PR and push to main
├── scripts/
│   ├── fetch_data.py            # Verify / fetch / regenerate the datasets
│   ├── import_jolpica.py        # Append 2025+ seasons from the Jolpica (Ergast) API
│   ├── ingest_fastf1.py         # Lap-by-lap tyre stints into data/tyre.db (free source or FastF1)
│   ├── build_driver_stats.py    # Build / refresh the Drivers stats cache
│   ├── seed_bigquery.py         # CSV -> Google Cloud BigQuery ETL seeder (clustered)
│   ├── sync_gcs.py              # Cloud Storage synchronization & inspection utility
│   └── migrate_sqlite_to_postgres.py
├── templates/                   # base.html shell, index, head_to_head, race_detail, drivers, driver_profile
├── static/                      # css/app.css and the page's ES modules in js/
├── tests/                       # pytest suite (test_points, test_api, test_mcp, test_gcs)
├── images/                      # Charts used in this README
├── docker-compose.ollama.yml    # Ollama LLM server
├── .env.example                 # All configuration, documented
├── requirements.in              # Direct deps with intended ranges
├── requirements.txt             # Fully pinned lock (pip-compile output)
└── data/                        # Every dataset (CSVs, tyre.db); not in git -- fetch_data.py --fetch
```

### Datasets

**No dataset is kept in git, and none is published anywhere.** Every CSV lives
in `data/` (`DATA_DIR`) on your own machine, and `data/` and `*.csv` are in
`.gitignore`. On a new machine, rebuild it from the public upstream sources:

```bash
python scripts/fetch_data.py --fetch     # Kaggle snapshot + Jolpica seasons into data/
```

Seven CSVs are all the app needs: `results`, `races`, `drivers`, `seasons`,
`constructors`, `driver_standings`, and `constructor_standings` (read only by
the Constructors section). They are the source of truth: `python -m lake.build` loads
them into the warehouse, and the loaders read them directly when it is not built.
`lap_times.csv` (18 MB), `constructor_results.csv`, `circuits.csv` and
`qualifying.csv` are optional; `adjusted_results.csv` is *output* from `adjusted_points.py`.

```bash
python scripts/fetch_data.py                     # what's present, what isn't
python scripts/fetch_data.py --check             # exit 1 if a required CSV is bad
python scripts/fetch_data.py --fetch-optional    # pull the bulk CSVs from Kaggle
python scripts/fetch_data.py --regenerate-adjusted
python scripts/import_jolpica.py                 # add 2025 to the current season from Jolpica
python scripts/import_qualifying.py              # Q1/Q2/Q3 times, 1994 to now, from Jolpica
```

Upstream for 1950–2024 is the [Kaggle mirror of the Ergast
database](https://www.kaggle.com/datasets/rohanrao/formula-1-world-championship-1950-2020);
Ergast itself was retired at the end of 2024. Seasons from 2025 come from
[Jolpica](https://github.com/jolpica/jolpica-f1), the community continuation of
the Ergast API: `scripts/import_jolpica.py` pulls races, results and per-round
driver and constructor standings, maps Jolpica's driver and constructor refs onto the existing
numeric ids, and appends rows in the same format. Re-run it during a season to
pick up new rounds — the requested seasons are rebuilt with their raceIds kept.
It also records the
length of each season's calendar in `seasons.csv` (`rounds`), which is how the app
knows a season is still under way. It writes the CSVs only; `python -m lake.build` (run by `scripts/refresh.py`) loads
them into the warehouse, and `scripts/seed_bigquery.py` refreshes BigQuery if you use it.

`scripts/import_qualifying.py` writes `qualifying.csv` in the Ergast layout
(`qualifyId,raceId,driverId,constructorId,number,position,q1,q2,q3`, times as
text such as `1:29.708`). Jolpica has qualifying from 1994; before 2006 there
was a single session, stored as `q1`. It keys rows onto the ids already in
`races.csv`, `drivers.csv` and `constructors.csv`, so import a new season with
`import_jolpica.py` first; `scripts/refresh.py` runs both in that order. The
position predictor uses it for its qualifying-pace features; without it those
features are left empty and the model still trains.

> **Note on repository size.** These files were untracked going forward with
> `git rm --cached`; **they are still present in the git history**, so a full
> `git clone` still transfers roughly 24 MB of them. Removing them properly means
> rewriting history, which would break every existing clone and fork, so it has
> not been done. `git clone --depth 1` avoids the cost if you only want the code.

### The data lake: raw, staging, marts in DuckDB

`python -m lake.build` turns the CSVs in `data/` into three layers (the medallion
pattern: raw = bronze, staging = silver, marts = gold), each kept as
Parquet under `data/lake/`, and loads them all into one DuckDB file,
`data/warehouse.duckdb`. All of it stays local, like the CSVs.

| Layer | Where | What |
|---|---|---|
| raw (bronze) | `lake/raw/<table>/batch=<ts>/` | Every ingest of a CSV that changed, untouched: all text, `\N` kept, plus `_ingested_at`, `_source_file`, `_source_row`. DuckDB views `raw.<table>` read every batch. |
| staging (silver) | `lake/staging/v=<version>/` | The latest batch, typed (`lake/schema.py`), `\N` as NULL, de-duplicated on each table's key. Same columns as the CSV, so the app reads it in place of the CSV. |
| marts (gold) | `lake/marts/v=<version>/` | Built by `lake/sql/marts/*.sql`: `race_results` (results with race, driver, team and an FIA `classified` flag), `qualifying_laps` (one row per Q1/Q2/Q3 lap with rank and gap to the fastest), `driver_sessions` (every session two drivers can be compared in: QUALIFYING, Q1, Q2, Q3, GRID, RACE). |

```bash
python -m lake.build                  # ingest changed CSVs, rebuild, reload the warehouse
python -m lake.build --list           # data versions on disk; * marks the current one
python -m lake.build --rollback <id>  # make an earlier version current again
```

**Data versions.** A version id is a hash of the source CSVs' sha256 and the
lake's own code (`lake/versioning.py`): the same data built by the same code
always gets the same id, and a rebuild with nothing changed reuses it. Staging
and marts are written once per version, `data/lake/versions.json` records each
version's sources, row counts and git commit, and the newest five are kept. The
current id is in `meta.data_version` in the warehouse, at `GET /api/data-version`,
in the head-to-head cache keys (an answer from an older version is recomputed),
and next to every trained model in `data/models/manifest.json`.
`scripts/refresh.py` rebuilds the lake after each import, before retraining.

**Lineage.** Each build also writes `data/lake/lineage/<version>.json`
(`lake/lineage.py`): a graph from every source CSV (sha256) through its raw
batch, staging table and the marts that read it, to the warehouse table and the
app functions that load it. Mart dependencies are parsed from the model SQL, so
a new join shows up without editing a list. The graph is also loaded into the
warehouse as `meta.lineage_nodes` / `meta.lineage_edges`, served at
`GET /api/lineage` (`?node=marts:driver_sessions` returns just its upstream),
and every `/api/*` response carries an `X-Data-Version` header naming the
version it was computed from. BigQuery publishes add their tables to the graph.

The head-to-head (`/api/head-to-head`, `session_h2h` in the response) is built
on `driver_sessions` (`h2h_sessions.py`): for each session it counts only the
weekends where both drivers ran it, so a Q3 record never includes a weekend one
of them missed Q3. In the race both must be classified. Qualifying pace compares
lap times in the last part both drivers reached that weekend, because the track
gets faster from Q1 to Q3. Without the warehouse the same frame is built from
the CSVs.

When `data/warehouse.duckdb` exists, `load_data()` reads the staging tables from
it. Set `USE_WAREHOUSE=false` to skip it.

### Data models

**F1 tables** — the source CSVs, typed into `staging.<table>` in the warehouse
(column types in `lake/schema.py`); these are what every endpoint reads.

| Table | Key columns |
|---|---|
| `results` | `resultId`, `raceId`, `driverId`, `constructorId`, `grid`, `position`, `positionOrder`, `points`, `laps`, `milliseconds`, `fastestLapTime`, `fastestLapSpeed`, `statusId` |
| `races` | `raceId`, `year`, `round`, `circuitId`, `name`, `date`, plus FP/quali/sprint session dates |
| `drivers` | `driverId`, `driverRef`, `code`, `forename`, `surname`, `dob`, `nationality` |
| `constructors` | `constructorId`, `constructorRef`, `name`, `nationality` |
| `seasons` | `year`, `url` |
| `driver_standings` | `driverStandingsId`, `raceId`, `driverId`, `points`, `position`, `wins` |
| `constructor_standings` | `constructorStandingsId`, `raceId`, `constructorId`, `points`, `position`, `positionText`, `wins` |
| `qualifying` | `qualifyId`, `raceId`, `driverId`, `constructorId`, `position`, `q1`, `q2`, `q3` |

**Cache tables** — SQLAlchemy ORM models in `db.py`, created by `init_db()`
at startup in the cache database (`sqlite:///cache.db` unless `DATABASE_URL` names a PostgreSQL server):

| Model | Table | Purpose |
|---|---|---|
| `HeadToHeadCache` | `head_to_head_cache` | Cached JSON payloads for driver-vs-driver comparisons, keyed by `driver1_id`, `driver2_id`, `season`, `mode` |
| `Race` | `races_db` | Race lookup cache for the race list/detail pages (`raceId` unique, `year` indexed) |
| `RaceTelemetry` | `race_telemetry` | Stored telemetry payloads per race |

`init_db()` also handles a schema migration: a legacy `races_db` without a `year`
column is dropped and recreated, since `create_all()` cannot add columns and the
table is a rebuildable cache.

**Points-system models** — served by `GET /api/points-systems`:

| Key | Name | Scale | Modifiers |
|---|---|---|---|
| `modern` | Modern with fastest lap (2019–2024) | 25, 18, 15, 12, 10, 8, 6, 4, 2, 1 | +1 for fastest lap if classified in the top ten; sprint payouts defined but no sprint dataset ships |
| `modern_no_fl` | Modern, no fastest lap (2010–2018, 2025–) | 25, 18, 15, 12, 10, 8, 6, 4, 2, 1 | No fastest-lap point — it was dropped again after 2024. 2014 Abu Dhabi's double points are not modelled |
| `points_2003` | Eight-scorer era (2003–2009) | 10, 8, 6, 5, 4, 3, 2, 1 | First system to pay down to P8 |
| `classic` | Classic (1991–2002) | 10, 6, 4, 3, 2, 1 | Every round counts |
| `pre_1991` | Pre-1991 (1961–1990) | 9, 6, 4, 3, 2, 1 | Dropped scores (best N results) are **not** modelled |
| `custom` | Custom | Any list you supply (up to 30 positions) | Positions only — no fastest-lap or sprint points |

Every entry carries its exact range and modifiers because a points array alone
does not describe a season: 2010 and 2019 pay the same 25/18/15 and only one of
them has a fastest-lap point. Sending no `points_system` means "score it the
modern way, modifiers included"; sending an array means "these positions, and
nothing else".

**Tool-calling chat** (`chat_agent.py`). `/api/chat` hands the model the seven
tools registered on the FastMCP server (schemas read from FastMCP, so a new
`@mcp.tool()` is picked up automatically) plus `search_race_notes`, and lets it
call them for up to `CHAT_AGENT_MAX_STEPS` turns. Arguments are validated by
each tool's own pydantic model; bad calls return an error the model can fix.
Without a reachable model, or when it calls no tool, the keyword rules answer.

**The engine's numbers are never rewritten.** The answer is two separate
fields: `data_markdown`, rendered by code from the tool results
(`chat_render.py`), and `commentary`, the model's prose. Before commentary is
shown, `grounding.py` checks every number in it (digits, ordinals like P3,
number words) against the tool results and the user's message; a sentence with
an unsupported number is removed and `grounding.removed_sentences` says how
many. The chat UI shows the commentary under its own "Analyst commentary (AI)"
label.

**LLM evals** (`evals/`). `python -m evals.run` replays `evals/cases.jsonl`
(22 chat cases covering every tool, multi-step questions, an out-of-scope
question and a prompt injection, plus 6 retrieval cases) against the live
gateway and data, and writes `evals/results/<timestamp>.json`. All metrics are
deterministic: tool accuracy, argument accuracy, answer accuracy (expected
facts in the engine-rendered data), grounded rate (raw commentary had no
number missing from the tool results), refusal accuracy, p50/p95 latency and
tokens, and retrieval hit@4 / MRR. `--suite retrieval` needs no LLM;
`--provider ollama` picks the model; `--gate` exits 1 under the thresholds in
`evals/run.py`. The scorers are unit-tested offline in `tests/test_evals.py`.

**LLM gateway** (`llm_gateway.py`). Every model call -- chat, race-notes RAG,
season summaries, evals -- goes through one gateway, so policy lives in one
place: provider fallback in `LLM_PROVIDER_ORDER` (Gemini API, Vertex AI,
OpenAI-compatible, Ollama), one retry with backoff on timeouts / 429 / 5xx, a
per-provider circuit breaker, a response cache (memory, plus Redis when
reachable) keyed on the prompt *and the lake's data version*, normalised tool
calling across all four wire formats, and `f1_llm_requests_total`,
`f1_llm_request_duration_seconds` and `f1_llm_tokens_total` metrics labelled
by provider and purpose. The Gemini key is sent as a header, never in the URL.
`cloud_llm.py` remains as a thin compatibility wrapper. `GET /api/llm/status`
shows the provider order and any open circuits.

**AI models**

| Role | Model / component | Where |
|---|---|---|
| Text generation | Whichever provider the LLM gateway selects (`LLM_PROVIDER_ORDER`; Ollama `llama3.1:8b` locally) | `llm_gateway.py`, called with `purpose="season_summary"` |
| Vector store + embeddings | ChromaDB **persistent** client at `data/rag/chroma` (`CHROMA_PATH`), collection `f1_season_chunks`, Chroma's default embedding function | `season_simulator.py` |
| Retrieval corpus | Wikipedia season pages (`wikipedia-api`), chunked by section (~1,200 chars, 200 overlap, references dropped), fetched once per season and kept; the top 5 chunks for the season go into the prompt as numbered excerpts | `season_simulator.py` |
| Optional telemetry source | `fastf1` for qualifying-gap data in head-to-head (off by default) | `routers/head_to_head.py`, `ENABLE_FASTF1_QUALI_GAP` |

---

## How it works

**1. Data load.** `load_data()` in `f1_data.py` reads the six datasets
(`results`, `races`, `drivers`, `seasons`, `constructors`, `driver_standings`)
out of the configured database with `pd.read_sql_table`, and is wrapped in
`lru_cache(maxsize=1)` so the frames are loaded once per process. If any table
is missing or empty the loader raises, the exception is caught, a warning is
logged, and the same six frames are read from the seed CSVs instead — the app
always boots. `load_constructor_standings()` reads `constructor_standings` the
same way but on its own, so a database seeded before that table existed still
serves everything else from SQL.

**2. Re-scoring.** `scoring.adjust_points(results_df, rules, races=...)` copies
the results frame and awards the *i*-th value of the chosen scale to entrants
**classified** in position *i*. Classification is read from `positionText`, which
is numeric only for cars that finished — `positionOrder` is Ergast's sort key and
every entrant has one, retirements included. On top of the positional scale it
applies the fastest-lap point, sprint payouts, half points and shared-drive
splitting; see [Scoring model and known limitations](#scoring-model-and-known-limitations).
This operates on the real finishing order of every race ever run, so a 6-deep
1950s scale and a 10-deep modern scale produce genuinely different championships
rather than a linear rescale.

**3. Enrichment.** The adjusted results are merged with `drivers` (names),
`constructors` (team name) and `races` (`year`, race name, `round`), producing
one tidy frame keyed by driver, constructor and race.

**4. Standings.** `calculate_standings()` filters to the requested season, sums
`adjusted_points` per driver, and orders them by points and then by FIA
countback — most wins, then most second places, and so on down to P10 — so a tie
is resolved by a rule rather than by whatever order the `groupby` emitted.
Each driver is then attributed to their most frequent constructor that season
(modal count of appearances), so mid-season team changes don't split a driver's
row.

**5. Charts.** Four Plotly figures are built server-side and returned as JSON in
the same response: the **title fight** (drivers within 10% of the champion, or
the runner-up if nobody qualifies), **cumulative points** race by race,
**points distribution** across the field, and **constructors' cumulative
points**. The browser rehydrates them with Plotly.js.

**6. Other views.** `/head-to-head` compares two drivers across a season (with
Redis or database-backed caching, and optional `fastf1` qualifying gaps);
`/race-detail` drills into a single race's results.

**7. Drivers.** `/drivers` is a page of all-time records — titles, points, wins,
podiums, poles, rates, single-season bests, teammate dominance and streaks —
with every season since 1950 rescored under the chosen system (or left as
officially awarded). `/drivers/{driverRef}` is a career page in the style of
Basketball-Reference: a season-by-season table (bold where the driver led the
field, title seasons highlighted, official and rescored points side by side,
career totals) whose years expand into race logs, career rates, teammate
head-to-heads, a career comparison against anyone they raced, and charts.

History does not change, so these numbers are not recomputed per request.
`driver_stats.py` computes them one season at a time, and `driver_stats_store.py`
keeps each **(points system, season)** block in the app database
(`driver_season_stats`, `teammate_battles`) next to the fingerprint it was built
from (`stats_digest`): a hash of that season's own races, results and standings,
whether that season is over, the system's rules and `STATS_VERSION`. On the first Drivers request after a
restart only blocks whose fingerprint changed are recomputed — importing 2027
computes 2027, changing a rule in `scoring.py` recomputes that system, and
everything else is read back as it was. A full build of every season under every
system takes about 7 seconds; `python scripts/build_driver_stats.py` does it
ahead of time.

A title is only awarded for a season that is over: every listed race has results
and, where `import_jolpica.py` recorded the calendar length, every planned round
is there. Seasons without a recorded length count as over once their calendar
year has ended. Until then the standings show a leader, not a champion, and the
race-notes index says the same.

**8. Constructors.** `/constructors` is the team counterpart of the Drivers page:
all-time and single-season leaderboards (titles, wins, poles, podiums, one-twos,
points, win rates, title margins) and a grid of every team that raced.
`/constructors/{constructorRef}` is a team's history: a season table, newest
first, with the constructors' championship position as a medal badge, points,
the line-up (the two drivers with the most starts, the higher championship
finisher first, each with their own drivers' championship position, ★ for a
champion), and wins / poles / podiums with a bar for their share of the season's
races; each year opens into every car's grid and result per race. Charts and a
table of everyone who drove for the team (with the titles they won in its car)
follow. Official points and positions come from the final-round
`constructor_standings`, so the championship starts in 1958 and keeps the
best-car-only scoring before 1979 and exclusions such as McLaren's in 2007; a
rescoring counts every car's points in every season from 1950.
`constructor_stats.py` computes all seasons in one pass (well under a second per
points system) and the router caches the result per loaded dataset.

**9. AI season report.** `POST /api/simulate-season` repeats steps 2–5, then
hands the standings and chart JSON to `season_simulator.py`, which fetches the
season's Wikipedia page, stores it in the ChromaDB `f1_seasons` collection,
queries it for relevant context, scrapes up to five season images, prompts
`llama3.1:8b` through Ollama's `/api/generate`, and assembles a ReportLab PDF
(summary, standings table, rasterised charts, images) written to `exports/` and
streamed back as a file download. Expect roughly 30–60 seconds.

**10. Cross-cutting.** Every request passes through the middleware stack (error
handling → logging → rate limiting → security headers), and per-route metrics
are recorded for the Prometheus scrape at `/metrics`.

---

## Scoring model and known limitations

Re-scoring a season is not just "look up the finishing position in an array".
Formula 1's rules carry modifiers that change championship totals, and a few
that this app deliberately does not model. Everything below is implemented in
[`scoring.py`](scoring.py) and covered by [`tests/test_points.py`](tests/test_points.py).

### What is modelled

| Rule | How |
|---|---|
| **Only classified finishers score** | Points are awarded on `positionText`, which is numeric only for cars that were classified. `positionOrder` is Ergast's sort key and *every* entrant gets one — 338 rows in this dataset have `positionOrder ≤ 10` with a null `position` (1957 Monaco, P7 with an engine failure, among them) |
| **Retirements, disqualifications, non-starters** | `R`, `D`, `E`, `W`, `F`, `N` in `positionText` all score zero. A disqualification does not promote the cars behind it; the published classification is scored as published |
| **Shared drives** | In the 1950s a driver could hand his car to a team-mate and both were classified in the same position — the 1955 Argentine GP has three cars at P2 and three at P3. That position's points are split between them, as the FIA did. What-If keeps such a car together: removing one of its drivers leaves the car where it finished, and the others split its points |
| **Fastest lap** | One point where the system defines it (2019–2024), only if the driver was classified in the top ten. Ergast records it as `rank == 1`, a column populated from 2004 onwards |
| **Half points** | The six races stopped before 75% distance: 1975 Spain, 1975 Austria, 1984 Monaco, 1991 Australia, 2009 Malaysia, 2021 Belgium. There is no scheduled-lap-count column in the data, so this is an explicit list rather than a derived rule |
| **Tie-breaks** | FIA countback: points, then count of wins, then seconds, then thirds, down to P10 |
| **Sprint races** | The scoring supports them and the modern system declares the 8-7-6-5-4-3-2-1 payout — but **no sprint dataset ships with this repo** (see below) |

### What is not modelled

- **Sprint results are missing from the data.** `races.csv` has a `sprint_date`
  for 18 rounds, but there is no sprint results table to score. 2021–2024 totals
  are therefore short by the sprint points those drivers actually scored.
  `scoring.adjust_points()` accepts a `sprint_results` frame and will score it if
  you supply one.
- **Dropped scores.** From 1950 to 1990 only a driver's best *n* results counted
  towards the title, and *n* varied year to year. Every round is counted here, so
  pre-1991 totals are the raw ones. This is why 1988 comes out Prost 105, Senna
  94 — the correct *raw* totals — while the championship was actually Senna's
  under best-11.
- **2014's double-points finale.** Abu Dhabi 2014 paid double. Not applied.
- **The 1950s fastest-lap point**, which was shared between drivers who set
  identical times, and the Indianapolis 500 rounds counted towards the
  championship from 1950 to 1960.
- **Ineligible entrants.** A handful of races mixed in cars not eligible for
  championship points — Formula 2 entries in the 1960s German GPs, most notably.
  Seven rows across 1961–1990 disagree with the official points column for this
  reason.
- **Constructor championship rules**, which have their own history of counting
  only the best-placed car per team.

### How closely this tracks reality

The test suite scores whole eras of `results.csv` and compares against Ergast's
own `points` column, which is the figure the FIA awarded:

| Era | Rows | Disagreements |
|---|---|---|
| 1991–2002 | 4,817 | **0** |
| 2003–2009 | 2,534 | **0** |
| 2010–2018 | 3,877 | 10 — all of them the 2014 double-points finale |
| 2019–2024 | 2,559 | 1 — the 2024 Monaco GP has no fastest-lap data in the dataset |
| 2025–2026 | 985 | **0** — imported from Jolpica, scored under `modern_no_fl` |
| 1961–1990 | 10,742 | 7 — ineligible F2 entries |

---

## How to run

### Prerequisites

- Python 3.13 — the interpreter `requirements.txt` is locked for, and the one CI runs
- Optional: Docker + Docker Compose, the easiest way to run Ollama
- Optional: Redis, if you want the head-to-head response cache
- Optional: Ollama with `llama3.1:8b` pulled, for the AI season report

### 1. Install dependencies

```bash
pip install -r requirements.txt
```

`requirements.txt` is a fully pinned lock — every version exact, transitive
dependencies included. `requirements.in` holds the direct dependencies with the
ranges that are actually intended; edit that and regenerate:

```bash
pip install pip-tools
pip-compile requirements.in -o requirements.txt
```

Nothing floats, and CI demonstrated why on its first run: a newer FastAPI renamed
router internals, `prometheus-fastapi-instrumentator` broke against it, and every
health-probe test failed on a commit that changed no application code.

### 2. Build the data

```bash
cp .env.example .env              # optional: every setting has a default
python scripts/fetch_data.py --fetch   # the CSVs into data/ (local-only, never in git)
python -m lake.build              # bronze / silver / gold into data/warehouse.duckdb
```

There is no database server to run. The app reads `data/warehouse.duckdb`,
or the CSVs directly when the warehouse has not been built. The SQL database
holds only caches and defaults to a local SQLite file; set `DATABASE_URL` to a
PostgreSQL URL to share the caches between instances. MySQL is no longer
supported: a `mysql://` `DATABASE_URL` left in an old `.env` is ignored with a
warning and the SQLite cache is used.

### 3. (Optional) Set up Ollama for the AI report

The model is fixed to `llama3.1:8b`.

Docker:

```bash
docker compose -f docker-compose.ollama.yml up -d
docker exec -it ollama ollama pull llama3.1:8b
curl http://localhost:11434/api/tags        # verify
```

Local install ([ollama.com/download](https://ollama.com/download)):

```bash
ollama pull llama3.1:8b
curl http://localhost:11434/api/tags
```

### 4. Run the app

```bash
python main.py                                        # serves on 0.0.0.0:8000
```

or with reload during development:

```bash
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

Then open <http://localhost:8000>. API docs are at
<http://localhost:8000/api/docs>.

To use a different port, run the `uvicorn` command with `--port 8001` (the
`python main.py` entrypoint hardcodes port 8000).

### 5. Run the tests

Install the git hooks once per clone. They run ruff and a secrets scan
(detect-secrets, against `.secrets.baseline`) on every commit, and CI runs the
same hooks on every push:

```bash
pip install pre-commit
pre-commit install
pre-commit run --all-files
```

```bash
python scripts/fetch_data.py --check   # confirm the CSVs in data/ are intact
ruff check .                           # config in ruff.toml
pytest                                 # ~2 min; scores whole eras of results.csv
```

No database service is required for running tests: `load_data()` reads the
CSVs when the warehouse has not been built, which is the path a fresh clone
actually takes, so testing against it is testing what people run. You can also import `main` directly with no `.env` and no database
to verify that the application boots cleanly.

Tests that read the datasets are marked `@pytest.mark.needs_data`. The data is
local-only, so when `data/` is empty (as in CI) those tests are skipped and the
rest still run; `pytest -rs` lists what was skipped. Locally, with `data/`
filled, every test runs.

### 6. (Optional) Race ML: tyre strategy, predictions, race-notes chat

Everything here runs locally from `data/` and writes into `data/` (never git).

```bash
python scripts/ingest_fastf1.py --years 2018 2019 2020 2021 2022 2023 2024
python -m ml.degradation       # tyre wear model  -> data/models/degradation.*
python -m ml.position_model    # finishing order  -> data/models/position.*
python -m ml.outcome_model     # win/podium/points odds -> data/models/outcomes.*
python -m ml.race_rag          # race-notes index -> data/rag/index.joblib (after the two above)
```

- **Tyre store** (`ml/tyre_store.py`). The free source rebuilds stints, tyre age
  and pit loss from `lap_times.csv` plus pit-stop laps from the public Jolpica
  API. It has no compound. `--source fastf1` adds compounds and weather but
  needs an F1 TV account (`F1_USERNAME` / `F1_PASSWORD`); since 2026 FastF1's
  timing data is behind that login.
- **Wear model** (`ml/features.py`, `ml/degradation.py`). Clean laps only (no
  lap 1, in/out laps, safety-car laps or outliers). The target is wear within a
  stint: fuel-corrected lap time (0.05 s per lap of fuel) minus the stint's
  first clean laps. Gradient boosting and a linear model are both scored on the
  latest season, unseen in training, and the better one is saved. On the free
  data the linear model wins (about 0.91 s/lap against 0.95 s): without
  compounds, a wear rate per circuit does not carry over from year to year.
- **Strategy optimiser** (`ml/strategy.py`). Costs every 1-, 2- and 3-stop plan
  with the wear curve and the race's pit loss (halved for a stop under safety
  car), and scores each finisher's real stops against the best plan. Shown on
  the race page as "Tyre strategy" and "Tyre wear".
- **Position predictor** (`ml/position_model.py`). Predicts the finishing order
  from pre-race facts only: grid, qualifying pace (best lap as % behind pole and
  behind the teammate, from `qualifying.csv`), driver and team form, record at
  the circuit, retirement rate. On the two held-out seasons it is off by 3.37
  places against 3.44 for "finish where you started"; without the qualifying
  features it was 3.41. The grid already says most of it. Shown as "Expected vs
  actual": a past race gets the prediction of a model fitted only on earlier
  seasons (stored with the model when it is trained, so 1990, the first season,
  has none), a race newer than the training data gets the full model's. A model
  saved before this still loads, and the page says it had seen the race.
- **Win, podium and points odds** (`ml/outcome_model.py`). One classifier per
  outcome on the same features (points = a top-ten finish, as scored today).
  Each race's scores are rescaled to its number of places (one winner, three
  podium places), then calibrated with a sigmoid fitted on two seasons the
  classifier never saw, and kept in order (win ≤ podium ≤ points). On the
  held-out 2025–26 seasons the Brier score is 0.0806 against 0.0862 for the
  historical odds of each grid slot; per outcome: win 0.0248 vs 0.0268, podium
  0.0644 vs 0.0644 (no better than the grid), points 0.1524 vs 0.1674.
  Calibration error is 1% (win), 2% (podium) and 3% (points). Isotonic
  calibration was worse: two seasons hold too few winners for a step function.
  Shown as the Win / Podium / Points columns of "Expected vs actual".
- **Race-notes RAG** (`ml/race_rag.py`). One note per race and season (the
  champion, or the leader while the season is under way) written
  from the warehouse (CSV fallback), retrieved by **hybrid search** -- word
  TF-IDF (unigrams + bigrams) and character n-gram TF-IDF fused by reciprocal
  rank, with a year in the question filtering to that season -- and answered by
  the LLM gateway with numbered `[n]` citations. The index records the data
  version it was built from and answers report `stale: true` when the
  warehouse has moved on (`scripts/refresh.py` rebuilds it). In the chat it is
  also offered to the model as the `search_race_notes` tool. Questions about pole, fastest lap, tyres,
  strategy, retirements, podiums or places gained go to it in the chat; with
  no LLM reachable the chat shows the matching notes.

**Keeping it fresh** (`scripts/refresh.py`). One command does the whole loop
after a race weekend: back up the CSVs, `tyre.db` and `models/` to
`data/backups/<timestamp>/` (last 3 kept; a backup is built under a hidden
name and renamed only when complete), import the season from Jolpica, run
`fetch_data.py --check` (and restore the CSVs if it fails), ingest that
season's tyre laps, rebuild the lake, then retrain whatever has new input data.
Each artifact's inputs are fingerprinted, so unchanged data skips training.
`import_jolpica.py` exits 3 when there is nothing new, so a crash (exit 1) is
treated as a failure and the CSVs are restored.

**Safe writes** (`safe_io.py`). Every file the pipeline writes (the source CSVs,
Kaggle downloads, models, metrics, the RAG index, the warehouse, manifests,
GCS downloads) is written to a temp file beside the target, flushed to disk and
swapped in with `os.replace`, so a crash leaves the old file intact and the app
never reads half a file. On Windows the swap is retried while another process
has the target open.

```bash
.venv/Scripts/python scripts/refresh.py               # current season
.venv/Scripts/python scripts/refresh.py --no-import   # retrain on what is already in data/
.venv/Scripts/python scripts/refresh.py --force       # retrain everything, bypass the gate
```

Run it with the app's own environment: a model pickled by one scikit-learn
version often cannot be loaded by another, so the script stops if the installed
scikit-learn differs from the `requirements.txt` pin (`--any-sklearn` overrides).

Every artifact is recorded in `data/models/manifest.json`: training time, git
SHA, Python and scikit-learn versions, data fingerprint, and holdout error next
to its baseline (`ml/registry.py`). A retrained model goes live only if it
beats its baseline and is no more than 5% worse than the live model; otherwise
it is saved as `<name>.candidate.joblib` for inspection. The app reloads a
model or index when its file changes, so no restart is needed. The data never
leaves this machine, so schedule this locally (e.g. Windows Task Scheduler,
Mondays), not in GitHub Actions.

### Using the app

1. Pick a season from the dropdown.
2. Pick a points system — Modern, Classic, Pre-1991, or Custom
   (e.g. `10, 8, 6, 4, 3, 2, 1`).
3. Click **Calculate Standings** for the recalculated table and charts.
4. Optionally click **Simulate Season** to generate the AI PDF report (30–60s;
   requires a reachable Ollama server).
5. Open **Drivers** for all-time records under any points system, and click a
   name for that driver's career page.
6. Open **Constructors** for team records, and click a team for its season-by-season
   history with line-ups.

### API endpoints

Race ML (local data and models; each returns `{"available": false, "reason": ...}` when they are missing):

- `GET /api/race/{race_id}/strategy`: optimal pit plan, alternatives, each finisher's time lost to strategy, wear curve.
- `GET /api/race/{race_id}/prediction`: predicted vs actual finishing order.


| Method | Path | Description |
|---|---|---|
| `GET` | `/` | Main application page |
| `GET` | `/head-to-head` | Head-to-head comparison page |
| `GET` | `/race-detail` | Race detail page |
| `GET` | `/drivers` | All-time records page |
| `GET` | `/drivers/{ref}` | Driver career page |
| `GET` | `/constructors` | Constructor records page |
| `GET` | `/constructors/{ref}` | Constructor history page |
| `GET` | `/api/seasons` | All available seasons |
| `GET` | `/api/points-systems` | Predefined points systems |
| `POST` | `/api/calculate-standings` | Recalculated standings next to the real result (points, position, wins, podiums, team colour), race winners and charts for a season |
| `GET` | `/api/races?season=` | Races in a season |
| `POST` | `/api/race-results` | Detailed results for one race |
| `GET` | `/api/drivers` | Drivers, optionally filtered by season |
| `GET` | `/api/head-to-head` | Season head-to-head stats for two drivers |
| `GET` | `/api/h2h-wikipedia` | Offline driver summaries for a head-to-head |
| `GET` | `/api/race/{race_id}` | Race detail by race ID |
| `GET` | `/api/export/standings.csv?season=&points=` | Recalculated standings as a CSV download (`points` optional, comma-separated) |
| `GET` | `/api/export/race/{race_id}.csv` | Race classification as CSV |
| `GET` | `/api/export/race/{race_id}/prediction.csv` | Predicted vs actual finishing order as CSV |
| `GET` | `/api/driver-records?system=` | All-time leaderboards; `system` is `official` or a `/api/points-systems` key |
| `GET` | `/api/driver/{ref}?system=` | Career profile: season rows, totals, teammates, rivals |
| `GET` | `/api/driver/{ref}/season/{year}` | One driver's race log for a season, with the teammate's result |
| `GET` | `/api/driver/{ref}/versus/{other}` | Career head-to-head against any driver |
| `GET` | `/api/constructor-records?system=` | All-time constructor leaderboards |
| `GET` | `/api/constructors` | Every team that raced: years, races, colour |
| `GET` | `/api/constructor/{ref}?system=` | Team history: season rows with line-ups, totals, every driver |
| `GET` | `/api/constructor/{ref}/season/{year}` | Every car's grid and result per race for one season |
| `POST` | `/api/simulate-season` | AI season report, returned as a PDF |
| `GET` | `/health`, `/ready`, `/live`, `/health/detailed` | Health and readiness probes |
| `GET` | `/metrics` | Prometheus exposition |
| `GET` | `/api/docs`, `/api/redoc`, `/api/openapi.json` | API documentation |
| `GET` / `POST` | `/mcp/sse`, `/mcp/messages/` | FastMCP Server-Sent Events (SSE) endpoints |
| `POST` | `/api/chat` | AI assistant: the model calls the FastMCP tools; returns engine-rendered `data_markdown`, grounded `commentary`, `tool_calls` and `data_version` |
| `GET` | `/api/lineage` | Lineage graph of a data version (`?node=` for one table's upstream) |


```python
import requests

# Available seasons
requests.get("http://localhost:8000/api/seasons").json()

# 2023 under the default Modern points system
requests.post("http://localhost:8000/api/calculate-standings",
              json={"season_year": 2023})

# 2023 under a custom scale
requests.post("http://localhost:8000/api/calculate-standings",
              json={"season_year": 2023, "points_system": [10, 8, 6, 4, 3, 2, 1]})
```

### Model Context Protocol (FastMCP) integration

The application includes a [FastMCP](https://github.com/jlowin/fastmcp) server (`mcp_server.py`) that surfaces the championship calculation engine to AI agents (Claude Desktop, Cursor, Antigravity, ChatGPT, etc.).

#### Available Tools

| Tool | Arguments | Description |
|---|---|---|
| `calculate_championship_standings` | `season_year: int`, `points_system: list[int] \| None`, `top_n: int` | Recalculate any F1 season (1950–present) with custom points and FIA countback tie-breaking. |
| `get_driver_head_to_head` | `driver1: str`, `driver2: str`, `season: int \| None` | Compare two drivers head-to-head (wins, podiums, poles, avg finish, races finished ahead, qualy head-to-head). Accepts surnames, full names, or driver IDs. |
| `get_race_results` | `season_year: int`, `round_or_name: int \| str` | Classified results, retirements, points, and lap times for any Grand Prix. |
| `list_points_systems` | None | Lists historical F1 scoring systems and era regulations. |
| `get_season_races` | `season_year: int` | Race calendar and round schedule for a season. |

#### Resources & Prompts

- **Resources**: `f1://seasons` (catalog of available seasons), `f1://points-systems` (JSON of historical points eras).
- **Prompts**: `compare_championship_eras(season, alternate_system_name)` (structured prompt for LLM historical analysis).

#### Connecting an AI assistant

**Local stdio** (e.g., Claude Desktop, Cursor, Antigravity):
```json
{
  "mcpServers": {
    "f1-points": {
      "command": "python",
      "args": ["-m", "mcp_server"],
      "cwd": "/path/to/F1_points_application"
    }
  }
}
```

**Remote SSE** (deployed on Cloud Run):
- **SSE URL**: `https://<service-url>/mcp/sse`
- **Messages URL**: `https://<service-url>/mcp/messages/`

### Google Cloud Platform (GCP) Architecture & Services

> 📖 **Comprehensive Guide:** For full architectural details, service roles, IAM security policies, cost optimizations, and deployment diagrams, see the dedicated [Google Cloud Platform (GCP) Architecture & Role Guide](GOOGLE_CLOUD.md).

The repository supports **Google Cloud BigQuery** as a serverless analytical data warehouse for historical F1 data, and **Google Cloud Storage (GCS)** for persistent report retention and secure v4 Signed URLs.

#### Publishing the lake to BigQuery (recommended)

The analytics path is **CSV → Parquet lake → DuckDB warehouse → BigQuery**.
`lake/bigquery.py` loads the current data version's own Parquet files, so
BigQuery and the local warehouse never disagree for a version:

```bash
python -m lake.bigquery --project my-gcp-project-id --dry-run   # list what would load
python -m lake.bigquery --project my-gcp-project-id             # staging -> f1_points, marts -> f1_points_marts
python -m lake.build --publish-bigquery --project my-gcp-project-id  # build, then publish
```

Each table is loaded from Parquet with `WRITE_TRUNCATE`, labelled
`data_version=<id>`, and skipped on re-runs when it is already at that version
(`--force-publish` reloads). Every publish is appended to
`f1_points._data_versions` and added to the version's lineage graph, so
`GET /api/lineage?node=bigquery:<project>.f1_points_marts.race_results` traces
a BigQuery table back to the source CSVs. `BIGQUERY_LOCATION` (default `EU`)
sets the dataset region.

#### Seeding BigQuery from CSVs (legacy)

`scripts/seed_bigquery.py` creates the BigQuery dataset (`f1_points`), builds strongly-typed tables with clustering (`raceId`, `driverId`, `constructorId`), and loads the datasets:

```bash
# Validate schemas and row counts locally without cloud credentials
python scripts/seed_bigquery.py --dry-run

# Seed into BigQuery using Application Default Credentials (ADC) or GCP_PROJECT_ID
python scripts/seed_bigquery.py --project my-gcp-project-id --dataset f1_points

# Overwrite / truncate existing tables
python scripts/seed_bigquery.py --force
```

#### Application Fallback Sequence

When `BIGQUERY_DATASET` is set in the environment, `load_data()` queries BigQuery directly. If BigQuery is unconfigured or unreachable, it falls back gracefully:
1. **Google Cloud BigQuery** (if `BIGQUERY_DATASET` is configured)
2. **DuckDB warehouse** (`data/warehouse.duckdb`, built by `python -m lake.build`; `USE_WAREHOUSE=false` skips it)
3. **Seed CSV files** (local files in `data/`, never in git)

#### Google Cloud Storage (GCS) Integration

In cloud environments such as Cloud Run, container filesystems are ephemeral (in-memory tmpfs) and vanish when instances scale to zero. To ensure generated PDF season reports are permanently retained and fast to download, the application integrates directly with Google Cloud Storage:

- **Automatic Upload & Caching**: When `POST /api/simulate-season` runs, pre-existing reports in GCS (`gs://<bucket>/season_reports/F1_Season_<year>_<system>_<key>.pdf`) are returned instantly without expensive LLM re-generation (bypassable with `"force_regenerate": true`). `<key>` hashes the full scoring rules and the season's data, so two custom systems never share a report and an in-progress season gets a new one after each import. A report whose AI summary failed is returned but never cached. Newly generated PDFs are uploaded to GCS asynchronously.
- **Time-Limited Signed URLs**: `GET /api/reports/{filename}/url` issues v4 Signed URLs allowing direct, secure browser downloads from Google Cloud Storage without proxying megabytes through the web container.
- **Report Inventory & FastMCP**: `GET /api/reports` and MCP tools `list_available_season_reports` / `get_season_report_url` allow users and AI assistants to discover and download stored reports.
- **CLI Sync Utility**:
  ```bash
  # Check bucket accessibility
  python scripts/sync_gcs.py --check-bucket

  # Sync all locally generated reports to GCS
  python scripts/sync_gcs.py --upload-reports

  # Backup raw F1 datasets to gs://<bucket>/datasets/
  python scripts/sync_gcs.py --upload-datasets

  # List remote stored reports
  python scripts/sync_gcs.py --list-reports
  ```

#### Taking Full Advantage of Google Cloud Platform (GCP)

1. **Vertex AI (Gemini 2.0 Flash) for Season Simulation**:
   - Replaces the local Ollama `llama3.1:8b` dependency with Google's Gemini Flash.
   - Reduces summary generation latency from ~45 seconds to ~1.5 seconds with serverless pay-per-token pricing, removing the need for costly GPU VMs ($200+/month).
2. **Cloud Storage (GCS) for PDF & Telemetry Storage** *(Implemented)*:
   - Persistent bucket archiving, report caching, and time-limited Signed URLs via `gcs_storage.py`.
3. **Looker Studio BI Dashboards**:
   - Native zero-code connectivity to BigQuery tables (`f1_points.results`, `f1_points.races`) allows building live interactive championship and telemetry dashboards.
4. **BigQuery ML**:
   - Train machine learning models directly inside BigQuery using SQL (e.g., logistic regression or boosted trees predicting race winners based on qualifying grid, constructor, and circuit).
5. **Cloud Memorystore for Redis**:
   - Connects to the application's existing Redis cache via Serverless VPC Access for high-speed head-to-head calculations across autoscaled Cloud Run instances.

### Configuration

Every variable has a working default for local development. Copy `.env.example`
to `.env` and adjust.

| Variable | Default | Description |
|---|---|---|
| `ENVIRONMENT` | `development` | `development`, `staging`, or `production` |
| `API_VERSION` | `1.0.0` | Version reported in the OpenAPI schema |
| `APP_VERSION` | `1.0.0` | Version reported by the health endpoints |
| `DATABASE_URL` | `sqlite:///cache.db` | Cache database (head-to-head answers, driver stats). SQLite or PostgreSQL/Supabase; MySQL URLs are ignored with a warning |
| `CACHE_DB_URL` | — | Fallback used if `DATABASE_URL` is unset |
| `GCP_PROJECT_ID` | — | Google Cloud project ID for BigQuery & GCS integration |
| `BIGQUERY_DATASET` | — | BigQuery analytical dataset (e.g. `f1_points`); also the default target of `python -m lake.bigquery` |
| `BIGQUERY_LOCATION` | `EU` | Region for datasets `lake.bigquery` creates |
| `GCS_BUCKET_NAME` | — | GCS bucket name for archiving simulation reports and signed URLs |
| `GCS_SIGNED_URL_EXPIRATION_MINUTES` | `60` | Duration in minutes before generated GCS signed URLs expire |
| `DATA_DIR` | `data` | Directory holding every dataset (seed CSVs, lap times, tyre.db); relative paths are from the repo root |
| `REDIS_URL` | `redis://localhost:6379/0` | Optional Redis cache for head-to-head responses |
| `H2H_CACHE_TTL_SECONDS` | `3600` | Age at which a cached head-to-head answer is refused, in both Redis and SQL |
| `ENABLE_RATE_LIMITING` | `true` | Toggle the general rate limiter (Redis-backed when `REDIS_URL` is reachable) |
| `RATE_LIMIT_MAX_KEYS` | `50000` | Cap on live counters the in-memory fallback keeps before evicting |
| `RATE_LIMIT_PER_MINUTE` | `60` | Requests per minute per client |
| `RATE_LIMIT_PER_HOUR` | `1000` | Requests per hour per client |
| `RATE_LIMIT_BURST` | `10` | Max requests per second per client |
| `TRUSTED_PROXIES` | *(empty)* | Comma-separated IPs/CIDRs whose `X-Forwarded-For` the rate limiter will believe. Empty means the header is ignored entirely |
| `LOG_FORMAT` | `json` in production, else `text` | `json` writes one JSON object per line (method, path, status, duration_ms, request_id, ...) for Cloud Logging |
| `ENABLE_CHAT_AGENT` | `true` | Let the model call the MCP tools in `/api/chat`; `false` keeps only the keyword rules |
| `CHAT_AGENT_MAX_STEPS` | `4` | Model turns per chat message in the tool-calling loop |
| `ENABLE_AI_RATE_LIMITING` | `true` | Toggle the stricter limits on the AI endpoints (`/api/chat`, `/api/simulate-season`) |
| `AI_RATE_LIMIT_PER_MINUTE` | `5` | AI requests per minute per client |
| `AI_RATE_LIMIT_PER_DAY` | `50` | AI requests per day (UTC) per client |
| `AI_RATE_LIMIT_GLOBAL_PER_DAY` | `1000` | AI requests per day across all clients, a cap on model cost. Shared across instances through Redis when it's reachable |
| `CORS_ORIGINS` | `*` | Comma-separated allowed origins. Credentials are only enabled for non-wildcard origins |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Ollama server used by `/api/simulate-season` |
| `ENABLE_FASTF1_QUALI_GAP` | `false` | Opt-in: fetch per-driver-pair qualifying telemetry via `fastf1` for `/api/head-to-head`. Adds external network calls and can slow responses |

### Troubleshooting

- **`DATABASE_URL points at MySQL, which is no longer supported`** — remove
  `DATABASE_URL` from `.env` (the caches then use `cache.db`) or point it at
  PostgreSQL.
- **`DuckDB warehouse load failed … falling back to the CSVs`** — the warehouse
  file is missing tables or unreadable; rebuild it with `python -m lake.build`.
- **Ollama connection refused** — the server isn't running or `OLLAMA_BASE_URL`
  is wrong. Verify with `curl http://localhost:11434/api/tags`. The first
  generation is slow while the model warms up.
- **No images in the PDF** — normal for older seasons where Wikipedia has limited
  imagery.
- **Port 8000 already in use** — run via
  `uvicorn main:app --port 8001` instead of `python main.py`.

See [`SETUP_AI_FEATURE.md`](SETUP_AI_FEATURE.md) for more detail on the AI
season-report feature.

---

## Deployment

Deploy the [`Dockerfile`](Dockerfile) to [Cloud Run](https://cloud.google.com/run)
using the Google Cloud SDK (`gcloud`) and Docker. The container runs with no `DATABASE_URL`,
the same seed-CSV fallback path tested locally, so there is no Cloud SQL instance to
provision or pay for. `--min-instances=0` scales to zero between requests
(free at low traffic) and `--max-instances=2` caps the ceiling so a traffic
spike can't run past the free tier unnoticed.

Deployment steps:

1. Create (or pick) a GCP project and enable billing. Enable the Cloud Run
   and Artifact Registry APIs:
   ```bash
   gcloud services enable run.googleapis.com artifactregistry.googleapis.com
   ```
2. Create the Artifact Registry repository to hold the container images:
   ```bash
   gcloud artifacts repositories create f1-points \
     --repository-format=docker --location=<GCP_REGION>
   ```
3. Authenticate Docker with Artifact Registry:
   ```bash
   gcloud auth configure-docker <GCP_REGION>-docker.pkg.dev --quiet
   ```
4. Build and push the container image:
   ```bash
   docker build -t <GCP_REGION>-docker.pkg.dev/<GCP_PROJECT_ID>/f1-points/app:latest .
   docker push <GCP_REGION>-docker.pkg.dev/<GCP_PROJECT_ID>/f1-points/app:latest
   ```
5. Deploy to Cloud Run:
   ```bash
   gcloud run deploy f1-points-calculator \
     --image=<GCP_REGION>-docker.pkg.dev/<GCP_PROJECT_ID>/f1-points/app:latest \
     --region=<GCP_REGION> \
     --allow-unauthenticated \
     --min-instances=0 \
     --max-instances=2 \
     --memory=512Mi \
     --cpu=1 \
     --timeout=60s \
     --concurrency=40
   ```

---

## License

MIT.

## Contributing

Issues, feature requests and pull requests are welcome.
