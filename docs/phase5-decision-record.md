# MarketLens AI — Phase 5: TradingView-Style Dashboard

**Phase Decision Record (PDR) | PDR-005**

| Record metadata | Value |
|---|---|
| Prepared | 2026-12-17 (Asia/Manila) |
| Project | MarketLens AI — XAU/USD trading research and decision support |
| Scope | Phase 5.1–5.7: dashboard, market-data queries, refresh, reliability and documentation |
| Implementation status | Implemented according to the Phase 5 development walkthrough; final repository closure pending |
| Verification status | Partial direct evidence; final Phase 5 regression outputs not supplied in this handoff |
| Intended path | `docs/phase5-decision-record.md` |
| Repository | https://github.com/Loyd22/marketlens-ai |
| Next phase | Phase 6 — Technical Analysis Engine |

## 1. Executive summary

Phase 5 adds a locally operated, TradingView-style historical market-data workspace on top of the persistence and historical ingestion foundation delivered in Phases 3–4. The user can choose a registered financial series and timeframe, browse complete stored XAU/USD candles, load older history, request bounded historical refresh operations, monitor their durable status, restore active operations after reloading the browser, and inspect estimated data freshness and basic coverage disclosures.

The dashboard is **historical research software**, not a streaming live-price terminal and not an automated trade execution system. The database remains the authoritative source for candles and historical operations. The React application reads data and registers work; a separate local Python worker performs provider downloads through the existing Phase 4 services.

**Evidence boundary:** The project walkthrough establishes that the frontend chart and local startup worked, the API route-order issue was fixed, and sample historical operations were completed. The user reported subsequent steps were okay. However, the full outputs of the latest backend tests, frontend lint/build, browser restoration regression, and Git closure were not provided here; those are **not recorded as confirmed passing**.

## 2. Business objective and acceptance criteria

The problem addressed is the lack of a practical research interface for examining persisted XAU/USD data and refreshing missing historical intervals without operating a downloader manually for each request.

Key acceptance criteria:

1. Display actual database-backed OHLC candles for the exact selected instrument, provider, feed, quote type and timeframe.
2. Support M1, M5, M15, H1, H4 and D1, while preventing stale responses from a previous selection from replacing current data.
3. Load older complete candles through bounded, exclusive-cursor pagination.
4. Register a historical refresh without performing a slow external retrieval inside the API request.
5. Execute pending refresh operations through a separate local worker; surface progress and completion to the dashboard.
6. Restore active operation identity after a browser reload; reject overlapping active registrations.
7. Expose honest freshness and coverage labels rather than imply real-time data or complete coverage.
8. Recover visibly from data-fetch errors; keep the dashboard usable at common desktop/laptop resolutions.
9. Retain Phase 4 financial identity, idempotency, revision, ownership and recovery safeguards.

## 3. Scope delivered by subphase

| Subphase | Scope | Notes |
|---|---|---|
| 5.1 | Professional trading-research terminal design and API boundary decisions | Layout and contracts planned before implementation. |
| 5.2 | Read-only market-data series and candle APIs | Backend service/repository isolation; validated request and response contracts. |
| 5.3 | React dashboard connected to FastAPI | Financial series/timeframe controls, loading and error states. |
| 5.4 | TradingView Lightweight Charts | Candlesticks, older-history pagination, latest-candle navigation. |
| 5.5 | Historical refresh | Bounded registration, operation status polling, local worker, overlap protection, operation restoration. |
| 5.6 | Dashboard polish and reliability | Market-data status, estimated freshness, separate Refresh Chart action, recovery messages and responsive CSS. |
| 5.7 | Documentation and phase handoff | README updated; this record created; final commit/push verification remains a distinct closure task. |

## 4. Architecture and execution flows

### 4.1 Historical market-data read path

```text
React App / timeframe selector
    -> frontend/src/services/marketDataApi.ts
    -> GET /api/v1/market-data/series or /candles
    -> backend/app/api/market_data_routes.py
    -> MarketDataQueryService
    -> market-data repositories
    -> PostgreSQL market_data_series + market_candles
    -> validated CandlePageResponse (OHLC as decimal strings)
    -> frontend chart converter
    -> TradingView Lightweight Charts
```

Key properties:

- The API validates financial identity, timeframe and query mode; it does not silently substitute a different series.
- Only complete historical candles are used for chart pages.
- UTC timestamps are retained and price precision is preserved in API decimal strings until the chart visualization boundary.
- An exclusive `before` cursor supports loading older candles; an explicit `[start, end)` query mode is also available.
- The latest stored timestamp describes the entire selected series/timeframe, not just an older paginated page.
- React aborts obsolete fetches and checks response identity to prevent cross-series/timeframe contamination.

### 4.2 Historical refresh registration and execution path

