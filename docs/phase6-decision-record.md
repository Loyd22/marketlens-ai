# MarketLens AI — Phase 6: Technical Analysis Engine

**Phase Decision Record (PDR) | PDR-006**

| Record metadata | Value |
|---|---|
| Prepared | 2026-12-24 (Asia/Manila) |
| Project | MarketLens AI — XAU/USD trading research and decision support |
| Scope | Phase 6.1–6.8: specifications, architecture, deterministic calculations, API, dashboard integration, verification, and closure |
| Implementation status | Implemented; developer reported verification complete and Phase 6 README pushed to GitHub |
| Evidence status | Source inspection and selected development evidence; final complete test transcript and final commit SHA not recorded here |
| Intended path | `docs/phase6-decision-record.md` |
| Repository | https://github.com/Loyd22/marketlens-ai |
| Next phase | Phase 7 — Economic News & Market Context |

## 1. Executive summary

Phase 6 adds a deterministic technical-analysis engine to the existing local historical-data dashboard. The backend calculates moving averages, momentum, volatility, confirmed market structure, and candidate support/resistance from stored historical OHLC candles. React requests selected calculations, verifies that the returned output dataset matches the loaded chart dataset, and displays the results.

The engine is neither a trading strategy nor an AI model. It does not predict prices, create orders, or imply profitability. It is an evidence-producing module intended for reuse by subsequent research, MCP and backtesting features.

Phase 5 remains responsible for browsing candles, historical refresh, worker progress, and estimated freshness. Phase 6 reads the existing canonical data; it does not replace ingestion or add a separate database for indicator values.

The developer approved requirements and architectural decisions, completed the implementation walkthrough, reported acceptance/regression completion, and confirmed the README Git checkpoint. The updated README was independently observed on the main branch on December 24, 2026. This record and its repository commit remain closure activities.

## 2. Business value and goals

Before Phase 6, users could see historical XAU/USD price candles but had no integrated quantitative assessment. Phase 6 provides reusable, auditable numerical and structural evidence to support research without relying on an LLM to calculate financial values.

Objectives:

- Use consistent mathematical definitions and configurable parameters.
- Ensure candles belong to one authoritative series and timeframe.
- Use only completed candles eligible at an explicit analysis cutoff.
- Make insufficient history, unknown gaps and coverage limitations visible.
- Prevent future candle information from appearing as evidence available earlier in time.
- Provide calculation and dataset identity information for reproducibility.
- Keep rendering and numerical calculations separate.
- Bound request sizes and preserve existing ingestion/data-query behavior.

Non-goals: real-time broker feeds, auto-trading, trade recommendations, strategy performance claims, live execution, economic-news ingestion, LLM research, and ML forecasting.

## 3. Scope and phase decisions

| Milestone | Outcome |
|---|---|
| 6.1 — Requirements and technical specifications | Approved scope, mathematical formulas, parameters, data-quality/warm-up policy, contracts and acceptance criteria |
| 6.2 — Technical analysis architecture | Approved repository inspection, module structure, engine/service design, API/frontend integration and test plan |
| Backend implementation | Domain contracts, validation, numerical indicators, market structure, warm-up/quality, calculation engine, loader, provenance, service, public schemas and API |
| Frontend implementation | Bounded analysis request, fingerprint verification, indicator selection, price overlays, separate panes, structure markers and limited candidate overlays |
| 6.7 — Testing and acceptance | Developer confirmed completion; actual final transcript not supplied |
| 6.8.1 — README update | Completed; updated file observed on GitHub |
| 6.8.2 — Git checkpoint | Developer confirmed push; final SHA not captured |
| 6.8.3 — Decision Record | This document; save and commit to repository |
| 6.8.4 — Chat handoff | Transfer verified context into Phase 7 |

### Principal architectural decisions

| Decision | Rationale / tradeoff |
|---|---|
| Modular monolith, pure calculation domain | Reusable and testable without HTTP, DB or network; no independent service deployment |
| Standard Python numerical implementation | Explicit formulas and edge policies; avoid adding Pandas/NumPy or TA packages solely for this phase |
| Decimal OHLC at storage/domain boundary; validated finite floats for numerical indicator calculations | Preserve canonical price identity while using practical numerical computation; do not claim arbitrary precision for indicator outputs |
| Read-only repeatable-read snapshot | Consistent series, preceding history and requested candles even during concurrent historical refresh; short transaction released before calculation |
| On-demand computation | No persisted analysis results or cache invalidation system; repeated requests incur calculation cost |
| Bounded shared warm-up retrieval | One bounded history read, then independent windows per indicator; prevent longer selected indicators from silently altering another indicator's initialization window |
| Explicit cutoff and availability | Reduce look-ahead errors; distinguish historical pivot location from confirmation time |
| Versioned input/output fingerprints | Detect mismatched candle data and revisions without treating identity checks as proof of freshness or market coverage |
| Backend as numerical authority | Frontend does not implement financial formulas; it validates alignment and renders results |
| Conservative candidate-level display | Keep the chart readable; recency is not level strength or evidence of a strategy |

