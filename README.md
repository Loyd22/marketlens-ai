# MarketLens AI

**AI-Powered Gold (XAU/USD) Trading Research & Decision Support System**

## Overview

MarketLens AI is a personal-use, locally hosted research and decision-support application for Gold (XAU/USD). It is being developed incrementally as a complete, maintainable trading research platform and as an AI/software engineering portfolio project.

The system is being built to combine historical market data, technical indicators, economic news, evidence-backed AI research, strategy backtesting, and machine learning experiments.

The goal is to help users make informed trading decisions through reliable data, deterministic calculations, and structured AI-assisted research.

**MarketLens AI does not execute live trades automatically.**

**Current development status:** Phases 1–7 implemented. Phase 7 — Economic News & Market Context passed the reported full-system verification with documented provider coverage limitations; final phase documentation and handoff are in progress. Phase 8 — AI Research Foundation is next after closure.

> **Implemented:** FastAPI and React/Vite foundations; local PostgreSQL and Alembic; historical Dukascopy ingestion, normalization, transactional persistence, revisions, idempotency, downloader CLI, leases, recovery, and auditing; read-only market-data query APIs; TradingView Lightweight Charts; timeframes and older-candle pagination; one-command local startup; dashboard historical refresh registration, dedicated worker, progress monitoring and active-operation lookup; market-data status, estimated freshness, and error/retry UX; deterministic SMA, EMA, RSI, MACD, ATR, confirmed market structure, candidate support/resistance levels, data-quality and warm-up policies, versioned dataset fingerprints, a read-only analysis API, and integrated chart overlays and indicator panes; official economic provider adapters, versioned economic persistence, durable economic refresh operations and separate worker, validated economic context query APIs, provider retrieval history, and the integrated Research Center.
>
> **Planned:** Expanded authorized economic provider coverage, LLM-backed research, LangGraph orchestration, MCP research tools, strategy backtesting, ML forecasting, and integrated research reporting.

## Trading Research Dashboard — Phase 5

The local React research terminal reads historical XAU/USD candles from PostgreSQL. It is a research interface, **not a live quotation terminal or automatic trading system**.

### Implemented Dashboard Capabilities

- Interactive TradingView Lightweight Charts candlesticks with M1, M5, M15, H1, H4, and D1 selectors.
- Financial-series identity selection (instrument, source, feed, and quote type).
- Read-only FastAPI candle queries, latest-candle navigation, and incremental older-history pagination.
- A historical refresh panel with bounded UTC date-range requests (inclusive start; exclusive end; up to seven calendar days per dashboard request).
- Persistent operation registration and status polling, a separate local download worker, and an API to discover active operations after page reload.
- Conflict protection against overlapping active registrations; deliberate reimports still use the established idempotent ingestion behavior.
- **Update Historical Data** to register a download and **Refresh Chart** to reload already-stored candles without contacting Dukascopy.
- Metadata for the latest stored complete candle, unverified coverage, estimated freshness, and regular market-session status.
- Loading, empty-data, error, retry, and responsive-layout states.

### Market Data Read Flow

```text
React Markets Workspace
    -> FastAPI GET /api/v1/market-data/series or /candles
    -> MarketDataQueryService -> Read-only repositories
    -> PostgreSQL canonical candles
    -> Validated API response (decimal prices serialized as strings)
    -> Display-only conversion -> TradingView Lightweight Charts
```

Prices remain decimal-safe in persistence and API responses; conversion to JavaScript numbers occurs only at the visualization boundary. The API identifies the source and quote type for every financial series.

### Historical Refresh Flow

```text
Update Historical Data (React)
    -> POST /api/v1/market-data/ingestion-operations
    -> Validate and persist pending operation in PostgreSQL
    -> Separate historical refresh worker polls pending work
    -> Existing Phase 4 coordinator, ingestion service, Dukascopy adapter
    -> Normalize, validate, and persist candles and progress atomically
    -> React polls GET /ingestion-operations/{operation_id}
    -> Completed operation triggers a fresh candle query
    -> Chart displays stored candles
```

The API does not perform a provider download within the HTTP request. The worker only processes jobs while its local process is running. An active-operation discovery endpoint (`GET /api/v1/market-data/ingestion-operations/active`) supports browser reload recovery. Pending, running, and paused operations are stored in PostgreSQL; restoration is based on persisted state rather than browser storage.

### Dashboard Actions

| Action | Behavior |
|---|---|
| **Update Historical Data** | Register a bounded historical download for the selected series/timeframe and UTC interval. |
| **Refresh Chart** | Reload already-stored candles from PostgreSQL; does **not** register a new download. |
| **Retry Operation Check** | Retry discovery/status lookup after a connectivity or validation issue. |
| **New Refresh** | Reset a finished operation's UI so another range can be requested. |
| **Timeframe / Series Selection** | Query a different stored financial series or candle timeframe. |
| **Older History** | Load older stored candles with exclusive pagination. |
| **Latest Candles** | Navigate back to the newest loaded chart records. |

### Freshness, Coverage, and Limitations

- The latest stored candle is the most recent complete record **in the database**, not necessarily the latest provider candle.
- Estimated freshness uses timeframe-dependent tolerances and regular Dukascopy gold-session assumptions. The displayed session status and age classification are distinct.
- Daily-candle freshness, exceptional trading holidays, ad hoc market closures, and verified provider delays are **not** fully modeled.
- Coverage is explicitly **unverified**: a recent candle does not prove every expected trading interval exists.
- Market data is historical/delayed; this phase does not implement continuous scheduled downloads, a real-time broker feed, or live execution.
- A stopped local worker cannot process newly registered downloads until restarted; provider failures and rate limits require investigation.
- Full multi-year or ten-year data availability and long-running unattended backfills have not been established. Use the Phase 4 planner/CLI for larger supervised historical plans.

## Implemented Market Data Capabilities

- Retrieve historical XAU/USD BID candles through the Dukascopy provider adapter.
- Support M1, M5, M15, H1, H4, and D1 timeframes.
- Validate and normalize market data into UTC-aligned candles with exact decimal financial values.
- Persist canonical candles, import attempts, and revision history transactionally.
- Register durable historical operations and contiguous request windows.
- Execute historical windows sequentially using bounded retry policies and request pacing.
- Protect execution ownership using PostgreSQL advisory locks, lease tokens, and heartbeat supervision.
- Reconcile abandoned attempts and resume incomplete operations without repeating committed windows.
- Inspect operation progress and independently audit financial integrity.

The historical downloader supports supervised, bounded imports; Phase 5 adds a separate local worker for dashboard-registered operations. Full ten-year provider availability, complete coverage, and unrestricted unattended downloading have not been established.

## Technical Analysis Engine — Phase 6

Phase 6 converts stored historical candles into deterministic quantitative evidence. The engine is independent of the AI model, does not contact a market-data provider, and does not create trading orders or recommendations.

### Implemented Indicators

| Indicator | Default configuration | Purpose |
|---|---|---|
| SMA | 20 periods | Arithmetic average of closing prices |
| EMA | 20 periods | Moving average with greater weight on recent prices |
| RSI | 14 periods | Momentum measured using Wilder-smoothed gains and losses |
| MACD | 12 / 26 / 9 | Difference between fast and slow EMAs, signal EMA, and histogram |
| ATR | 14 periods | Volatility measured using Wilder-smoothed true range |
| Market structure | 2 left / 2 right candles | Confirmed swing highs/lows, structural direction, and candidate price levels |

EMA uses an SMA seed and a smoothing factor of 2 / (period + 1). MACD is calculated from the fast and slow EMA series; its histogram is the MACD line minus the signal line. ATR measures price-range volatility, not market direction. Indicator outputs are aligned with candle timestamps, and unavailable values are represented explicitly rather than filled with invented values.

The default dashboard enables EMA 20; other implemented indicators and market structure can be enabled through the indicator controls.

### Input Validation, Data Quality, and Warm-Up