```text
Update Historical Data button
    -> POST /api/v1/market-data/ingestion-operations
    -> HistoricalRefreshRegistrationService
    -> PostgreSQL operation + bounded windows (pending)

Separate historical_refresh_worker process
    -> find pending operation
    -> Phase 4 HistoricalIngestionService / execution coordinator
    -> Dukascopy provider adapter
    -> normalization / validation / transactional writes
    -> PostgreSQL operations, windows, imports, candles, revisions

React polling
    -> GET /api/v1/market-data/ingestion-operations/{operation_id}
    -> progress snapshot
    -> completed/partial/failed/paused status
    -> reload stored chart candles on completion
```

The frontend refresh panel uses UTC date boundaries and caps a dashboard registration at seven calendar days. The Phase 4 window planner and CLI remain available for longer, supervised backfills.

### 4.3 Active operation restoration

```text
React panel mounts or browser reloads
    -> GET /api/v1/market-data/ingestion-operations/active
       ?series_id=<id>&timeframe=<tf>
    -> query most recent pending/running/paused operation
    -> restore its operation ID
    -> resume status polling
```

An observed `422` failure occurred because the dynamic `/{operation_id}` route shadowed the static `/active` route. The fix places the static route before the dynamic route. The user subsequently reported the fix was okay. A dedicated route-order regression test is recommended if it has not yet been added.

## 5. Engineering decisions and tradeoffs

### D-05-01 — Reuse the modular monolith and PostgreSQL

**Decision:** Continue with React + FastAPI + SQLAlchemy + PostgreSQL, reusing the Phase 4 market-data services.

**Reason:** A personal localhost research application does not justify separate microservices, Redis or another queue solely for dashboard work. PostgreSQL already holds durable operation state.

**Tradeoff:** Local execution relies on the user's computer and an operating database; it is not a hosted always-on service.

### D-05-02 — Read APIs must not mutate financial data

**Decision:** Keep market-data discovery and candle paging read-only. Registration is a separate POST workflow.

**Reason:** Clear boundaries reduce accidental writes and make chart browsing safe and testable.

### D-05-03 — Run historical downloads outside FastAPI

**Decision:** Use `backend/app/cli/historical_refresh_worker.py` as a separate process invoking the existing Phase 4 ingestion service.

**Reason:** Provider retrieval is slow and failure-prone. It must not block HTTP requests or be restarted inadvertently by the Uvicorn development reloader.

**Tradeoff:** The worker process must be started and monitored; the startup script handles launching it but is not a persistent service manager.

### D-05-04 — Keep PostgreSQL authoritative for operation state

**Decision:** Persist operation identities and progress in PostgreSQL, with a read-only discovery endpoint for active operations.

**Reason:** Browser state disappears on reload, but durable registered work must remain observable. Frontend `409` recovery should discover the existing operation rather than register another blindly.

**Tradeoff:** A single latest-active lookup is not a full operation history or multi-job management interface.

### D-05-05 — Reuse Phase 4 concurrency and financial protections

**Decision:** Maintain bounded registration, overlap checks, global execution coordination, leases/fencing, import auditing, idempotent candle identity and correction policy.

**Reason:** A dashboard button must not bypass financial integrity guarantees established by the downloader.

### D-05-06 — Separate provider refresh from chart reload

**Decision:** Distinguish **Update Historical Data** (register provider ingestion) from **Refresh Chart** (GET newly stored candles).

**Reason:** Re-reading PostgreSQL must not incur unnecessary provider requests or create new operations.

### D-05-07 — Use provisional freshness rather than assert verified completeness

**Decision:** Show the latest stored complete candle, regular-session-aware estimated freshness and `coverage_status: unverified`.

**Reason:** Elapsed wall-clock time alone mislabels weekends and daily breaks; recent candles still do not prove complete coverage.

**Tradeoff:** The initial estimator is not a verified provider-specific trading calendar; it does not fully address holidays, exceptional market suspensions, provider publication latency or all daily-candle boundary rules. Never use it as the sole safety gate for trading or backtesting.

### D-05-08 — One-command local startup without changing deployment scope

**Decision:** Keep PostgreSQL under Docker Compose and launch FastAPI, React and the worker from `scripts/start-marketlens.ps1` in separate PowerShell processes.

**Reason:** Simplify local operation without containerizing every development service or introducing cloud deployment.

**Tradeoff:** Terminal processes remain visible and must be stopped individually; script startup does not constitute uptime supervision.

## 6. Relevant implementation paths

The following paths are the intended/current integration boundaries. Confirm local source contents before dependent modifications in Phase 6.