## 4. Mathematical specification

Notation: p = period, C = close, H = high, L = low, t = candle index. All series outputs are aligned to the source candles. Initial unavailable values are null, not zero-valued estimates.

| Indicator | Default | Definition | Minimum history |
|---|---|---|---|
| SMA | 20 | Arithmetic mean of last p closes | p |
| EMA | 20 | SMA seed; EMA(t) = alpha × C(t) + (1 − alpha) × EMA(t−1); alpha = 2 / (p+1) | p |
| RSI | 14 | Wilder average gains/losses; RSI = 100 − 100/(1+RS) | p+1 |
| MACD | 12, 26, 9 | Fast EMA minus slow EMA; signal = EMA of available MACD line; histogram = line minus signal | slow + signal − 1 for all outputs |
| ATR | 14 | Seed from mean true ranges, then Wilder smoothing | p |

RSI uses close-to-close changes. Initial average gain and loss are arithmetic means over p changes; subsequent Wilder averages are ((p−1) × previous average + current gain/loss) / p. Flat gain/loss returns 50; positive gain with zero loss returns 100; zero gain with positive loss returns 0.

True range is max(H−L, abs(H−previous close), abs(L−previous close)). For the first candle in the calculation window with no previous close, true range is H−L. ATR subsequently uses ((p−1) × previous ATR + current TR) / p.

MACD component availability can differ before the first valid signal and histogram. Availability metadata should be interpreted alongside the per-point fields. Numerical indicators describe historical price behavior; they are not a probability of price movement.

### Parameters and bounds

- Series identifier: positive integer within signed BIGINT range.
- Timeframes: M1, M5, M15, H1, H4, D1; fixed UTC duration policy.
- Standard indicator period: integer 2–500.
- MACD signal period: integer 2–200; fast period strictly less than slow.
- Maximum 10 indicator configurations.
- At least one numerical indicator or market structure selected.
- Maximum 2,000 output candles; 5,000 warm-up candles; 7,000 total input candles.
- Invalid selections and excessive requests fail explicitly rather than silently truncating the API dataset. The frontend intentionally requests a bounded latest range of loaded candles.
- Boolean values are not accepted as integer periods.

## 5. Historical data and warm-up policy

### Candle eligibility

The calculation request selects one financial series identity and timeframe. Use timezone-aware UTC, timeframe-aligned, chronological complete candles. The requested interval is start-inclusive and end-exclusive. Server-derived as_of is min(requested end, current UTC time); a candle is eligible only when its close time (open_time + timeframe duration) is no later than as_of.

Validate positive finite Decimal OHLC, sane high/low relationships, safe float conversion, unique increasing timestamps, matching identity and timeframe, and valid revision numbers when supplied. Do not fabricate missing candles, fill with zeros, or mix providers or quote types.

### Minimum history vs recommended warm-up

Minimum history is the mathematical threshold for a valid output. Recommended warm-up reduces initialization effects or provides structural context; a short warm-up may still produce valid values.

| Calculation | Recommended preceding candles | Default preceding candles |
|---|---:|---:|
| SMA | p−1 | 19 |
| EMA | 5p | 100 |
| RSI | 10p | 140 |
| ATR | 10p | 140 |
| MACD | 5 × (slow+signal) | 175 |
| Market structure | Fixed bounded context | 500 |

The loader retrieves the maximum required history across selected calculations, not their sum. The engine chooses independent windows, computes across preceding and requested candles, then returns requested numerical points only. Structural context can inform latest state and candidate levels even when the source pivot precedes the output range.

### Data quality and availability

The current quality implementation emits limited_warmup (recommended history is short), unknown_gap (timestamp discontinuity whose cause is not verified), and coverage_unverified. Unknown gaps may arise from normal closures or missing data; without an authoritative session calendar they cannot be reliably distinguished. The README wording about suspected missing candles should be interpreted as possible gaps, not a verified separate missing-candle classification. A dedicated missing-candle classifier is not claimed in this record.