- Analyze a single identified market-data series and timeframe using UTC timestamps.
- The requested range is start-inclusive and end-exclusive. The analysis cutoff is bounded by the current server time and requested end.
- Only complete candles eligible at the cutoff are used. Stored input is validated before calculation.
- Preserve source identity and candle revision information; do not combine different providers, quote types, or timeframes.
- Report suspected missing candles, unknown gaps, unverified coverage, and limited warm-up without synthesizing candles or claiming verified session coverage.
- Use historical candles before the requested start to initialize indicators without returning those warm-up candles as output.
- Recommended warm-up targets: SMA period minus one; EMA five times the period; RSI and ATR ten times the period; MACD five times the sum of the slow and signal periods. Shared history also accounts for market structure.
- Limits: 2,000 output candles, 5,000 warm-up candles, 7,000 total input candles, and 10 indicator configurations. Standard periods are constrained to 2–500; MACD signal periods to 2–200, with the fast period smaller than the slow period. At least one indicator or market structure must be requested.
- Insufficient history and empty datasets are handled explicitly. Availability and warnings are part of the result, not silently converted into usable signals.

### Confirmed Market Structure

- Detect swing highs and lows using two neighboring candles on each side.
- Classify confirmed swings as higher highs (HH), higher lows (HL), lower highs (LH), lower lows (LL), or the applicable initial/equal classification.
- Distinguish pivot time from confirmation availability: a swing is available only after the rightmost confirming candle closes.
- Report backend-derived structural direction (bullish, bearish, or undetermined).
- Derive candidate support and resistance levels from confirmed pivots, preserving their source timestamps and availability times.

Candidate levels are historical observations, not guaranteed turning points, validated trading signals, or ranked estimates of strength. Historical chart markers identify pivot locations that were confirmed later. This distinction is important for avoiding look-ahead bias in future backtesting.

### Technical Analysis API

| Method | Endpoint | Responsibility |
|---|---|---|
| POST | `/api/v1/technical-analysis/calculate` | Calculate selected indicators and/or market structure for a bounded historical dataset |

The request includes series identity, timeframe, analysis range, and requested calculations. The response includes timestamp-aligned results, availability, data-quality warnings, market structure when requested, and reproducibility metadata.

The endpoint is **read-only in its effects** despite using POST for the structured calculation request. It does not persist indicator results or modify historical candles. The service reads the dataset in a consistent, read-only PostgreSQL snapshot.

- **200:** Valid analysis response, including supported insufficient-history or no-data results.
- **404:** Requested market-data series does not exist or is inactive.
- **422:** Invalid request or exceeded analysis limits.
- **500:** Invalid stored data, calculation failure, or response construction failure.
- **503:** Database unavailable.