| Layer | Path / role |
|---|---|
| React composition | `frontend/src/App.tsx` — selected series/timeframe, chart state, retry and layout |
| Chart | `frontend/src/components/charts/CandlestickChart.tsx` — chart lifecycle, paging and navigation |
| Refresh UI | `frontend/src/components/market/HistoricalRefreshPanel.tsx` — registration, monitoring and restoration |
| Data status | `frontend/src/components/market/MarketDataStatus.tsx` — session/freshness/coverage display |
| Chart data client | `frontend/src/services/marketDataApi.ts` — read-only API validation |
| Refresh client | `frontend/src/services/historicalRefreshApi.ts` — registration and progress API access |
| Financial API types | `frontend/src/types/marketData.ts` — decimal strings, candles, timeframe and metadata |
| Freshness estimator | `frontend/src/utils/marketFreshness.ts` — provisional session-aware logic |
| Market-data routes | `backend/app/api/market_data_routes.py` — `/series`, `/candles` |
| Historical routes | `backend/app/api/historical_operation_routes.py` — register, status and `/active` |
| Query service | `backend/app/services/market_data_query_service.py` — read-only candle/series queries |
| Registration service | `backend/app/services/historical_refresh_registration_service.py` — bounded requests and conflicts |
| Worker | `backend/app/cli/historical_refresh_worker.py` and `backend/app/services/historical_refresh_worker.py` |
| Local launcher | `scripts/start-marketlens.ps1` |
| Persistence and ingest | Existing Phase 3–4 model/repository/ingestion/coordinator components |
| Local infrastructure | `compose.yaml` — PostgreSQL 16, loopback port 5435 |

## 7. Data contracts and invariants

- Series identity: instrument + source + feed code + quote type; candles reference a concrete `series_id`.
- Canonical candle identity: unique `(series_id, timeframe, open_time)`.
- OHLC values are persisted precisely and exposed as decimal strings; JavaScript numeric conversion is display-only.
- Read queries use complete candles, timezone-aware UTC timestamps and bounded page sizes.
- Historical request intervals are `[start, end)`; dashboard registration is bounded to seven days.
- Overlapping active operations are rejected with HTTP `409` where the registration protection applies.
- Pending, running and paused operations can be rediscovered from PostgreSQL for the selected series/timeframe.
- Terminal status and partial/failed outcomes must not be mislabeled as a successful refresh.
- Freshness classification is approximate; `coverage_status=unverified` is intentionally retained.
- Automated live trading remains out of scope.

## 8. Verification evidence and outstanding checks

### 8.1 Confirmed evidence from the walkthrough

1. Phase 4 baseline before Phase 5: **1,577 passed, 2 skipped, 1 warning**, with Ruff passing. This is **not** a Phase 5 regression result.
2. Historical H1 operation #3: user reported **115 received and 115 inserted**, completed. Operation #4 was also reported to complete with **115 inserted**. Initial manual execution established the Phase 4 path before the local worker integration.
3. The one-command script was shown running three processes (FastAPI, React, historical worker). This establishes successful process startup, not by itself a full end-to-end acceptance test.
4. PostgreSQL inspection for `series_id=1` reported H1 **733** stored candles, earliest **2026-11-01 23:00 UTC**, latest **2026-12-15 23:00 UTC**. Other timeframes retained their earlier smaller datasets. These are sample database counts at the time of inspection, not a fixed expected production dataset.
5. `GROUP BY series_id, timeframe, open_time HAVING COUNT(*) > 1` returned **zero rows**, demonstrating no duplicate candle identity in that inspected database state.
6. A concrete `GET /active` route-shadowing `422` was reproduced and its cause identified; code was reordered and the user reported the fix was okay.
7. Phase 5.6 status and responsive improvements were developed in the conversation; the user confirmed moving forward after each step.

### 8.2 Final closure evidence still needed

Do not record the following as passed without the corresponding result:

- Latest backend full `pytest -q` summary and Ruff results after the Phase 5 changes.
- Frontend `npm run lint` and `npm run build` output after final changes.
- Automatic one-click workflow observed through to terminal completion with the separate worker running.
- Browser reload during a pending/running operation restores **the same** operation ID and does not register a duplicate.
- A `GET /active` HTTP 200 regression test (and response/`null` cases) included in automated tests.
- Recovery/partial/failure UX checks and repeated request safety with actual updated code.
- `git diff --check`, staged secret review, final commit hash and successful push to GitHub.

### 8.3 Recommended commands

From `backend/`:

```powershell
python -m ruff check . --fix
python -m ruff format .
python -m ruff check .
python -m ruff format --check .
python -m pytest -q
```

From `frontend/`:

```powershell
npm run lint
npm run build
```

From the repository root:

```powershell
git diff --check
git status --short
git diff --stat
```

Review staged changes for credentials, local databases and backup archives before committing.

## 9. Known limitations and deferred work