Availability states include available, partially_available, insufficient_history and no_data. Availability concerns calculability, not economic significance, historical completeness or live-price freshness.

Warm-up limitations, data gaps, and historical revisions can affect output. Preserve and expose them to consumers. Do not silently treat a mathematically available result as a fully verified dataset.

## 6. Confirmed market structure

The domain detects strict pivot highs and lows using two preceding and two following eligible candles (minimum five completed candles). A swing high must exceed all four neighboring highs; a swing low must be below all four neighboring lows. Equal-price neighbors do not qualify under the strict pivot rules.

Compare each confirmed swing to the preceding swing of its own type:

| Label | Meaning |
|---|---|
| HH | Higher high |
| HL | Higher low |
| LH | Lower high |
| LL | Lower low |
| EH / EL | Equal high / equal low |
| SH / SL | Initial confirmed swing high / low |

Latest HH + HL yields bullish; latest LH + LL yields bearish; mixed, equal or insufficient classifications yield undetermined. This is a structural classification, not a trading recommendation.

The pivot belongs to its own candle; confirmation is available only at the close of the second following candle. The backend returns timestamped confirmation evidence and candidate support/resistance derived from confirmed lows/highs. The frontend may mark a historical pivot location for visual explanation but must not imply the pivot was known at that earlier time. Level segments start at or after confirmation availability.

Candidate levels are not clustered, ranked by strength, or guaranteed to hold. Backend candidate history is not discarded merely to improve the chart. The frontend selects at most three recent supports and three recent resistances, sorting by availability time with pivot time as a tie-breaker. A level without an eligible displayed candle at/after availability need not render.

**Backtest requirement:** future strategy simulation must use availability times rather than retrospective marker positions. Current canonical revisions are not an archival point-in-time reconstruction; true historical replay must separately address revision visibility and data coverage.

## 7. Module architecture

### Backend

| Path relative to backend/app | Responsibility |
|---|---|
| technical_analysis/contracts.py | Typed domain inputs, indicator configurations, result types, availability, structural evidence |
| technical_analysis/exceptions.py | Domain and calculation failure categories |
| technical_analysis/validation.py | Input, range, numerical and bounded configuration validation |
| technical_analysis/indicators/ | Independent SMA, EMA, RSI, MACD and ATR calculators |
| technical_analysis/warmup.py | Historical requirements, shared plan and per-calculation windows |
| technical_analysis/quality.py | Limited warm-up and unknown-gap warnings |
| technical_analysis/market_structure.py | Confirmed swing detection and structural classification |
| technical_analysis/engine.py | Orchestrate pure calculations, candidate levels, timestamp alignment and availability |
| technical_analysis/provenance.py | Canonical fingerprint construction and provenance metadata |
| services/technical_analysis_service.py | Load bounded consistent dataset, calculate analysis, assemble provenance |
| schemas/technical_analysis.py | Public request/response validation and domain mapping |
| api/technical_analysis_routes.py | Dependency wiring, HTTP error translation and endpoint |
| repositories/ | Existing candle retrieval boundary |
| core/ | Existing database/session configuration and snapshot support |

The domain engine has no network or persistence dependency. ORM rows are converted into immutable analysis data within the loader transaction. That transaction ends before calculation. There is no new indicator database table or separate worker.

### Frontend

| Path relative to frontend/src | Responsibility |
|---|---|
| types/technicalAnalysis.ts | API response/request types |
| services/technicalAnalysisApi.ts | Technical-analysis API client |
| hooks/useTechnicalAnalysis.ts | Request planning, loading/error states, abort superseded requests, dataset verification |
| utils/analysisRange.ts | Bounded selected candle range and timeframe time conversion |
| utils/analysisFingerprint.ts | Reproduce canonical output fingerprint and validate identity |
| utils/indicatorSettings.ts | Supported display options, default selections, build request configurations |
| utils/movingAverageOverlays.ts | Convert verified SMA/EMA evidence into price chart series |
| utils/indicatorPanes.ts | Convert indicator points to pane series |
| utils/marketStructureOverlays.ts | Confirmed markers, bounded candidate levels and availability checks |
| components/charts/CandlestickChart.tsx | Render candles and selected analytical overlays/panes |
| components/market/MarketStructureStatus.tsx | Backend structural status, latest swings, candidate levels and warnings |
| components/market/ and App.tsx | Indicator controls, dashboard state and integration |