The OpenAPI contract is available locally at [FastAPI documentation](http://127.0.0.1:8000/docs).

### Reproducibility and Dataset Provenance

- Calculation version: `1.0.0`; dataset fingerprint version: `1.0.0`.
- Canonical SHA-256 fingerprints identify the ordered candle data, including series/timeframe identity, UTC timestamps, OHLC values, completeness, and revision numbers.
- The input fingerprint covers calculation inputs, including warm-up history; the output fingerprint covers the selected output candle dataset.
- The frontend checks the output dataset fingerprint against its loaded candles before displaying analysis. A mismatch is not treated as verified analysis.
- Historical data corrections can change fingerprints and calculation results. A fingerprint establishes dataset identity, not market coverage, freshness, or trading validity.

### Dashboard Integration

- Use a bounded range from the latest loaded chart candles, without changing the historical data query or download workflow.
- Display SMA and EMA overlays on the price chart; RSI, MACD, and ATR in separate indicator panes.
- Display confirmed swing markers and candidate support/resistance levels on the price chart.
- Limit candidate overlays to the latest three of each type to reduce chart and sidebar clutter; draw their visible segments no earlier than confirmation availability.
- Expose indicator controls, market-structure status, analysis loading/error states, and dataset verification.
- Reject stale or mismatched analysis responses when the selected dataset changes. The frontend renders backend-calculated indicator values rather than independently implementing the financial formulas.

### Engineering Boundaries

The calculation engine, API/service integration, and frontend are separate responsibilities. Phase 6 uses standard Python numerical operations and the existing backend stack; no separate quantitative service, new external provider, result cache, or analysis-results database migration is required.

Historical/delayed data and unverified coverage remain limitations. Indicator values are not buy/sell instructions; market structure and candidate levels are not a strategy, backtest, or trading-performance evaluation. Phase 7 adds official economic context separately from technical analysis. AI interpretation, automated research, and backtesting remain future phases.

## Economic News & Market Context — Phase 7

Phase 7 extends MarketLens AI with a locally persisted economic research foundation. It is separate from deterministic technical calculations and does not generate trading recommendations or execute orders.

### Implemented capabilities

- Typed economic event, observation, timestamp, provenance, provider, and ingestion contracts.
- Bureau of Labor Statistics (BLS) and Federal Reserve adapter architecture for US economic calendar, observations, and official news.
- Support for CPI, Core CPI, Nonfarm Payrolls, federal funds target range observations, and FOMC announcements when supplied by an authorized provider.
- Stable event and observation identities, versioned schedule/release information, exact Decimal numerical values, and revision history; no fabricated missing forecasts or previous values.
- Durable refresh operations, bounded retrieval units, import attempts, classified outcomes, retry scheduling, transactional persistence, and lease-based ownership/recovery.
- Read-only, consistent PostgreSQL query snapshots and a separate refresh registration API.
- Research Center with economic calendar and news filters, server-side pagination, event/observation details, provenance, revision history, provider status, and refresh controls.
- Refresh registration, active/latest operation discovery, browser restoration, polling, import statistics, and automatic reload of stored data following terminal results.

### Economic providers and data availability

| Source | Adapter scope | Verified operational state (2026-12-30) |
|---|---|---|
| US Bureau of Labor Statistics (BLS) | CPI, Core CPI, employment/NFP, calendar, official release news | Registered but disabled and inactive because required live provider access was restricted. Live release/observation retrieval is not established. |
| Federal Reserve | FOMC calendar, federal funds target range observations, official announcements/news | Configured, registered and active during controlled live verification. Calendar and observation units completed; RSS/news coverage was partial. |

Provider enablement in configuration and database activation are separate. Source initialization registers official definitions without automatically activating them. Historical records remain readable even if the provider is no longer active. Use only free, authorized endpoints within their access terms and usage limits; do not bypass provider restrictions.

HTTP transport uses an official-host allowlist, HTTPS verification, bounded connection/read timeouts, response size limits, per-host pacing, content-type checks, and no hidden HTTP retries. Import execution handles eligible retries and cooldown separately. Provider result coverage is explicit; a successful fetch does not establish full historical coverage, real-time freshness, or the availability of consensus forecasts.

### Economic evidence and timestamp policy

- Release, scheduled, publication, provider-seen and retrieval times are distinct. Preserve minute, second, date-only or unknown precision. Never replace unknown time with a fabricated midnight timestamp.
- Numeric values remain exact Decimal strings across the API and frontend. Observation groups preserve provider, indicator, unit and reference period; missing actual/forecast/previous values remain null.
- Event and observation revisions are append-only; latest retrieved versions are selected by retrieval ordering and stable version IDs. Source provenance, import-attempt identity, and content hashes are retained.
- Calendar and news queries use US Eastern calendar dates, start-inclusive and end-exclusive, with a maximum 366-day window. Event date filtering prioritizes known schedule and then release evidence. A released event with neither timestamp known may fall back to publication evidence, explicitly labeled as publication rather than release time.
- Refresh requests use timezone-aware timestamps normalized to UTC with a maximum duration of 366 days. Future-only data retrieval is limited to eligible calendar units; historical observation/news work is bounded by planning time.
- Retrieval history is evidence about ingestion, not a guarantee of data freshness or complete economic coverage. The current latest-version research view is not a certified point-in-time historical replay. A future backtest or AI research cutoff must explicitly handle publication, retrieval and revision visibility to prevent look-ahead bias.

### Economic Context API

Base path: `/api/v1/economic-context`. The API contract is available at [local Swagger UI](http://127.0.0.1:8000/docs).

| Method | Path relative to base | Responsibility |
|---|---|---|
| GET | `/sources` | Provider configuration, activation, supported capabilities and retrieval history |
| GET | `/events` | Latest stored calendar versions, filters and pagination |
| GET | `/events/{event_id}` | Event details and grouped observations |
| GET | `/events/{event_id}/versions` | Paginated event version history |
| GET | `/observations/{observation_id}/versions` | Paginated observation version history |
| GET | `/news` | Stored official news, category/provider/date filters and pagination |
| POST | `/refresh-operations` | Register or reuse a durable refresh operation without fetching data |
| GET | `/refresh-operations/active` | Discover active operation (null is normal when idle) |
| GET | `/refresh-operations/latest` | Latest persisted operation (null if none) |
| GET | `/refresh-operations/{operation_id}` | Operation progress, units, attempt history and import counts |

Queries use consistent read-only repeatable-read database snapshots. Separate requests may observe different committed snapshots. Pagination defaults to 50 items, with a maximum of 100 and offset bounded to 10,000.

Refresh creation returns HTTP 201; an identical active request can return HTTP 200 with the original operation. Conflicting active ranges return 409, invalid requests 422, missing records 404, invalid internal stored data 500, and unavailable database/provider configuration 503. Static operation discovery routes precede the dynamic ID route.

### Economic refresh execution and Research Center

```text
React Research Center
    -> FastAPI refresh registration
    -> PostgreSQL operation + bounded retrieval units (atomic)
    -> Separate economic ingestion worker claims eligible work
    -> Configured, active provider adapter (HTTP outside write transaction)
    -> Normalize and validate provider batch
    -> Fenced transaction: persist versions, articles and outcome counts
    -> Settle operation or schedule eligible retry
    -> React polls persisted status and reloads stored query results
```

One active economic refresh operation is allowed at a time. Matching requests reuse pending work; conflicting ranges are rejected. Lease ownership, active-attempt constraints, heartbeat renewal, and stale-worker protection prevent competing executions from publishing invalid outcomes. Versions and article identities support repeat retrieval without duplicating identical records; genuinely changed records can create revisions.

Operation and unit states include pending, running, retry_wait, completed, partial and failed. A 100% progress value means all units are terminal, not that coverage is complete. The frontend exposes actual unit outcomes and sanitized attempt information, never lease tokens or worker execution credentials.

The standalone worker is independent of the historical market-data worker. It processes work only while running; stopping it does not discard queued operations. HTTP requests and worker recovery are bounded, but heartbeat supervision cannot forcibly cancel an in-flight synchronous HTTP request.

The Research Center is accessible from the existing Research workspace and the Markets workspace. It uses native Fetch, TypeScript contracts with runtime response validation, request cancellation, stale-response protection, server pagination and bounded polling while active. Financial Decimal strings and source timestamp precision are maintained; external source links are validated and provider content is rendered as text. No model integration, agent orchestration, MCP tools, backtesting or live order execution is introduced in Phase 7.

## Planned Features
- Expand authorized economic coverage, including live BLS CPI/NFP release data and reliable consensus forecasts when available; retain explicit coverage and provenance limitations.
- Orchestrate structured, evidence-backed research with LangGraph and the OpenAI API.
- Expose approved, read-only research capabilities through MCP.
- Execute AI research jobs and generate validated research reports (the persistence foundation already exists).
- Backtest trading strategies using reproducible historical data and realistic execution assumptions.
- Experiment with ML price forecasts using chronological validation and baseline comparisons.
- Independently audit market-session coverage, missing candles, provider freshness, and exceptional closures; the dashboard currently provides a limited freshness estimate.

**Future enhancement:** Optional real-time broker data, potentially through MetaTrader 5. Automated live trading remains outside the project scope.

## Technology Stack

| Layer | Technology | State |
|---|---|---|
| Frontend | React, TypeScript, Vite | Implemented — trading terminal, technical analysis and Research Center (Phases 5–7) |
| Frontend quality | ESLint, Vitest, Testing Library | Implemented — frontend regression, lint/build and browser verification (Phase 7) |
| Charting | TradingView Lightweight Charts | Implemented — candlesticks (Phase 5), indicator overlays and panes (Phase 6) |
| Backend | Python 3.12, FastAPI, Pydantic | Phase 2 foundation implemented |
| Backend quality | Pytest, Ruff | Implemented — regression testing across Phases 2–7 |
| Database | PostgreSQL 16, Docker Compose | Implemented — historical, research and economic persistence |
| Database access | SQLAlchemy 2.0, psycopg | Implemented — Phase 3 |
| Database migrations | Alembic | Implemented — Phase 3 |
| Persistence testing | PostgreSQL integration and concurrency tests | Implemented — historical and economic persistence (Phases 3–7) |
| Historical market data | Dukascopy, dukascopy-python, Requests | Implemented — Phase 4 |
| Historical execution | Python CLI, PostgreSQL advisory locks and leases, background refresh worker | Implemented — Phases 4–5 |
| Market-data API | Read-only FastAPI /series and /candles endpoints | Implemented — Phase 5 |
| Dashboard refresh | Registration/status endpoints and polling | Implemented — Phase 5 |
| Quantitative analysis | Python standard library, typed domain contracts | Implemented — deterministic engine (Phase 6) |
| Technical analysis API | FastAPI, Pydantic | Implemented — bounded, read-only analysis with versioned provenance (Phase 6) |
| Economic context providers | BLS and Federal Reserve adapters, Requests | Implemented — Federal Reserve controlled live retrieval; BLS disabled (Phase 7) |
| Economic context persistence/API | SQLAlchemy, Alembic, PostgreSQL, FastAPI, Pydantic | Implemented — version history, consistent queries and durable refresh (Phase 7) |
| Economic ingestion execution | Standalone Python worker, PostgreSQL leases and bounded retries | Implemented — separate local worker (Phase 7) |
| AI model integration | OpenAI API | Planned — Phase 8 |
| AI orchestration | LangGraph | Planned — Phase 9 |
| Tool integration | MCP | Planned — Phase 10 |
| Machine learning | Scikit-learn | Planned — Phase 12 |

Dependency ranges are defined in `backend/pyproject.toml` and the frontend's `package.json`.

Exact resolved versions may change when dependencies are installed or updated. Refer to the respective local environment and `frontend/package-lock.json`.

## Architecture

MarketLens AI follows a **Modular Monolith with Selective Hexagonal Architecture (Ports and Adapters)**.

The application is developed as one backend codebase, with modules organized by business responsibility.

Interfaces and adapters are introduced primarily where external dependencies may change, particularly historical market data and economic information providers.

### Domain Modules (Implemented and Planned)

- Market Data
- Technical Analysis
- Economic Context (calendar, observations, official news and refresh)
- AI Research
- MCP Integration
- Backtesting
- ML Forecasting
- Reporting

The architecture prioritizes correctness, reliability, simplicity, maintainability, and controlled infrastructure costs.

### Implemented Historical Market Data Flow

```text
Historical Downloader CLI
    |
    v
Historical Ingestion Service
    |-- Window Planner / Retry Policy
    |-- Execution Coordinator / Heartbeat Supervisor
    |-- Recovery Service
    |
    v
Market Data Ingestion Service
    |
    v
Provider Port -> Dukascopy Adapter -> External Provider
    |
    v
Normalization & Validation
    |
    v
Candle Write Service / Repositories
    |
    v
PostgreSQL (operations, windows, imports, candles, revisions)
```

Historical execution is coordinated by a single downloader. Registration persists the operation and its window plan without fetching market data. Execution retrieves external data outside the financial write transaction, then commits normalized candles, revisions, and import progress together. A read-only audit script independently verifies committed records.

### Implemented Market Data Read Flow

```text
PostgreSQL -> MarketDataQueryService -> FastAPI /series and /candles -> React -> TradingView chart
```

The read-only query endpoints preserve source identity, quote type, timeframe, UTC timestamps, validated decimal values, and quality metadata. Chart navigation requests older candle pages without changing stored data.

### Implemented Technical Analysis Flow

```text
React chart / indicator controls
    -> Bounded analysis request
    -> FastAPI validation
    -> Technical analysis service
    -> PostgreSQL read-only snapshot (requested candles + warm-up history)
    -> Domain validation / warm-up planning / data-quality checks
    -> Deterministic calculation engine
       -> Moving averages, momentum, volatility, market structure
    -> Dataset provenance and response serialization
    -> React dataset identity verification
    -> Indicator overlays, panes, and market-structure status
```

The engine operates on typed analysis inputs independently of HTTP and database access. The service coordinates loading and provenance, the API exposes validated contracts, and the frontend verifies and renders returned data. Future AI research and backtesting can reuse deterministic evidence without making the language model the source of financial calculations.

### Implemented Economic Context Read Flow

```text
React Research Center -> validated API client -> FastAPI
    -> economic context query/progress services
    -> read-only repeatable-read snapshot -> PostgreSQL
    -> validated timestamp, Decimal, provenance and progress responses
    -> calendar, observations, revision history, news and provider monitoring
```

Refresh registration uses a separate transactional write service. The economic worker and historical worker remain distinct local processes; neither is started by an API request. The economic module uses provider ports/adapters rather than coupling query services to external HTTP calls.

### Planned AI Research Flow

```text
React Research Request
    |
    v
FastAPI Validation
    |
    v
PostgreSQL Research Job
    |
    v
Local Background Worker
    |
    v
LangGraph Research Workflow
    |
    v
Evidence Collection
    |
    v
Deterministic Analysis
    |
    v
Structured AI Interpretation
    |
    v
Output Validation
    |
    v
PostgreSQL Research Report
    |
    v
React Polls Job Status / Results
```

Phase 3 implemented the persistence foundation for research jobs and reports, including atomic claiming, worker lease ownership, recovery, and report finalization.

The AI research-job worker execution loop, LangGraph workflow, AI model integration, and frontend AI research interface remain planned. The historical download worker and the economic ingestion worker are separate, implemented services.

The OpenAI model will interpret verified evidence rather than act as the authoritative calculator for market prices, indicators, or trading performance.

### Current Application Connectivity and Dashboard Flow

```text
React Markets and Research workspaces (127.0.0.1:5173)
    -> FastAPI (127.0.0.1:8000)
        -> GET /health and /health/db (process/DB checks)
        -> GET /api/v1/market-data/series
        -> GET /api/v1/market-data/candles
        -> POST /api/v1/technical-analysis/calculate
        -> Historical refresh registration and operation-status API
        -> /api/v1/economic-context (query and refresh APIs)
    -> SQLAlchemy / psycopg -> PostgreSQL (127.0.0.1:5435)

Separate local historical worker -> PostgreSQL pending operations
    -> Phase 4 historical ingestion -> Dukascopy -> PostgreSQL candles
Separate local economic worker -> PostgreSQL economic refresh operations
    -> Authorized economic adapters -> PostgreSQL economic evidence and outcomes
```

`GET /health` checks the API process; `GET /health/db` checks database connectivity. The current React frontend is the historical research dashboard, not the original development connectivity screen.

## Database & Persistence

**Status:** Implemented and tested in Phases 3–7.

MarketLens AI uses PostgreSQL 16, SQLAlchemy 2.0, and Alembic to maintain structured and reliable data persistence.

The database layer supports historical market data, ingestion tracking, economic evidence and refresh history, and the persistence foundation for background AI research jobs and reproducible reports. Phase 6 reads existing candle and revision records in a consistent snapshot; technical analysis is calculated on demand rather than stored in a separate indicator table.

### Database Tables

Phase 3 implemented eight application tables; Phase 4 added two historical execution tables; Phase 7 added nine economic tables. The resulting schema has 19 application tables plus the Alembic migration-tracking table.

| Table | Responsibility |
|---|---|
| `instruments` | Stores supported trading instruments such as XAU/USD |
| `market_data_sources` | Stores market data provider information |
| `market_data_series` | Identifies market data by instrument, provider, feed, and quote type |
| `market_candles` | Stores normalized historical OHLC candles |
| `market_candle_revisions` | Tracks authorized corrections to historical candles |
| `market_data_imports` | Tracks import attempts, progress, failures, and historical window associations |
| `historical_ingestion_operations` | Stores historical request configuration, execution status, ownership, and leases |
| `historical_ingestion_windows` | Stores contiguous historical intervals, execution progress, and retry scheduling |
| `research_jobs` | Stores research requests, execution status, retries, and worker ownership |
| `research_reports` | Stores research output, evidence, model metadata, and usage information |
| `economic_sources` | Official economic provider identity, metadata and database activation |
| `economic_events` | Stable economic event identities |
| `economic_event_versions` | Append-only event schedule, status and source versions |
| `economic_observations` | Stable event/provider/indicator/value-type/reference-period identities |
| `economic_observation_versions` | Exact numeric values and revision provenance |
| `economic_news_articles` | Idempotently stored announcement metadata and source provenance |
| `economic_refresh_operations` | Durable refresh requests, lifecycle and worker lease ownership |
| `economic_refresh_units` | Bounded provider/capability work, retry schedule and status |
| `economic_import_attempts` | Execution attempts, classified import outcomes and diagnostics |
| `alembic_version` | Tracks applied database migrations |

**Initial Alembic migration:** `e2fa48c3300a`

**Phase 4 migration baseline:** `9c707c3a66dc`

**Phase 7 economic context migration:** `4c44f9b46ce8` (reported current head in both application and integration test databases during Phase 7.8; use `alembic upgrade head` to apply available migrations).

For historical table details and research-job persistence, see the Phase 3 and Phase 4 Decision Records. Economic context schema and lifecycle are defined by the Phase 7 migration, economic ORM models, repositories and phase documentation.

### Market Data Persistence

The persistence layer supports:

- Market data series identity and provider provenance.
- Exact numeric storage for financial prices.
- UTC-based candle timestamps.
- Idempotent candle insertion.
- Detection of existing records.
- Explicit historical candle corrections.
- Versioned candle revision records.
- Import lifecycle and progress tracking.
- Partial failure handling and retry-related checkpoints.

Candle records have a uniqueness rule based on their series, timeframe, and opening timestamp.

Repeated ingestion of an identical record must not create additional canonical candles.

Historical corrections are explicitly recorded rather than silently overwriting previous observations.

The external Dukascopy adapter and historical ingestion services are implemented and have passed controlled live verification. Historical corrections require explicit authorization; the historical downloader CLI does not enable them.

### Historical Operation Persistence & Recovery

A historical operation stores its financial series, timeframe, requested UTC interval, window size, retry configuration, pacing, execution status, and ownership. Its windows represent ordered, non-overlapping intervals with an exclusive end boundary. Each retrieval attempt is linked to its window through the market data import record.

| Lifecycle | Statuses |
|---|---|
| Historical operation | `pending`, `running`, `paused`, `completed`, `partial`, `failed` |
| Historical window | `pending`, `running`, `retry_wait`, `completed`, `partial`, `failed` |

PostgreSQL session-level advisory locking prevents competing historical downloaders. Execution leases and fencing tokens protect database mutations from stale executors. A heartbeat supervisor renews ownership while retrieval and execution are active. Recovery reconciles abandoned attempts using committed import and revision evidence and preserves previously completed windows.

Transient failures use bounded retry and backoff. Rate-limit suspension requires manual investigation before recovery. Completed operations return their existing terminal result without new retrieval. Reimporting unchanged candles through a separate operation creates audit attempts but no additional canonical candles or revisions.

### Research Job Persistence

Research jobs use PostgreSQL-backed persistence.

Implemented features include:

- Queued job creation and retrieval.
- Priority-based job selection.
- Atomic job claiming using `FOR UPDATE SKIP LOCKED`.
- Unique lease tokens and worker identifiers.
- Lease renewal and expiration.
- PostgreSQL-authoritative lease timestamps.
- Retry scheduling and attempt limits.
- Expired-job recovery.
- Stale-worker ownership protection.
- Transaction-safe job updates.

Research jobs can have the following statuses:

```text
queued
running
completed
failed
cancelled
```

PostgreSQL row-level locking prevents competing workers from claiming the same eligible job simultaneously.

Research-job lease operations use PostgreSQL's `clock_timestamp()` to avoid inconsistencies between worker system clocks.

The **research-job** queue persistence foundation is implemented, but the AI research-job worker and LangGraph execution remain future work. The separate **historical market-data refresh worker** is implemented in Phase 5, and the independent **economic ingestion worker** in Phase 7.

### Research Report Persistence

Research reports support:

- Structured JSONB research output.
- Evidence manifests.
- AI model metadata.
- Report schema versioning.
- Report quality status.
- Optional input/output token usage.
- Optional estimated model cost.
- One report per research job.

Research report finalization and job completion occur within the same database transaction.

Before finalization, the system validates worker ownership and lease expiration.

An expired or stale worker cannot successfully publish a research report after losing valid ownership.

### Transaction Safety

Repository methods perform persistence operations while the caller controls transaction commits and rollbacks.

This design allows multiple related database changes to succeed or fail together.

Long-running external operations, such as LLM requests, should not hold database transactions open.

### Database Testing

Phase 3 added PostgreSQL integration and concurrency tests covering:

- Database constraints and foreign keys.
- Repository operations.
- Transaction rollback.
- Idempotent candle insertion.
- Historical candle revisions.
- Market data import lifecycle.
- Atomic research job claiming.
- Lease renewal and expiration.
- Retry handling and recovery.
- Concurrent worker operations.
- Atomic research report finalization.

Phase 4 extends this coverage with provider and normalization validation, historical planning, retry policy, operation/window constraints, concurrency, ownership fencing, crash recovery, CLI integration, forced process termination, and cross-table integrity tests.

Integration tests use the separate `marketlens_test` database. Workload benchmarks use mocked providers and isolated test records.

### Database Backup & Recovery

A manual PostgreSQL backup-and-restoration process was implemented and validated during Phase 3.7.

**Backup format:** PostgreSQL custom archive (`pg_dump -Fc`).

**Restoration utility:** `pg_restore`.

The recovery tests verified:

- Backup archive readability.
- Restoration into isolated databases.
- All expected tables and Alembic revision.
- Record-count consistency.
- Database constraints and foreign keys.
- Index definitions.
- Preservation of sample application records.
- Preservation of UUID, JSONB, and foreign-key relationships.

The original `marketlens` database was not used as a restoration target during testing.

Local backup archives are stored in the Git-ignored `backups/` directory.

Automated backup scheduling, large-scale historical data restoration, and off-device disaster recovery remain future operational improvements.

## Historical Downloader CLI

Run these commands from `backend/` with the virtual environment active, PostgreSQL running, migrations applied, and the required market data identities registered. See the existing `scripts/register_market_data_identities.py` identity-registration utility when setting up a fresh database. Inspect its help and configuration before use.

### Plan a historical request

```powershell
python -m app.cli.historical_downloader plan --timeframe H1 --start 2026-11-01 --end 2026-11-21
```

Planning does not download data or register an operation. Dates are UTC midnight boundaries; the end date is exclusive. The CLI supports M1, M5, M15, H1, H4, and D1. The default maximum request window is seven days.

### Register an operation

```powershell
python -m app.cli.historical_downloader register --timeframe H1 --start 2026-11-01 --end 2026-11-21 --expected-database marketlens
```

Registration writes the operation and window plan without fetching data. Each registration creates a separate operation. Record the returned operation ID.

### Inspect and execute an operation

The following examples use operation ID `1`; substitute the actual registered ID. Confirm the database, request scope, backup, provider usage constraints, and absence of a competing downloader before execution.

```powershell
python -m app.cli.historical_downloader status --operation-id 1 --expected-database marketlens
python -m app.cli.historical_downloader execute --operation-id 1 --expected-database marketlens --execute
$LASTEXITCODE
```

Execution requires explicit authorization with `--execute`. The downloader verifies the local database identity and uses the persisted operation configuration. Default CLI retry settings are three logical attempts per window, five seconds base retry delay, and two seconds inter-window request pacing. HTTP-level retries may add network requests beyond logical attempts.

| Exit code | Meaning |
|---:|---|
| 0 | Completed successfully |
| 1 | Execution error, failed operation, or suspension requiring investigation |
| 2 | CLI argument parsing error |
| 3 | Partial completion |
| 4 | Paused operation |
| 130 | Interrupted execution |

Inspect persisted state before resuming failed or interrupted work. Do not repeatedly restart a rate-limited or unresponsive downloader. Completed operations return their existing result without requesting data again.

### List operations and audit financial records

```powershell
python -m app.cli.historical_downloader list --expected-database marketlens --limit 20
python -m scripts.verify_historical_operation --operation-id 1
```

The verification script uses a repeatable-read, read-only PostgreSQL transaction. It checks completed operations, contiguous windows, attempt identity and counters, revision counts, current financial values, and current revision provenance. It is not a complete market-session coverage audit.

### Operational boundaries

- Use one supervised downloader at a time; retain a current database backup.
- Do not enable historical corrections through the downloader CLI.
- Investigate HTTP 429 responses and provider cooldown requirements before resuming.
- Individual HTTP timeouts do not establish a total provider retrieval deadline.
- Confirm bulk-download permission and actual data availability before sustained large-scale retrieval.
- The dashboard offers estimated freshness, and Phase 6 reports suspected missing candles and unknown gaps. Verified market-session coverage, provider-specific freshness, and exceptional closures still require further validation.
- Full ten-year live downloading and unattended operation are not yet validated.
- Review CLI persisted financial-identity preflight before supporting arbitrary externally registered operations.

## Phase 4 Verification & Performance Baseline

### Automated verification

Final backend regression (December 2026): **1,577 passed, 2 skipped, 1 warning in 57.48 seconds**. Ruff passed and all 91 files were formatted. The two skipped tests are opt-in workload benchmarks that passed separately. The existing Starlette TestClient/httpx deprecation warning is deferred to dependency maintenance.

### Synthetic workload benchmarks

| Workload | Result | Execution time | Throughput |
|---|---|---:|---:|
| Dense seven-day M1 batch | 10,080 candles and 10,080 revisions | 30.53 s | 330.16 candles/s |
| Ten-year sparse orchestration | 522 windows, 522 candles, 522 revisions | 53.96 s | 9.67 windows/s |

Ten-year plan registration took 0.11 seconds. Both workload tests passed in 86.34 seconds overall. These are local synthetic benchmarks, not live download speed or proof of performance with millions of persisted candles. The dense workload includes synthetic weekend timestamps; the sparse workload uses one candle per window.

To repeat these opt-in tests from `backend/`:

```powershell
$env:MARKETLENS_RUN_WORKLOAD_TESTS = "1"
python -m pytest tests/integration/test_historical_downloader_cli_integration.py -k "dense_m1_workload or ten_year_orchestration" -q -s
Remove-Item Env:MARKETLENS_RUN_WORKLOAD_TESTS
```

### Controlled live verification

Two supervised XAU/USD H1 BID operations covered November 1–21, 2026 (exclusive end, UTC), with three windows each. Both completed successfully with exit code 0.

| Metric | Initial operation (1) | Reimport (2) |
|---|---:|---:|
| Received | 345 | 345 |
| Inserted | 322 | 0 |
| Duplicates | 23 | 345 |
| Corrections | 0 | 0 |
| Invalid | 0 | 0 |
| Completed windows | 3 | 3 |
| Import attempts | 3 | 3 |
| Canonical candles in range | 345 | 345 |
| Revisions in range | 345 | 345 |

The initial operation recognized 23 previously persisted candles. Re-executing operation 1 returned its terminal result without reported provider activity or changes to audited counts. The separate reimport recognized all 345 candles as duplicates. Independent audits found zero missing current revisions, value mismatches, provenance mismatches, or incomplete candles in the tested interval.

These results establish internal financial consistency and idempotency for the tested dataset. They do not establish complete historical market coverage or unrestricted provider availability.

## Phase 5 Verification Notes

Phase 5 adds market-data read APIs, a frontend chart, historical refresh orchestration, and dashboard reliability work. Verified during development were local startup of FastAPI/Vite/worker, controlled ingestion operations, a PostgreSQL series/timeframe count query, and a uniqueness query returning **zero duplicate candle identities**. The observed H1 database count was **733 candles** on December 16, 2026; this is a point-in-time observation, not the expected steady-state coverage.

The initial `/ingestion-operations/active` route was shadowed by `/{operation_id}`; moving the static `/active` declaration before the dynamic route resolved the reported integer-path parsing error. Preserve a targeted route-order regression test when closing the phase.

A final full Phase 5 backend test count, frontend lint/build output, and complete one-click/browser-restoration acceptance results have not been included in this document unless separately captured in the final decision record. Do **not** extrapolate the Phase 4 test count as proof of Phase 5 completion.

## Phase 6 Verification & Acceptance

Phase 6 implements a deterministic calculation and frontend integration test plan. Regression coverage includes domain contracts and validation, numerical indicator fixtures, market structure, warm-up and quality checks, engine integration, data loading, dataset provenance, service behavior, and API behavior.

Development verification includes:

- Backend Ruff linting and formatting.
- Targeted technical-analysis pytest suites, followed by the full backend regression suite.
- Frontend ESLint and production TypeScript/Vite build.
- Manual dashboard checks for indicator rendering, confirmed swing markers, bounded candidate-level overlays, analysis status, and chart readability.

The developer reported completion of the Phase 6 verification steps. The final exact pytest pass/skip count, duration, and complete terminal transcript are not recorded here; retain the actual output in the decision record if available. The Phase 4 benchmark remains a historical baseline and is not a Phase 6 performance measurement. The exact Phase 6 frontend automated test evidence is not recorded here. Phase 7 adds verified frontend automated regression coverage; lint/build checks do not replace browser acceptance.

No independently measured Phase 6 performance benchmark or verified trading profitability is claimed.

## Phase 7 Verification & Acceptance

The following results were reported by the developer and Codex during Phase 7.8 on December 30, 2026; they are not a fresh test run performed during documentation. Phase 7 was verified against actual local FastAPI, React, PostgreSQL, and the economic ingestion worker, with separate synthetic integration fixtures for deterministic failure and concurrency testing.

| Verification | Reported result |
|---|---|
| Backend Ruff lint | Passed |
| Backend Ruff format check | Passed — 234 files |
| Backend pytest | **2,965 passed, 0 failed, 2 skipped, 7 warnings** in 87.88 s |
| Frontend ESLint | Passed |
| Frontend Vitest | **33 passed, 0 failed** across four test files in 11.61 s |
| Frontend production build | Passed |
| Combined passed tests | **2,998** (backend and frontend suites) |
| PostgreSQL | 16.15, healthy; `marketlens` application and `marketlens_test` integration databases separate |
| Alembic | `4c44f9b46ce8` verified in both databases |
| Live API | 27 successful HTTP 200 requests across all nine GET route types |
| Browser verification | Actual localhost API; Markets and Research, 200 stored XAU/USD candles, indicators and market structure, matching dataset fingerprints, timeframe switching, navigation and revision history |
| Responsive verification | 390 px mobile viewport, no reported page-level horizontal overflow |
| Optional historical workloads | Not verified (two opt-in tests skipped) |
| Official provider coverage | Partial — Federal Reserve RSS incomplete, BLS access unverified |

Reported live read-only data included four events, eight event versions, four observation histories and eight news articles. Numerical observations, missing forecasts, publication timestamps and provenance were verified. Seven backend warnings consisted of six dependency deprecations and one inaccessible pytest cache warning.

### Controlled live economic ingestion

| Metric | Operation #1 — Phase 7.5 | Operation #2 — Phase 7.8 |
|---|---:|---:|
| Provider | Federal Reserve | Federal Reserve |
| Requested range | Approximately 90 days | 2026-12-08 00:00 UTC to 2026-12-11 00:00 UTC (exclusive) |
| Terminal status | Partial | Partial |
| Duration | Approximately 4.28 s | 3.21 s |
| Received | 20 | 8 |
| Inserted | 16 | 0 |
| Revisions | 4 | 0 |
| Duplicates | 0 | 8 |
| Rejections | 0 | 0 |
| Conflicts | 0 | 0 |

Operation #1 persisted eight event versions, four observation versions and eight news articles. Operation #2 registered via HTTP 201, completed calendar (two duplicates) and observations (four duplicates), and returned partial news coverage (two duplicates). No additional records or revisions were persisted in Operation #2. The reported results verify idempotency, browser restoration, duplicate submission protection, polling, automatic stored-data reload, import accounting, worker ownership release and the absence of a remaining active operation.

The duration figures are observations of two bounded controlled requests, not guaranteed latency or provider performance benchmarks.

### Discovered defect and regression correction

During live verification, the latest released event versions lacked known schedule and release timestamps, resulting in zero calendar results despite four stored Federal Reserve events. The corrected query uses publication evidence only for released events whose schedule and release timestamps are unknown. The frontend explicitly identifies this fallback as publication time and preserves precision. All four events became accessible; three backend regression tests and one frontend regression test were added.

### Acceptance boundaries

Phase 7 passed the reported functional, persistence, worker, API, frontend and existing Markets/Technical Analysis regression checks. Federal Reserve news coverage remains partial; live BLS retrieval is not verified under existing access restrictions. Forecast and missing values are not manufactured. Historical workload tests remain opt-in and were skipped. The separate economic worker must be running to execute queued refresh work. No claim is made of complete economic coverage, real-time trading readiness, AI model quality, or verified trading performance.

See [Phase 7.5 ingestion verification](docs/phase7-ingestion-verification.md) for the first controlled operation. Phase 7 decision record and handoff are the final closure activities.

## Design Principles

1. Build a reliable **localhost-only**, single-user application instead of introducing unnecessary distributed infrastructure.
2. Keep deterministic market calculations and financial rules in tested Python code.
3. Use AI for grounded research interpretation with validated structured outputs.
4. Preserve market data provenance, timestamps, quote types, freshness, and quality.
5. Make imports idempotent and historical analyses reproducible.
6. Recover research jobs safely after worker failure while enforcing retry and cost limits.
7. Keep database transactions short and preserve atomicity.
8. Use PostgreSQL as the authoritative source for research-job, historical execution and economic refresh lease expiration.
9. Store secrets in local environment variables, never in committed source code.
10. Prefer maintainability, observability, and risk-based testing over premature complexity.
11. Keep MCP research tools read-only by default.
12. Exclude automated live trade execution from the application scope.

## Local Development Setup

MarketLens AI is developed on a local Windows environment using Python 3.12, Node.js 22, Docker Desktop with WSL2, Git, and VS Code.

The application runs locally even though the GitHub repository is public.

### Prerequisites

- Python 3.12
- Node.js 22 and npm
- Docker Desktop with Linux containers / WSL2
- Git
- VS Code or another compatible development environment

### 1. Clone the Project

```powershell
git clone https://github.com/Loyd22/marketlens-ai.git
cd marketlens-ai
```

### 2. Configure PostgreSQL

From the project root, create your private environment file:

```powershell
Copy-Item .env.example .env
```

Edit `.env` and configure your own local database credentials.

Example:

```dotenv
POSTGRES_DB=marketlens
POSTGRES_USER=marketlens_user
POSTGRES_PASSWORD=replace_with_your_own_local_password
```

Start PostgreSQL:

```powershell
docker compose up -d
```

| Service | Local Address |
|---|---|
| PostgreSQL 16 | `127.0.0.1:5435` |

Docker stores the PostgreSQL database files in a persistent named volume.

The database remains available across ordinary container restarts.

**Important:** A persistent Docker volume is not a replacement for a database backup.

Changing PostgreSQL environment variables after the database volume has already been initialized does not automatically change existing database credentials or names.

### Economic provider configuration (Phase 7)

Optional settings belong in the private project-root `.env` (never in frontend environment variables). The defaults leave both providers disabled.

```dotenv
ECONOMIC_BLS_ENABLED=false
ECONOMIC_FEDERAL_RESERVE_ENABLED=true
```

The example enables the Federal Reserve adapter for the verified setup and leaves BLS disabled. Enable only sources that you are authorized to use. Source registration and explicit database activation are separate; starting the worker initializes official source definitions without automatically activating them. Check provider state in Research Center or `GET /api/v1/economic-context/sources` before registering a refresh.

### 3. Start the FastAPI Backend

Open a PowerShell terminal:

```powershell
cd backend

python -m venv .venv

.\.venv\Scripts\Activate.ps1

python -m pip install -e ".[dev]"
```

Backend configuration reads PostgreSQL settings from the project-root `.env` file.

### 4. Apply Database Migrations

After PostgreSQL is running and backend dependencies are installed, apply the Alembic migrations from the `backend/` directory:

```powershell
python -m alembic upgrade head
```

For a fresh database, this creates the application schema according to the available migrations.

The Phase 3 initial migration is `e2fa48c3300a`. The Phase 7 migration is `4c44f9b46ce8`; Phase 7.8 reported this revision in both application and integration test databases.

Database migrations must be applied before using persistence operations that depend on the application tables.

**Safety:** Back up existing application data before applying potentially destructive migrations.

### 5. Start the Application (Recommended)

After installing the backend and frontend dependencies, applying migrations, and configuring `.env` and `frontend/.env.local`, use the one-command startup script from the **project root**:

```powershell
.\scripts\start-marketlens.ps1
```

The script starts the existing PostgreSQL Compose service and opens **three Windows PowerShell processes** for FastAPI, the historical refresh worker, and React/Vite. It does not install a Windows background service, apply database migrations, or schedule downloads. Phase 7's economic ingestion worker is not started by this script; launch it separately when economic refresh execution is needed.

| Service | Local address / command |
|---|---|
| PostgreSQL | `127.0.0.1:5435` (Docker Compose) |
| FastAPI | `http://127.0.0.1:8000` |
| API docs | `http://127.0.0.1:8000/docs` |
| React dashboard | `http://127.0.0.1:5173` |
| Historical worker | `python -m app.cli.historical_refresh_worker --poll-seconds 10` |
| Economic worker (separate terminal, from `backend/`) | `python -m app.services.economic_ingestion_worker` |

Inspect each terminal window for errors. Stop the three launcher processes and the economic worker (if started) with `Ctrl+C` when finished. You may leave PostgreSQL running or use `docker compose stop` from the project root.

If PowerShell blocks the script for policy reasons, invoke it for that run without changing your persistent user policy:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\start-marketlens.ps1
```

### 6. Manual Startup (Alternative)

When debugging individual services, run the following in separate terminals, with PostgreSQL already started. Activate the backend virtual environment for each Python process.

FastAPI (from `backend/`):

```powershell
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Historical worker (from `backend/`):

```powershell
python -m app.cli.historical_refresh_worker --poll-seconds 10
```

Economic worker (from `backend/`, with the virtual environment activated; needed for queued economic refreshes):

```powershell
python -m app.services.economic_ingestion_worker
```

React/Vite (from `frontend/`):

```powershell
npm ci
Copy-Item .env.example .env.local  # Only when .env.local does not already exist
npm run dev -- --host 127.0.0.1
```

Example `frontend/.env.local` setting:

```dotenv
VITE_API_BASE_URL=http://127.0.0.1:8000
```

The current frontend is a historical research terminal with integrated technical analysis and a Research Center for economic evidence. FastAPI exposes health checks, market-data queries, historical refresh operations, technical analysis and economic context APIs. AI research execution remains planned.

**Security:** `VITE_` variables are embedded into browser code. Never put private API keys, database credentials, or other secrets in frontend environment variables.

### 7. Run Backend Quality Checks

From `backend/`, with the virtual environment activated:

```powershell
python -m ruff check . --fix
python -m ruff format .
python -m ruff check .
python -m ruff format --check .
python -m pytest -q
```

The integration tests require the dedicated `marketlens_test` PostgreSQL database to be available with the expected migrated schema.

The test database must remain separate from `marketlens`. Existing integration fixtures automatically select `marketlens_test`; do not set the normal application database configuration to `marketlens_test`. Check that the normal settings still select the application database before running Pytest.

### 8. Run Frontend Quality Checks

From `frontend/`:

```powershell
npm run lint
npm run test
npm run build
```

Phase 7 uses the existing Vitest/Testing Library infrastructure for API validation, research components and request lifecycle tests. Browser/manual verification remains important for chart interactions, indicator controls and panes, structure overlays, research filters, refresh restoration, and error/stale-data handling.

### 9. Database Backup

The following command creates a custom-format backup from the project root:

```powershell
docker compose exec -T postgres pg_dump `
    -U marketlens_user `
    -d marketlens `
    -Fc `
    -f /tmp/marketlens_backup.dump
```

Copy the archive from the container to the local backup directory:

```powershell
New-Item -ItemType Directory -Force -Path .\backups

$backupName = "marketlens_$(Get-Date -Format 'yyyyMMdd_HHmmss').dump"

docker compose cp `
    postgres:/tmp/marketlens_backup.dump `
    ".\backups\$backupName"
```

The backup directory is excluded from Git.

**Important:** A successful backup command alone does not guarantee recoverability. Restore testing should be performed periodically using an isolated database.

### 10. Stop Local Services

Stop FastAPI, Vite, the historical refresh worker and the economic worker (if running) in their respective terminals using `Ctrl + C`.

From the project root:

```powershell
docker compose stop
```

Start PostgreSQL again using:

```powershell
docker compose start
```

or:

```powershell
docker compose up -d
```

**Avoid `docker compose down -v` unless you intentionally want to delete the PostgreSQL volume and its stored data.**

## Project Structure

The following illustrates the principal modules and additions through Phase 7, not every repository file:

```text
marketlens-ai/
├── backend/
│   ├── app/
│   │   ├── api/
│   │   │   ├── health_routes.py
│   │   │   ├── market_data_routes.py
│   │   │   ├── historical_operation_routes.py
│   │   │   ├── technical_analysis_routes.py
│   │   │   └── economic_context_routes.py
│   │   ├── cli/
│   │   │   ├── historical_downloader.py
│   │   │   └── historical_refresh_worker.py
│   │   ├── core/                # Configuration and database sessions
│   │   ├── market_data/         # Domain contracts and provider adapters
│   │   ├── economic_context/    # Economic contracts, HTTP transport and adapters
│   │   ├── models/              # SQLAlchemy persistence models
│   │   ├── repositories/        # Database query and write boundaries
│   │   ├── schemas/
│   │   │   ├── technical_analysis.py
│   │   │   ├── economic_context_query.py
│   │   │   └── economic_refresh.py
│   │   ├── technical_analysis/
│   │   │   ├── contracts.py
│   │   │   ├── exceptions.py
│   │   │   ├── validation.py
│   │   │   ├── warmup.py
│   │   │   ├── quality.py
│   │   │   ├── engine.py
│   │   │   ├── provenance.py
│   │   │   ├── market_structure.py
│   │   │   └── indicators/      # SMA, EMA, RSI, MACD, ATR
│   │   ├── services/            # Ingestion, refresh, and query logic
│   │   │   ├── technical_analysis_service.py
│   │   │   ├── economic_context_query_service.py
│   │   │   ├── economic_refresh_registration_service.py
│   │   │   ├── economic_refresh_progress_service.py
│   │   │   └── economic_ingestion_worker.py
│   │   └── main.py
│   ├── migrations/              # Alembic database migrations
│   ├── scripts/                 # Identity registration and audit utilities
│   ├── tests/                   # Unit and PostgreSQL integration tests
│   ├── pyproject.toml
│   └── alembic.ini
├── frontend/
│   ├── src/
│   │   ├── components/
│   │   │   ├── charts/           # CandlestickChart
│   │   │   ├── market/          # Refresh, status, indicator controls, structure
│   │   │   └── research/        # Research Center, calendar, news, status, refresh
│   │   ├── hooks/
│   │   │   ├── useTechnicalAnalysis.ts
│   │   │   ├── useEconomicContext.ts
│   │   │   ├── useEconomicEventDetail.ts
│   │   │   └── useEconomicRefresh.ts
│   │   ├── services/            # Market data and historical refresh API clients
│   │   │   ├── technicalAnalysisApi.ts
│   │   │   └── economicContextApi.ts
│   │   ├── types/               # Financial data contracts
│   │   │   ├── technicalAnalysis.ts
│   │   │   └── economicContext.ts
│   │   ├── utils/               # Chart conversion and freshness estimates
│   │   │   ├── analysisRange.ts
│   │   │   ├── analysisFingerprint.ts
│   │   │   ├── movingAverageOverlays.ts
│   │   │   ├── indicatorPanes.ts
│   │   │   ├── marketStructureOverlays.ts
│   │   │   └── indicatorSettings.ts
│   │   ├── App.tsx
│   │   └── App.css
│   └── package.json
├── scripts/
│   └── start-marketlens.ps1     # Windows local development launcher
├── docs/                        # Phase decision records
├── backups/                     # Local only, Git-ignored
├── compose.yaml                 # Local PostgreSQL service
├── .env.example
├── .gitignore
└── README.md
```

Local `.env` files, Python virtual environments, `node_modules`, and backup archives must remain outside version control.

## Development Roadmap

MarketLens AI is a **15-phase project**.

The roadmap provides the development baseline. Implementation details may be refined through testing, technical evaluation, and engineering decisions.

| Phase | Name | Scope | Status |
|---|---|---|---|
| 01 | Requirements & System Design | Define functionality, architecture, module responsibilities, data flows, functional and non-functional requirements, and acceptance criteria. | Completed |
| 02 | Project Setup & Development Environment | Establish Git, FastAPI, React, TypeScript, Docker, local PostgreSQL, environment configuration, linting, and automated testing. | Completed |
| 03 | Database Design & Persistence | Implement database schema, relationships, constraints, indexes, SQLAlchemy repositories, Alembic migrations, research-job persistence, and backup/recovery procedures. | Completed |
| 04 | Market Data Integration | Integrate historical XAU/USD data, normalization, persistence, durable historical execution, recovery, and controlled live verification. | Completed |
| 05 | TradingView-Style Dashboard | Build market-data query APIs, candlesticks, timeframes, pagination, worker-based refresh, freshness estimates, and dashboard recovery. | Completed |
| 06 | Technical Analysis Engine | Implement deterministic RSI, EMA, SMA, MACD, ATR, confirmed market structure, candidate support/resistance, analysis API, and frontend integration. | Completed |
| 07 | Economic News & Market Context | Implement official economic adapters, persistence, calendar/observations/news, worker, APIs and Research Center. | Completed with provider limitations; documentation closure in progress |
| 08 | AI Research Foundation | Integrate the OpenAI API, structured outputs, schemas, prompts, evidence handling, validation, and errors. | Next after Phase 7 closure |
| 09 | LangGraph Research Workflow | Implement stateful nodes, edges, tools, checkpointing, background workers, retries, and recovery. | Planned |
| 10 | MCP Tool Integration | Create controlled read-only tools for market data, indicators, news, and approved research functions. | Planned |
| 11 | Strategy Backtesting Engine | Simulate historical trades with entry/exit rules, stops, targets, spread, slippage, and performance analytics. | Planned |
| 12 | ML Forecasting & Evaluation | Train and evaluate models using chronological splits, baselines, and walk-forward validation. | Planned |
| 13 | AI Reports & Dashboard Integration | Connect research workflows, indicators, news, ML, and backtesting to React. | Planned |
| 14 | Testing, AI Evaluations & Local Operations | Perform integration tests, AI evaluations, security reviews, performance checks, recovery, logging, monitoring, and backup testing. | Planned |
| 15 | Final Documentation & Portfolio | Finalize README, architecture and API documentation, user guide, test reports, demo materials, and final acceptance. | Planned |

### Development Workflow

**Requirements → Inspect Existing Code → Trace Data Flow → Design → Implement → Targeted Tests → Debug → Review Diff → Document → Commit & Push**

Before moving to a new phase:

1. Verify the phase's acceptance criteria and relevant engineering risks.
2. Run appropriate automated tests.
3. Update the README and relevant engineering documentation.
4. Review the final changes.
5. Commit and push verified changes to GitHub.
6. Create or finalize the phase's Technical Decision Record.
7. Use that record as the context handoff for the next development chat.

The README is updated after each completed phase to describe **what actually exists**, not merely what was planned.

## Security and Operational Boundaries

- MarketLens AI remains localhost-only, regardless of GitHub repository visibility.
- Public cloud deployment is not planned.
- Automated live trading execution is outside the application scope.
- Database credentials and API keys must never be committed.
- Use placeholder values in `.env.example` files.
- PostgreSQL persists locally through Docker volumes.
- Database backups must remain outside version control.
- Restore operations should first be tested against isolated databases.
- Historical or delayed market data is acceptable initially.
- Paid real-time broker feeds remain optional future enhancements.
- MCP tools will initially be read-only.
- AI research must rely on evidence and disclose insufficient or stale market data.
- Deterministic calculations must be performed in tested application code. Phase 6 analysis uses bounded, validated historical inputs, explicit availability, and versioned dataset fingerprints; it does not persist trading signals or execute orders.
- Worker ownership, historical and economic execution, and research report publication must use the established transaction and lease rules.
- Economic providers must be authorized, explicitly configured and active for refresh execution; no fabricated releases, values or inferred timestamps. Publication, release, retrieval and revision availability must remain distinguishable.
- Historical downloads remain bounded and subject to supervision; the Phase 5 worker automates pending operations only while it is running. Provider usage, total retrieval deadlines, cooldown behavior, and coverage requirements remain operational constraints.
- Estimated freshness and market-session labels do not guarantee that prices are current, that markets are open on special holidays, or that candle coverage is complete.

## Architecture Documentation

The following documents preserve the technical decisions and implementation context across development phases:

- [Phase 1 — Architecture Decisions](docs/phase-1-architecture-decisions.md)
- [Phase 2 — Project Setup Decision Record](docs/phase2-decision-record.md)
- [Phase 3 — Database Design & Persistence Decision Record](docs/phase3-decision-record.md)
- [Phase 4 — Market Data Integration Decision Record](docs/phase4-decision-record.md)
- [Phase 5 — TradingView-Style Dashboard Decision Record](docs/phase5-decision-record.md)

- [Phase 6 — Technical Analysis Engine Decision Record](docs/phase6-decision-record.md)
- [Phase 7.5 — Economic Ingestion Verification](docs/phase7-ingestion-verification.md)

Each record documents architecture, implementation decisions, verification evidence, constraints, and next-phase handoff. Add the Phase 7 Decision Record link when that record is created during closure.

For detailed database table names, columns, foreign keys, transaction rules, research-job lifecycle behavior, and backup validation, refer to the Phase 3 Decision Record and the applied Alembic migration.

## Disclaimer

MarketLens AI is a trading research and decision-support application.

Its calculations, forecasts, backtesting results, and AI-generated research reports do not guarantee future market performance or financial outcomes.

The system is intended to assist with analysis and decision-making, not automatically execute live trades.