1. **No live feed:** Historical Dukascopy data is not guaranteed to represent the current executable price.
2. **No complete coverage audit:** Recent or unique candles do not establish that every expected interval exists or matches the external source.
3. **Freshness is provisional:** Regular New York session rules do not cover all holidays, unexpected halts, provider-specific delays or daily settlement boundaries.
4. **No scheduled refresh:** The worker polls **registered** operations. It does not independently create daily or hourly update requests.
5. **Worker supervision:** The launcher starts a process but does not monitor/restart it after an unexpected crash or when Windows is shut down.
6. **Single-user design:** No cloud deployment, permissions system for multiple users, or distributed scheduler is planned for this phase.
7. **Bounded dashboard registration:** Larger historical backfills remain supervised CLI work; do not silently automate ten-year downloads.
8. **Research features remain later phases:** No production indicators, macro news, LangGraph AI research, MCP tools, backtesting or ML forecasting are claimed by Phase 5.
9. **Testing evidence gap:** Final Phase 5 test/build/Git outputs must be captured before formally marking repository closure complete.

## 10. Operational runbook

### Prerequisites

- Windows/PowerShell, Python 3.12 virtual environment in `backend/.venv`, frontend npm dependencies, Docker Desktop.
- Project-root `.env` configured with local `marketlens` database credentials; migrations applied.
- Financial series identities registered in PostgreSQL.

### Start from project root

```powershell
.\scripts\start-marketlens.ps1
```

The script starts PostgreSQL and opens separate FastAPI, React and worker terminals. Open `http://127.0.0.1:5173` for the dashboard. Inspect each terminal for startup errors.

### Usage

1. Choose the registered XAU/USD series and desired timeframe.
2. Read `Market Data Status` and note that coverage may be unverified.
3. Click **Update Historical Data** for a bounded UTC date range to register a provider download.
4. Monitor the same durable operation as the worker processes it; inspect paused, failed or partial states rather than assuming success.
5. Use **Refresh Chart** to reread already stored candles without starting a download.
6. Use older-history pagination to inspect previous candles.

### Stop

Stop FastAPI, React and worker processes individually using `Ctrl+C`. To stop PostgreSQL without deleting stored data, run `docker compose stop` at the project root. **Do not use `docker compose down -v`** unless deliberately destroying its persistent volume.

## 11. Phase 6 handoff — Technical Analysis Engine

### Objective

Introduce deterministic, testable technical indicators computed from the canonical historical candle series, then expose those results through a clean API for chart overlays and research consumption.

### Initial candidates

- SMA and EMA with explicit periods and initialization rules.
- RSI with an explicit smoothing method and warm-up behavior.
- MACD with parameterized fast/slow/signal windows.
- ATR with precise true-range and smoothing definitions.
- Later: market-structure and support/resistance algorithms only after rules and evaluation criteria are specified.

### Requirements before implementation

1. Inspect the current Phase 5 backend candle query services and actual frontend chart integration.
2. Define indicators mathematically: input OHLC columns, time ordering, warm-up lengths, incomplete-candle policy and null/insufficient-history outputs.
3. Decide whether to compute indicators on demand server-side; prefer deterministic Python code and avoid LLM-generated prices/indicator values.
4. Preserve financial identity, timeframe, UTC boundaries and observed data quality when calculating indicators.
5. Specify treatment of missing market intervals, market closures, gaps, and unusual/invalid OHLC observations. Do not silently forward-fill without an explicit rule.
6. Separate calculation services, API response schemas and frontend visualization. Keep indicator calculations independently unit-testable.
7. Test numerical results against hand-calculated or trusted reference series, edge cases, insufficient history and cross-timeframe isolation.
8. Avoid relying on estimated freshness as a proof of data completeness.

### Recommended first milestone

**Phase 6.1 — Indicator requirements and mathematical contracts (no coding initially).** Confirm indicator set, formulas, warm-up requirements, gaps policy, precision choices, API shape, chart overlay expectations and acceptance tests. Then implement one indicator at a time.

## 12. Closure checklist

- [x] Phase 5 architecture and design decisions documented.
- [x] Phase 5 implementation and operational limitations documented.
- [x] Phase 5.7.1 README content prepared.
- [ ] Latest full backend regression and lint results recorded.
- [ ] Latest frontend lint/build results recorded.
- [ ] Final manual one-click/restore/failure acceptance recorded.
- [ ] README, decision record and code reviewed in the local repository.
- [ ] Final documentation/code commit created and pushed; hash recorded.
- [ ] Phase 5 formally closed and Phase 6 chat opened.

**Handoff rule:** This record can be used to begin Phase 6 planning, but do not replace unresolved Phase 5 verification with assumed success. Preserve the Phase 4 invariants and the local-only scope.