Default user interface selection: EMA 20 is enabled; SMA 20, RSI 14, MACD 12/26/9, ATR 14 and market structure are optional controls. Initial EMA-only chart is expected behavior; it does not imply that SMA or other indicators were not implemented. Display preferences are not an analysis policy enforced by the backend.

## 8. End-to-end execution flow

```text
Existing historical ingestion / refresh worker
    -> PostgreSQL canonical candles + revisions
    -> Market-data read API -> React candlestick chart

React indicator selection + bounded loaded candle range
    -> POST /api/v1/technical-analysis/calculate
    -> Pydantic request validation / server-derived as_of
    -> TechnicalAnalysisService
    -> TechnicalAnalysisDataLoader
        -> read-only repeatable-read snapshot
        -> resolve active financial series
        -> retrieve shared preceding history + requested complete candles
        -> convert to domain data; release transaction
    -> TechnicalAnalysisEngine
        -> validate / select independent windows
        -> numerical indicators and optional market structure
        -> align values and availability; collect quality warnings
    -> build_analysis_provenance
    -> Public response schema
    -> React useTechnicalAnalysis
        -> compare response identity and output fingerprint
        -> discard superseded or mismatched results
    -> Chart / panes / market structure status
```

Historical refresh remains an independent process. A candle revision between the chart read and analysis read may cause a mismatch even when each API is individually correct. The frontend must not attach analysis calculated from a different output dataset to the visible candles. Refresh or retry against a consistent snapshot instead.

## 9. API contract

**Endpoint:** POST /api/v1/technical-analysis/calculate

Example request (illustrative series ID and historical range; replace with an existing active series and data):

```json
{
  "series_id": 1,
  "timeframe": "H1",
  "start": "2026-12-17T00:00:00Z",
  "end": "2026-12-24T00:00:00Z",
  "indicators": [
    {"type": "ema", "period": 20},
    {"type": "rsi", "period": 14},
    {"type": "macd", "fast_period": 12, "slow_period": 26, "signal_period": 9}
  ],
  "market_structure": true
}
```

The client cannot supply an arbitrary future analysis cutoff. The service derives it from trusted server time and the requested end. Unknown request fields are forbidden. Structured input is the reason for POST; its effects are read-only.

Response includes resolved financial series metadata, timeframe and analysis range, aligned numerical values, optional structural events/state/candidate levels, calculation metadata, availability, quality warnings, and provenance. Indicator points provide their candle time and availability time. Consult the actual Pydantic/OpenAPI contract for exact response fields rather than hard-coding an invented schema.

| Status | Meaning |
|---|---|
| 200 | Valid response, including explicit insufficient-history or no-data availability |
| 404 | Unknown or unavailable financial series |
| 422 | Validation failure or analysis limits exceeded |
| 500 | Invalid stored data or internal calculation/response failure |
| 503 | Database unavailable |

Internal SQL details and database connection information are not returned to the client. Local OpenAPI: http://127.0.0.1:8000/docs.

## 10. Dataset provenance and reproducibility

Calculation version = 1.0.0. Fingerprint version = 1.0.0.

The fingerprint hashes canonical JSON using SHA-256. It includes fingerprint version, series ID, timeframe, and ordered candles. Each candle contributes UTC open time in a consistent representation, normalized decimal-string OHLC, completeness, and revision number. Volume is not included in this fingerprint because the Phase 6 calculations do not consume it.

The input fingerprint includes the retrieved warm-up and requested candle history; the output fingerprint covers requested output candles only. Metadata includes candle counts, first/last input time, computed_at, snapshot mode (repeatable_read), revision policy (latest_canonical), and calculation version.

The frontend verifies the output dataset it can observe. It cannot independently reconstruct a server-only warm-up dataset from visible candles alone. The input fingerprint is an audit identity, not a stored snapshot, signature, guarantee of original historical revisions, or proof of coverage. Reproducing a result requires the same input dataset, configuration, cutoff, and calculation implementation/version. computed_at may differ between otherwise identical calculations.

When formulas, initialization policies, or fingerprint encoding change, deliberately evaluate version compatibility and update regression fixtures. Do not silently interpret old results with a new calculation definition.

## 11. Failure modes, resolutions and safeguards

| Failure / development finding | Root cause or observed symptom | Safeguard / resolution |
|---|---|---|
| Moving-average test import failure | Missing/unavailable indicators package in the local implementation | Establish package and correct imports; rerun module collection |
| Duplicate engine calculate definition | Ruff F811; second method would override the earlier one | Keep one authoritative orchestration method |
| WarmupPlan dataclass import failure | TypeError concerning generated frozen __setattr__ during decoration | Review repeated/decorated class definitions; preserve one valid frozen dataclass |
| Provenance imports unavailable | AnalysisProvenance / build_analysis_provenance could not be imported | Restore public definitions in provenance module and verify imports before broader tests |
| Excessive structure levels | Unbounded historical candidate overlays and sidebar caused unusable chart scaling/layout | Select recent levels per type, cap at 3+3, restrict lines by confirmed availability |
| Frontend missing utility export | TypeScript TS2305 and implicit-any TS7006 in MarketStructureStatus | Share typed selectRecentCandidateLevels export; both chart and sidebar use the selection policy |
| No SMA on initial chart | EMA-only default selection | Indicator controls enable SMA and other optional calculations |
| Request overtaken by a new selection | Stale network response may no longer correspond to displayed data | Abort superseded requests and guard result identity |
| Concurrent historical correction | Chart and analysis may read different revisions | Consistent backend snapshot plus frontend output fingerprint |
| Insufficient warm-up or unexpected gaps | History may be limited or coverage unverified | Explicit nulls, availability and warnings; do not fabricate data |

The import/build problems were reported resolved by the developer before proceeding. Current repository inspection corroborates the existence of the corresponding modules/exports. The original terminal errors are historical evidence, not evidence that the full final regression suite was independently rerun.

## 12. Verification strategy and evidence

### Backend coverage expected from Phase 6

- Domain contracts: valid/invalid series, OHLC, timeframes, timestamps, range, selection, maximum limits, duplicate and chronological validation.
- Mathematical fixtures: hand-computable SMA/EMA/RSI/MACD/ATR, seed behavior, insufficient history, flat and directional inputs, null alignment, finite results.
- Structural tests: strict pivots, same-type comparisons, equal/initial cases, confirmation timing, mixed direction, candidate availability and no future leakage.
- Window and quality tests: minimum vs warm-up history, shared versus independent window, no output, bounded context, gap warnings and coverage disclosure.
- Engine integration: selected calculators, alignment, availability, warnings and output slicing.
- Loader/service/provenance tests: bounded database reads, series identity, eligible cutoff, revision-sensitive deterministic fingerprints and error propagation.
- API tests: request validation, response contract, no-data/insufficient-history handling and HTTP errors.
- Whole-backend regression: protect existing data ingestion, persistence, worker, market-data API and previous behavior.

### Commands used or prescribed for developer verification

Run from backend with the local virtual environment active and required PostgreSQL test configuration:

```powershell
python -m ruff check . --fix
python -m ruff format .
python -m ruff check .
python -m ruff format --check .
python -m pytest tests/unit -k technical_analysis -q
python -m pytest -q
```

From frontend:

```powershell
npm run lint
npm run build
```

Manual browser validation: select timeframe and financial series; toggle each indicator, inspect panes and chart axes, see confirmed markers and limited candidate levels, test refresh/range changes, verify fingerprint status, ensure loading and mismatch errors do not leave obsolete evidence attached to the chart. Historical data should retain freshness/coverage labels. Manual frontend acceptance is the established Phase 6 verification approach; an automated frontend regression suite is not claimed complete.

### Evidence ledger

| Evidence | Status |
|---|---|
| Requirements and architecture | Explicit developer approval in walkthrough |
| Core mechanisms, constants and API | Inspected repository source on main, 2026-12-24 |
| Earlier targeted pytest/Ruff failures | Direct terminal evidence supplied; developer subsequently confirmed resolution |
| Chart evidence | Screenshots showed numerical EMA overlay, fingerprint matched status, structural markers, and three recent candidate levels per type |
| Final backend full regression | Developer reported completion; exact pass/skip count, timing and final warnings unavailable |
| Final frontend lint/build | Developer reported completion after fixes; complete final transcript unavailable |
| README checkpoint | Developer confirmed push; updated README observed on main |
| Performance benchmark | Not measured in recorded Phase 6 evidence |
| Trading effectiveness | Not evaluated; no claim of profitability |

Do not reuse the Phase 4 baseline (1,577 passed, 2 skipped, 1 warning) as a Phase 6 result. If available, append actual final test output and Git commit SHA without inventing either. Source inspection is not execution of the test suites.

## 13. Security, operational and performance boundaries

- Localhost-only personal-use software; PostgreSQL remains local on Docker.
- No secrets committed; reuse existing environment configuration and migrations.
- No external network call or AI model invocation is required by technical analysis.
- Enforce series/timeframe identity, input size and numeric validation at boundaries.
- Keep database snapshot duration bounded and avoid performing calculations inside a long-running transaction.
- Retain existing historical worker retry, lease and transaction ownership semantics without modifying ingestion.
- Avoid presenting an old historical observation as a live price or an unavailable signal as valid.
- No persisted analysis cache; a bounded synchronous API is appropriate for the present workload. Benchmark and profile before introducing vectorization, caching, asynchronous jobs or separate services.
- Dataset identity is not a substitute for authentication or authorization if the system is later exposed outside localhost.
- No statistically validated predictive performance, execution costs, spread/slippage models, or point-in-time backtest framework in Phase 6.

## 14. Deferred work and technical debt

1. Authoritative market-session calendar and verified missing-candle/coverage classification, including holidays and exceptional closures.
2. Final numerical/regression transcript and reproducible performance measurements.
3. Automated frontend regressions for indicator selection, stale response prevention, fingerprint agreement, chart layout and pane interactions.
4. Point-in-time revision reconstruction and rigorous look-ahead controls for future historical replay.
5. Any ranking/clustering or invalidation policy for candidate support/resistance requires a distinct specification and evaluation.
6. Advanced indicator controls, settings persistence and longer-history workflows only when needed and explicitly designed.
7. Economic news/context, AI research workflows, MCP, backtesting and ML remain later phases.

## 15. Phase 7 handoff — Economic News & Market Context

Phase 7 adds fundamental market evidence to technical price evidence. It must not replace the Phase 6 calculation engine or let an LLM infer factual economic releases from memory.

Proposed starting design questions (not approved implementation decisions):

- Which events matter to XAU/USD research (e.g. US CPI, NFP, Federal Reserve events) and what constitutes a usable economic calendar record?
- Which authorized, affordable/free sources and APIs meet the historical coverage, licensing, rate limits and reliability requirements?
- How should event schedule, release time, source publication/retrieval time, actual/forecast/prior values, revisions and unavailable values be represented?
- How will UTC conversions, timezones, reschedules, corrections and point-in-time evidence be handled?
- Does Phase 7 require new persistence, provider ports/adapters, bounded historical imports and retrieval endpoints? Inspect the current repository before deciding.
- How should the Research Center display relevant economic context and disclose stale or missing news?
- How can upcoming research agents consume trustworthy evidence without adding LLM summarization or trading signals prematurely?

Preserve the approved architecture: modular monolith with selective hexagonal boundaries, FastAPI, React/Vite, local PostgreSQL, existing authoritative historical series, read-only research, deterministic calculations, evidence provenance, and no automated execution. Avoid adding Redis, Celery, microservices or paid feeds by default.

Phase 7 begins with requirements and scope, followed by repository inspection, provider/source evaluation, architecture, implementation, risk-based testing, documentation and Git checkpoint. Do not infer implementation-dependent routes, tables, functions or environment variables without examining the relevant code.

## 16. Closure checklist

- [x] Technical analysis requirements and architectural decisions approved.
- [x] Backend and frontend implementation reported complete.
- [x] Verification and acceptance steps reported complete; evidence limitations documented.
- [x] README updated and pushed (updated content observed on main).
- [ ] Save this decision record to docs/phase6-decision-record.md.
- [ ] Update README phase status to completed and link this record after it exists; clarify unknown-gap versus verified missing-candle wording.
- [ ] Review and commit/push Phase 6 documentation.
- [ ] Prepare Phase 7 chat handoff.

This record preserves design and implementation context; it does not certify production readiness or market performance. The phase is ready for documentation closure based on the developer's reported verification, subject to the outstanding closure checklist.

## 17. Reference documents and source paths

- README.md — current project roadmap, implementation, local setup and verification.
- docs/phase-1-architecture-decisions.md
- docs/phase2-decision-record.md
- docs/phase3-decision-record.md
- docs/phase4-decision-record.md
- docs/phase5-decision-record.md
- Phase 6 backend/frontend source paths listed in Section 7.

Repository inspection on main, December 24, 2026: README, Phase 5 record, analysis route/schema, validation, warm-up, quality, engine, RSI/ATR calculators, market structure, provenance, service, indicator settings, structure overlays and request hook. Earlier Phase 6 repository inspection and the development walkthrough informed the remaining descriptions. No new software changes were made as part of this record.
 