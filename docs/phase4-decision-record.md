# MarketLens AI — Phase 4: Market Data Integration

**Phase Decision Record (PDR) | PDR-004**

| Record metadata | Value |
|---|---|
| Date | 2026-12-16 (Asia/Manila) |
| Project | MarketLens AI — AI-powered XAU/USD trading research and decision support |
| Phase | 4 — Market Data Integration, including 4.7 Historical Downloader |
| Technical acceptance | Accepted for supervised, bounded historical imports |
| Repository closure | Local README update confirmed; final Git review, commit and push not confirmed |
| Next phase | 5 — TradingView-Style Dashboard |
| Repository | https://github.com/Loyd22/marketlens-ai |
| Intended document path | `docs/phase4-decision-record.md` |

## 1. Executive summary and evidence boundary

Phase 4 connects the persistence foundation delivered in Phase 3 to actual historical gold market data. The system can register historical operations, divide them into bounded windows, retrieve provider candles, normalize and validate them, persist canonical financial data and revisions, track attempts, recover interrupted execution and expose durable progress through a local CLI. A separate read-only audit checks committed database evidence.

The local implementation passed the final backend regression: **1,577 passed, 2 skipped, 1 warning in 57.48 seconds**, with Ruff passing and 91 files formatted. Both opt-in workload tests passed separately. Two supervised live H1 BID operations completed on 2026-12-16, covering the same November 1–21, 2026 UTC interval. The first inserted 322 candles and recognized 23 duplicates; the second recognized all 345 as duplicates. Independent audits reported 345 canonical candles and 345 revisions in that interval, with no current-value or provenance mismatches.

**Acceptance is scoped.** These results justify using the historical downloader for supervised, bounded imports. They do not prove complete market-session coverage, full ten-year provider availability, production-grade unattended retrieval, or scalability at the eventual full database size. Phase 5 can use existing persisted data without waiting for a ten-year bulk import.

### 1.1 Evidence hierarchy and repository reconciliation

- Remote GitHub `main` was inspected at the time of preparing this record. Its returned tree SHA was `640c8c61bcb93f09758cda3e59c909941ee966fe` (tree identifier, not a commit SHA). It still contained the Phase 3 baseline, including `backend/migrations/versions/e2fa48c3300a_initial_marketlens_schema.py`, Phase 1/3 records and the pre-Phase-4 README. It did not expose the newer Phase 4 CLI and market data package in that tree.
- The Phase 4 implementation description is based on the newer user-supplied local source snapshots, the updated README, engineering decisions recorded during development, and the actual user-supplied terminal logs. Source snapshots are not necessarily the last local working-tree revision. Final patches discussed during implementation are distinguished from independently re-opened source wherever material.
- The developer confirmed replacing the local README. No final `git status`, staged diff, commit SHA, push output or remote CI result was provided. Do not claim that Phase 4 is already published or that the remote tree matches local code.
- The test results in this record are user-supplied local execution evidence, not tests rerun during PDR preparation. A full final working-tree review was not possible. Before editing Phase 5 code, inspect the actual checkout and reconcile paths/signatures against it.
- Earlier decisions: `docs/phase-1-architecture-decisions.md` and `docs/phase3-decision-record.md` were reviewed from the remote repository. The Phase 3 README and updated Phase 4 README were reviewed from supplied artifacts. The README references a Phase 2 decision record; its presence/content was not independently established in the inspected remote tree.

### 1.2 Status terminology

| Term | Meaning in this record |
|---|---|
| Implemented | Described by inspected local code snapshots or completed development record |
| Verified | Supported by reported passing tests, migration evidence or live execution logs |
| Deferred | Deliberately outside current acceptance or awaiting an operational safety gate |
| Planned | Future implementation; not represented as existing behavior |
| Unconfirmed | Evidence not available to establish the claim |

## 2. Context, objectives and scope

MarketLens AI is a single-user, localhost-only trading research platform and engineering portfolio project. It is not a broker, execution engine, investment advisory service or high-frequency trading platform. It must preserve financial data provenance and reproducibility for later charting, deterministic technical analysis, backtesting, machine learning and grounded AI research.

Phase 4 objectives:

1. Introduce provider-independent historical candle requests and responses.
2. Integrate a free historical source for XAU/USD without requiring a paid real-time feed.
3. Validate time ranges, financial values, timestamps, precision, identity and provider failures before storage.
4. Reuse Phase 3's exact numeric storage, canonical candle identity, revision history and caller-managed transactions.
5. Support durable, sequential historical downloading with bounded windows, retries, request pacing and recoverable progress.
6. Prevent concurrent ownership and stale-executor financial writes.
7. Verify reliability with unit, PostgreSQL integration, concurrency, recovery, workload and live tests.
8. Provide a safe operator workflow and a reusable financial integrity audit.

Scope boundaries: no automated live orders; no streaming feed or automatic scheduled downloader; no cloud deployment; no requirement to import ten years before chart development; no new distributed queue or microservice infrastructure. The dashboard/query API, freshness presentation, indicators, news, LangGraph, OpenAI integration, MCP, strategy backtesting and ML remain later-phase work. Research-job and report persistence inherited from Phase 3 is not the same as an implemented AI research execution worker.

## 3. Completed implementation inventory

| Workstream | Result | Evidence / acceptance |
|---|---|---|
| Provider contracts and mappings | Provider-neutral request, candle, timeframe and quote-type contracts; Dukascopy adapter | Source snapshots, unit inventory and controlled live H1 BID |
| HTTP retrieval and failure classification | Explicit timeouts, bounded HTTP retries, typed exceptions, rate-limit handling | Unit tests; total request deadline deferred |
| Normalization | UTC alignment, valid OHLC, optional volume, exact numeric precision and bounded values | Normalization and persistence tests |
| Single-window ingestion | Resolve registered identity, create import attempt, retrieve outside write transaction, validate and persist | Integration and failure-path tests |
| Historical schema and migration | Operations, windows and linked attempts | Migration/backup evidence; schema tests |
| Historical orchestration | Register full plan, select eligible window, finalize attempts/windows and aggregate progress | Integration, workload and live tests |
| Ownership and recovery | Advisory lock, lease, fencing token, heartbeat, abandoned-attempt recovery | Concurrency/recovery tests; forced process termination reported passed |
| CLI | `plan`, `register`, `execute`, `status`, `list` | CLI unit/integration tests and actual terminal logs |
| Financial audit | `scripts/verify_historical_operation.py` | Read-only audits of Operations 1 and 2 |
| Final regression | Complete backend suite and Ruff | 1,577 passed, 2 skipped, 1 warning |
| Repository closure | Updated local README | Git review/commit/push pending confirmation |

The historical downloader workstream (4.7) progressed through requirements/scope, provider and database assessment, operation lifecycle design, contracts, persistence, planning, orchestration, retry/failure handling, crash recovery, CLI, comprehensive testing, controlled live verification and closure. Technical verification is complete; administrative closure remains conditional on Git review and publishing the verified local changes.

## 4. Architecture and component responsibilities

### 4.1 Architectural continuity

The system remains a modular monolith with selective Hexagonal Architecture (Ports and Adapters). Provider-specific behavior is isolated behind the market-data provider interface; orchestration, validation and financial persistence remain application responsibilities. PostgreSQL provides durable state and concurrency primitives. No Redis, Celery or separate distributed worker platform was introduced for historical downloading.

```mermaid
flowchart TD
    CLI[Historical downloader CLI] --> HS[Historical ingestion service]
    HS --> PL[Historical window planner]
    HS --> CO[Execution coordinator]
    HS --> SU[Heartbeat supervisor]
    HS --> RE[Recovery service]
    HS --> RP[Retry policy]
    HS --> IS[Market data ingestion service]
    IS --> PA[Provider port]
    PA --> DU[Dukascopy adapter and HTTP session]
    DU --> EXT[External historical data]
    IS --> NV[Validation and normalization]
    NV --> WS[Candle write service]
    WS --> DB[(PostgreSQL)]
    CO --> DB
    SU --> CO
    RE --> DB
    HS --> DB
    AU[Read-only integrity audit] --> DB
    DB -. Planned Phase 5 read path .-> API[Market data query API]
    API -. Planned .-> UI[React chart dashboard]
```

This is a logical responsibility diagram, not a literal call graph: provider results return to ingestion before normalization; repository methods mediate database access. Phase 5 boxes are planned.

### 4.2 Code navigation map

Paths are relative to repository root. Local Phase 4 paths below come from supplied source snapshots and the implementation history; confirm them on the current checkout before modifying code.

| Path / symbol | Responsibility |
|---|---|
| `backend/app/core/config.py`, `database.py` | Environment configuration, SQLAlchemy engine and session factory |
| `backend/app/market_data/contracts.py` | `Timeframe`, `QuoteType`, `MarketDataRequest`, `ProviderCandle` |
| `backend/app/market_data/provider.py` | `MarketDataProvider` port |
| `backend/app/market_data/adapters/dukascopy.py` | `DukascopyProvider`, source-specific request mapping and candle conversion |
| `backend/app/market_data/adapters/dukascopy_http.py` | Configured HTTP session, timeouts, retries |
| `backend/app/market_data/exceptions.py` | Structured provider, normalization, ingestion and coordination errors |
| `backend/app/market_data/ingestion_contracts.py` | Import statuses, ingestion request/result, failure codes and execution context |
| `backend/app/market_data/historical_ingestion_contracts.py` | Operation/window statuses, historical request, window plan, progress/statistics/result |
| Historical window planner and historical retry policy in `backend/app/market_data/` | Deterministic interval decomposition and versioned retry decisions |
| `backend/app/services/market_data_ingestion_service.py` | `MarketDataIngestionService`: one request/attempt lifecycle, retrieval, normalization, persistence and failure reconciliation |
| `backend/app/services/market_candle_write_service.py` | `MarketCandleWriteService`, `CandleInput`: insert/unchanged/corrected outcomes and revisions |
| `backend/app/services/historical_ingestion_service.py` | `HistoricalIngestionService`: registration, public execution, window selection and finalization |
| `backend/app/services/historical_execution_coordinator.py` | `HistoricalExecutionCoordinator`, ownership token, advisory-lock and lease operations |
| Historical execution supervisor / guard | Heartbeat lifecycle and checkpoint failure propagation; transactional ownership and import association validation |
| `backend/app/services/historical_recovery_service.py` | `HistoricalRecoveryService`: reconcile durable evidence after expired ownership |
| `backend/app/repositories/historical_ingestion_operation_repository.py` | Operation lifecycle and owned-row access |
| `backend/app/repositories/historical_ingestion_window_repository.py` | Window plan and lifecycle management |
| `backend/app/repositories/historical_ingestion_progress_repository.py` | `HistoricalOperationSnapshot`, durable progress and results |
| `backend/app/repositories/market_data_import_repository.py` | Import lifecycle, linked attempts, counters/checkpoints and abandonment |
| `backend/app/repositories/market_candle_repository.py` | Canonical range/latest/identity reads, conflict-safe insert, correction row lock |
| `backend/app/models/` | SQLAlchemy persistence models and relationships |
| `backend/app/cli/historical_downloader.py` | Operator entry point and explicit execution authorization |
| `backend/scripts/register_market_data_identities.py` | Register required instrument/source/series identities; inspect actual help before running |
| `backend/scripts/verify_market_data_ingestion.py` | Existing ingestion verification utility |
| `backend/scripts/verify_historical_operation.py` | Independent completed-operation read-only SQL audit |
| `backend/tests/unit/`, `backend/tests/integration/` | Deterministic unit and real PostgreSQL integration tests |
| `backend/migrations/versions/` | Alembic revisions; remote baseline and local migration snapshot confirm this directory, not `backend/alembic/` |

### 4.3 Provider and contract rules

- Financial instrument: `XAU/USD`; provider: `dukascopy`; feed: `default`; CLI quote type: BID (`bid` in persisted identity). The adapter's source mapping translates the application identity into provider parameters. The general quote-type contract includes BID/ASK/MID; the inspected adapter maps BID/ASK, not MID. No ASK or MID series is established by the final live evidence.
- Timeframes: `M1`, `M5`, `M15`, `H1`, `H4`, `D1`. The adapter supports these mappings; final live downloader verification is H1 only. A contract supporting a timeframe is not evidence of complete provider coverage for it.
- `MarketDataRequest` normalizes aware timestamps to UTC and rejects empty/reversed intervals. Time ranges are half-open: `[start_time, end_time)`; adjacent windows share a boundary without overlap.
- `ProviderCandle` requires aware opening time, positive finite Decimal prices, valid OHLC relationships, optional nonnegative finite Decimal volume and boolean completeness. Normalization enforces storage precision and timeframe alignment rather than silently repairing invalid financial records.
- The source adapter converts provider numeric values into Decimal (using string conversion where needed). This avoids adding binary floating-point artifacts but cannot restore precision absent from upstream data.
- Retrieval is historical/delayed. Completion status is not proof that a candle set contains every expected market-session timestamp. Provider-specific volume must not be presented as centralized gold-market traded volume without evidence.

## 5. Execution flows and failure semantics

### 5.1 Plan and register

1. CLI parses supported timeframe and canonical UTC calendar dates; rejects invalid/reversed/future requests through its validation path. CLI uses fixed XAU/USD, Dukascopy, default feed and BID scope for registration.
2. `plan` constructs an historical request and window plan without database/provider execution. It reports the logical request budget.
3. `register` verifies configured and actual local database identity, resolves registered financial identity and validates provider window limits.
4. `HistoricalIngestionService.register_operation` persists the operation and all validated contiguous windows in a transaction. A new registration creates a new operation ID even for an identical interval; it performs no provider download.
5. Status and list commands read persisted information without starting historical retrieval.

### 5.2 Execute / resume / recover

```text
CLI execute --execute
  -> validate local database, operation ID and stored execution policy
  -> HistoricalIngestionService.execute_operation
  -> if terminal: return durable result without provider fetch
  -> otherwise acquire global PostgreSQL advisory lock
  -> reload operation state
  -> acquire pending/paused ownership OR recover expired running ownership
  -> reconcile interrupted durable attempt when recovering
  -> start heartbeat supervision and execution loop
  -> select earliest eligible unresolved window
  -> respect persisted retry schedule and configured inter-request pacing
  -> execute one guarded ingestion attempt
  -> finalize window from durable attempt evidence
  -> retry / pause / fail / continue according to policy
  -> aggregate durable result; release execution ownership on terminal/paused stop
  -> stop supervisor; release advisory lock
```

The public execution flow and recovery behavior are supported by the development record and passing integration/CLI tests. The last full `execute_operation` and reconciliation source after all patches was not available as a single final checked-out file; do not rely on this pseudocode for exact private method signatures.

Operation states: `pending`, `running`, `paused`, `completed`, `partial`, `failed`. Window states: `pending`, `running`, `retry_wait`, `completed`, `partial`, `failed`. Attempt states: `pending`, `running`, `completed`, `partial`, `failed`. Completed/partial/failed operations are terminal. A paused operation may resume remaining windows; an expired running operation requires recovery. Do not treat a partial terminal operation as an automatic request to retry failed windows. Explicitly register new bounded work if appropriate after diagnosis.

Execution progress is based on resolved windows and success percentage is separate from progress. Import counters reflect durable attempt outcomes, not in-memory provider progress logs. A provider log saying “83.9%” does not establish missing candles or operation completion.

### 5.3 One-window ingestion and transaction boundaries

```text
Resolve active series and validate execution context
  -> transaction A: initialize import, mark running, commit durable attempt
  -> provider fetch outside financial write transaction
  -> validate returned batch identity/range/order and normalize candles
  -> transaction B: validate ownership and import association; persist batch
       -> new candle: insert canonical + initial revision
       -> identical candle: duplicate; no extra revision
       -> different candle: require explicit authorized correction
       -> update import counters/checkpoint and completed/partial outcome
     commit atomically
  -> orchestrator reconciles import result and finalizes window
```

Known failure paths use structured failure codes. A failed financial transaction must not leave partial canonical/revision writes or committed progress. When commit confirmation is uncertain, inspect durable import evidence rather than blindly retrying or overwriting a completed record. An empty provider result may produce a partial outcome with diagnostics, not an invented zero-price candle. Unexpected errors or lost ownership stop the operation and preserve durable state for investigation/recovery.

Database locks are not held across slow network retrieval or retry waiting. The financial write transaction may be comparatively long for dense batches; this is a deliberate atomicity trade-off and a known scaling/heartbeat risk.

### 5.4 Ownership, fencing and crash recovery

The inspected coordinator defines a PostgreSQL advisory-lock namespace/resource pair (`731942`, `1`), default lease of 120 seconds, and independent heartbeat renewal. An advisory lock is tied to a physical database session; release/invalidation must not return a session still holding the lock to ordinary pool use. The lock is global for the downloader within its database, rather than one lock per series. The service uses a UUID execution token as a fencing credential; owned-row checks validate running status, matching token and unexpired lease using the database clock. The worker renewal path verifies the lock-owning backend session and updates the lease through independent transactions. The inspected supervisor defaults to a 30-second heartbeat; exact final settings must be checked before changes.

A crash can occur after attempt initialization, during retrieval, during persistence, after database commit, or before window finalization. Recovery must use database evidence to distinguish those cases. It reacquires the global lock, takes ownership only after expiration, validates window/attempt identity and history, preserves committed windows, and reconciles an abandoned running attempt only when it has no committed progress or revision evidence. An abandoned attempt consumes the original attempt budget; recovery is not a mechanism for silently resetting retries. A durable terminal attempt is reconciled from its stored result. Inconsistent evidence is a stop condition, not an invitation to delete history.

Actual forced-process termination was added after the earlier simulated KeyboardInterrupt case. The developer confirmed that milestone passed; the final regression later passed. Lease expiry in that test is accelerated by setting the persisted expiry using the PostgreSQL clock. This is not proof of power-loss, server-crash, network-partition or every possible kill-point behavior. The full final test body was not independently retrieved; inspect it locally if extending it.

### 5.5 Retry and stop policy (version 1)

| Failure classification | Policy |
|---|---|
| `provider_timeout`, `provider_connection`, `provider_unavailable` | Retry within the logical attempt budget; pause on exhaustion |
| `unsupported_request`, `invalid_provider_response`, `normalization_failed`, `correction_required` | Fatal; investigate instead of retrying automatically |
| `provider_rate_limited`, unknown/general provider or persistence failure | Suspend/investigate; no blind restart |
| `execution_abandoned` | Retry only through authorized recovery policy, within original budget |

The inspected retry policy computes `min(60, base_delay * 2**(attempt_number - 1))` plus up to 25% positive jitter, maximum 75 seconds. Persist retry scheduling using the PostgreSQL clock. Default historical policy: 7-day windows, 3 logical attempts per window, 5-second base retry delay, 2-second inter-request pacing; allowable window days 1–7, attempts 1–5, retry base 1–60 seconds, request delay 0–300 seconds, policy version 1. The initial request consumes an attempt. HTTP client retries are a separate layer, so the logical attempt budget is not the total HTTP request count. A rate-limit suspension may leave a running operation requiring investigation; cooldown enforcement and a safe operator override/resume procedure remain unresolved.

## 6. Database changes and financial invariants

### 6.1 Migration baseline and evidence

Phase 3 revision: `e2fa48c3300a`. Phase 4 historical persistence migration: `9c707c3a66dc`, revising the Phase 3 migration. The supplied migration file is `backend/migrations/versions/9c707c3a66dc_add_historical_ingestion_persistence.py`. The earlier migration snapshot was reviewed; subsequent local constraint edits must be verified against the final migration/ORM definitions before further migrations.

On 2026-12-06 the reported migration procedure passed all five gates: original database baseline, backup creation, isolated backup restore/fingerprints, primary database upgrade, schema/data preservation. The backup was retained in a local directory outside Git. Use `alembic current` and `alembic heads` when checking the actual checkout; do not infer a current remote schema from the older repository tree. The developer was asked to make a new backup before live verification; no backup command output from that later checkpoint was supplied, so its artifact is unconfirmed.

### 6.2 Tables and relationships

There are ten application tables after adding the historical operation/window tables (plus `alembic_version`). Phase 3 research persistence is retained.

```mermaid
erDiagram
    instruments ||--o{ market_data_series : identifies
    market_data_sources ||--o{ market_data_series : supplies
    market_data_series ||--o{ market_candles : contains
    market_data_series ||--o{ market_data_imports : receives
    market_data_series ||--o{ historical_ingestion_operations : scopes
    historical_ingestion_operations ||--o{ historical_ingestion_windows : divides
    historical_ingestion_windows o|--o{ market_data_imports : attempts
    market_candles ||--o{ market_candle_revisions : versions
    market_data_imports ||--o{ market_candle_revisions : produces
    research_jobs ||--o| research_reports : finalizes
```

Standalone imports may have no associated historical window. A revision belongs to a candle and an import. This ERD shows foreign-key relationships, not every business constraint.

| Table | Purpose and Phase 4 impact |
|---|---|
| `instruments` | Trading identity (XAU/USD, XAU base, USD quote) |
| `market_data_sources` | Provider identity and activity |
| `market_data_series` | Instrument/source/feed/quote identity and price unit; shared with Phase 3 |
| `market_candles` | Canonical OHLC, nullable volume, completeness and current revision number |
| `market_candle_revisions` | Initial observation and authorized changes with import provenance |
| `market_data_imports` | Existing lifecycle/counters/checkpoint extended for linked attempts and structured failure codes |
| `historical_ingestion_operations` | New durable operation-level configuration, status and execution ownership |
| `historical_ingestion_windows` | New ordered historical interval plan, status and retry schedule |
| `research_jobs`, `research_reports` | Existing Phase 3 research persistence; no AI worker execution implied |
| `alembic_version` | Migration metadata |

### 6.3 Historical operation and window columns

`historical_ingestion_operations`: BIGINT `id`, `series_id` foreign key, `timeframe`, `requested_start`, `requested_end`, `window_days`, `accept_correction`, `max_attempts_per_window`, `retry_base_delay_seconds`, `request_delay_seconds`, `retry_policy_version`, `status`, `error_message`, UUID `execution_token`, `lease_expires_at`, `heartbeat_at`, `created_at`, `updated_at`, `started_at`, `finished_at`.

`historical_ingestion_windows`: BIGINT `id`, `operation_id` foreign key, `window_number`, `requested_start`, `requested_end`, `status`, `next_retry_at`, `error_message`, `created_at`, `updated_at`, `started_at`, `finished_at`.

Added to `market_data_imports`: nullable `window_id`, `attempt_number`, `execution_token`, `failure_code`. Existing fields include `series_id`, `timeframe`, request boundaries, status, attempt count (legacy), received/inserted/duplicate/invalid/correction counts, `last_committed_open_time`, diagnostic and lifecycle timestamps. Use `attempt_number` for linked historical attempt sequencing, not the legacy count as a substitute.

Inspected migration constraints/indexes include operation status/configuration/ownership/lifecycle checks, window positive number/range/duration/status/retry schedule/lifecycle checks, unique `(operation_id, window_number)`, unique `(operation_id, requested_start, requested_end)`, unique `(window_id, attempt_number)`, partial unique active-attempt index for a linked window, and indexes on running lease expiration, operation series/timeframe and window operation/status/number. Contiguous full plan coverage and cross-table identity checks also require application validation; uniqueness alone does not exclude arbitrary overlaps. Foreign keys use restrictive deletion semantics. The initially supplied migration snapshot does not establish every later import constraint; inspect the final local migration and model for exact constraint names before generating schema-dependent changes.

### 6.4 Financial data rules

| Invariant | Mechanism / rationale |
|---|---|
| Series identity | Unique `(instrument_id, source_id, feed_code, quote_type)`; never merge different feed or side into the same series |
| Candle identity | Unique `(series_id, timeframe, open_time)`; timeframe belongs to candle/request/operation, not series |
| Numeric accuracy | Prices `NUMERIC(20,8)`, volume `NUMERIC(24,8)`; Decimal in application; no silent precision loss |
| Time | UTC-aware timestamps and half-open interval semantics; do not use local-time strings as canonical keys |
| Financial validity | Positive finite prices; high/low relationships; nonnegative nullable volume; explicit completeness |
| Initial write | Canonical candle and revision 1 (`initial_import`) committed together |
| Duplicate | Same financial values and completeness; no canonical/revision change |
| Correction | Changed values require explicit authorization; create next revision (`accepted_correction`) and update canonical pointer atomically; CLI corrections disabled |
| Audit | Revision records link to source import; checkpoints and counts persisted with financial writes |
| Recovery | No fabricated progress; stale ownership cannot finalize guarded writes; abandoned zero-progress imports retained |

Revision history supports traceability, but a current-value read is not necessarily a point-in-time backtest dataset. Future reproducible research may require explicit revision selection/as-of semantics and snapshot manifests. Never silently fill missing candles, treat NULL volume as zero, convert BID to MID, or substitute synthetic prices for missing market data.

## 7. Technical decisions, rationale and trade-offs

| ID | Decision | Rationale | Cost / alternative considered |
|---|---|---|---|
| P4-D01 | Free historical Dukascopy source initially | Build a usable local research foundation without paid streaming costs | No SLA or guaranteed long-range coverage; MT5/paid feed deferred |
| P4-D02 | Provider port plus adapter | Separate provider mapping and transport from business rules | Extra mapping/contracts; avoid framework-heavy abstractions |
| P4-D03 | Exact identity, Decimal, UTC and half-open intervals | Financial correctness, reproducibility and non-overlapping windows | More validation; presentation conversion must remain separate |
| P4-D04 | Persist provider-native timeframe candles | Preserve timeframe identity; avoid assuming an aggregate equals source candle | Separate retrieval per timeframe; larger storage/network workload |
| P4-D05 | Durable operation/window/attempt model | Resume, diagnose and audit without relying on memory or a terminal session | Extra tables and lifecycle transitions vs one-shot fetch script |
| P4-D06 | Sequential bounded windows, default seven days | Respect source limits, constrain batches and simplify recovery | Slower than parallel retrieval; appropriate for single-user scope |
| P4-D07 | One global advisory lock + DB-clock lease + fencing | Protect against simultaneous/stale executors and recover process failures | Reduced parallelism, database connection/heartbeat complexity |
| P4-D08 | Caller-owned atomic financial transaction; fetch outside transaction | Prevent partial financial writes while avoiding network-held row locks | Dense batch may contend with heartbeat; per-candle writes have measurable overhead |
| P4-D09 | Versioned retry policy, structured errors and explicit stop states | Predictable retry budget, conservative failure handling | Manual investigation required for unknown/rate-limited failures |
| P4-D10 | Persist checkpoints, reconcile durable commit evidence | Do not blindly retry uncertain commits or repeat completed work | Additional reconciliation logic; corruption is a stop condition |
| P4-D11 | Local CLI, explicit execution and database identity checks | Safe, observable manual workflow before dashboard APIs | No scheduling, remote execution or unattended bulk operations |
| P4-D12 | Read-only independent audit | Validate database evidence independently of progress aggregation | Current revision/provenance checks are not a complete historical data audit |
| P4-D13 | Real PostgreSQL tests and opt-in workload benchmarks | Exercise transaction/locking semantics without slowing every test run | Requires isolated migrated test DB; synthetic benchmarks not live speed |
| P4-D14 | No immediate persistence optimization | Measured 330.16 candles/s adequate for intended bounded personal workload | Reassess batch/index/transaction design when larger workloads show a real bottleneck |
| P4-D15 | Separate chart/API work into Phase 5 | Stabilize data foundation before exposing it to UI and analytics | Frontend still connectivity foundation; no complete chart yet |

## 8. Verification evidence and performance baseline

### 8.1 Automated regression (final)

User-supplied final terminal output from `backend/`:

```text
All checks passed!
91 files left unchanged
All checks passed!
91 files already formatted
1577 passed, 2 skipped, 1 warning in 57.48s
```

The warning was `StarletteDeprecationWarning` from `fastapi/testclient.py`: using `httpx` with `starlette.testclient` is deprecated; install `httpx2` instead. This is a dependency maintenance item, not a failed test. No dependency upgrade was authorized for closure. The two skipped workload tests were intentionally opt-in and passed separately. Thus the final collected suite contains 1,579 cases; do not describe the ordinary regression as 1,579 passing.

Earlier inventory (`Pasted text(20261215-155748).txt`) contained 1,575 collected cases before adding cross-table integrity, forced-process termination and two workload tests. It supports the following sample counts, which are historical inventory counts rather than separately measured final pass totals:

| Suite | Collected cases in earlier inventory |
|---|---:|
| Historical ingestion contracts | 376 |
| Historical window planner | 40 |
| Historical retry policy | 87 |
| Rate-limit classification | 12 |
| Historical execution supervisor | 8 |
| Dukascopy provider | 81 |
| Dukascopy HTTP | 26 |
| Market data normalization | 121 |
| Historical CLI unit | 41 |
| Historical CLI integration | 11 (later expanded to 15 including 2 opt-in tests) |
| Historical ingestion service integration | 81 |
| Historical ingestion concurrency | 18 |
| Historical ingestion repositories | 28 |
| Historical ingestion schema | 36 |

Coverage includes request validation, numerical precision, provider exceptions, database constraints, rollback, correction history, repeat imports, stale ownership, concurrent execution, retry scheduling, recovery, terminal idempotency and CLI authorization. Test counts are not coverage percentages; no final statement/branch coverage report was supplied.

### 8.2 Workload benchmark results

| Metric | Dense M1 | Ten-year sparse H1 orchestration |
|---|---:|---:|
| Requested workload | 7 calendar days | 2016-12-01 to 2026-12-01 UTC |
| Windows | 1 | 522 |
| Synthetic candles / revisions | 10,080 / 10,080 | 522 / 522 |
| Import attempts | 1 | 522 |
| Registration duration | Not separately reported | 0.11 s |
| Execution duration | 30.53 s | 53.96 s |
| Throughput | 330.16 candles/s | 9.67 windows/s |
| Average window duration | One batch | 0.1034 s |
| Invalid / duplicate / corrected | 0 / 0 / 0 | 0 / 0 / 0 |
| Result | Completed | Completed; terminal reexecution returned unchanged result |

Overall targeted workload command: **2 passed, 13 deselected in 86.34s**. Test database `marketlens_test`, operation IDs 2906/2907 in that run (fixture-owned, not application operations). Dense M1 deliberately includes synthetic weekend timestamps. Sparse orchestration supplies one candle per window; neither workload proves a complete ten-year market dataset. Request pacing was disabled and provider mocked. Timings represent end-to-end local execution, not pure SQL or network throughput. No percentile distribution, memory profile, full-size storage benchmark or repeated-run variance was measured.

Earlier capacity planning estimated approximately 4.6 million candles across six timeframes over ten years, roughly 3,132 seven-day logical windows, at most 9,396 logical attempts with default retry budget, and a 10–20 GB local storage allowance. These are planning estimates, not observed production size or a commitment to import that range. At 330.16 candles/s, a simplistic dense-throughput extrapolation for 4.6 million is about 3.87 hours of processing, excluding material network/retry/database-growth effects; do not treat it as a download ETA or add overlapping overhead estimates as if measured independently.

### 8.3 Controlled live verification (2026-12-16 local time)

Both operations used real Dukascopy XAU/USD BID H1, default feed, series ID 1 in `marketlens`. The requested UTC interval was `[2026-11-01T00:00:00Z, 2026-11-21T00:00:00Z)`, with windows November 1–8, 8–15, 15–21. Each returned 115 candles. Provider logs showed two batches per window; this does not establish an HTTP request count or full market-session coverage.

| Metric | Operation 1: initial | Operation 2: separate reimport |
|---|---:|---:|
| Status | completed | completed |
| Total/completed windows | 3/3 | 3/3 |
| Received | 345 | 345 |
| Inserted | 322 | 0 |
| Duplicates | 23 | 345 |
| Corrected / invalid / unprocessed | 0 / 0 / 0 | 0 / 0 / 0 |
| Import attempts | 3 (one each) | 3 (one each) |
| Exit code | 0 | 0 |
| Canonical candles within range | 345 | 345 |
| Total revisions within range | 345 | 345 |
| Incomplete candles | 0 | 0 |
| Missing current revision | 0 | 0 |
| Revision value mismatch | 0 | 0 |
| Current import provenance mismatch | 0 | 0 |
| Independent audit | PASSED | PASSED |

The initial operation was pending with zero progress before execution. Its provider log span ran from 00:15:16.408 to 00:15:25.976 local time (~9.57 seconds, excluding final finalization); sum of logged fetch durations ~4.70 seconds. The second operation's observed provider span was 00:20:54.416 to 00:21:05.104 (~10.69 seconds). These are observations, not a guaranteed service-level target.

Operation 1 was executed again after completion: the CLI printed `Retrieve terminal result`, exit code 0, no reported Dukascopy download logs; independent audit retained 3 attempts, 345 candles and 345 revisions. This establishes execution-level idempotency for the observed test. Operation 2 establishes financial-data idempotency for the unchanged provider dataset: three new audit attempts but no new financial records. The interval already contained 23 candles from earlier ingestion; do not infer total database candles from this interval's counts.

### 8.4 Independent integrity audit scope

`python -m scripts.verify_historical_operation --operation-id <id>` uses SQL in a `REPEATABLE READ, READ ONLY` transaction, checks local database identity, completed operation ownership release, ordered contiguous windows, linked attempt status/identity/range/numbering, counters/checkpoint range, revision counts per import, canonical/current revision value equality and latest provenance. `IS DISTINCT FROM` handles nullable volume correctly. It reports range counts and incomplete candles. It is not a comprehensive validator of every revision chain, exact expected market session schedule, every processed timestamp, or all external source values. The supplied audits show zero issues in checked metrics, not universal data quality assurance.

## 9. Operator runbook and development baseline

Environment: Windows PowerShell, Python 3.12 virtual environment at `backend/.venv`, React/TypeScript/Vite frontend, PostgreSQL 16 in Docker on local port 5435, SQLAlchemy/psycopg, Alembic, Ruff and pytest. Use project-root `.env` for local secrets; never commit database archives, credentials or temporary test files. Historical provider dependencies are documented as Dukascopy/dukascopy-python/Requests; earlier adapter investigation used dukascopy-python 7.0.0, but exact currently resolved versions must be inspected locally rather than inferred.

From project root, ensure Docker is running. From `backend/` with environment activated and existing migrations applied:

```powershell
python -m alembic current
python -m alembic heads
python -m app.cli.historical_downloader --help
python -m app.cli.historical_downloader plan --timeframe H1 --start 2026-11-01 --end 2026-11-21
python -m app.cli.historical_downloader list --expected-database marketlens --limit 20
python -m app.cli.historical_downloader status --operation-id 1 --expected-database marketlens
python -m scripts.verify_historical_operation --operation-id 1
```

These checks do not authorize a new live download. Fresh installations require the expected schema and registered active market data identities; inspect `scripts/register_market_data_identities.py` and its actual usage. For a new supervised bounded operation, after backup, provider usage review and confirmation no conflicting downloader is running:

```powershell
# Example interval already imported; use an approved new interval only when needed.
python -m app.cli.historical_downloader register --timeframe H1 --start 2026-11-01 --end 2026-11-21 --expected-database marketlens
# Substitute the actual returned operation ID, not an assumed ID.
# python -m app.cli.historical_downloader execute --operation-id <id> --expected-database marketlens --execute
```

CLI exits: 0 completed; 1 execution error/failed/suspended (inspect durable state); 2 argument parsing error; 3 partial; 4 paused; 130 interrupted. Check `$LASTEXITCODE` immediately after execution. Do not repeatedly retry a 429 or unresponsive provider. A running state after interruption may require lease expiry before recovery. Never manually expire a live owner's lease in application use; simulated expiry is a test-only technique. No automatic restart is authorized. Retain backups and diagnose before correction or deletion.

Standard backend regression:

```powershell
python -m ruff check . --fix
python -m ruff format .
python -m ruff check .
python -m ruff format --check .
python -m pytest -q
```

Use isolated migrated `marketlens_test`, never application DB for destructive fixtures. Opt-in workload verification when performance/ownership/persistence changes warrant it:

```powershell
$env:MARKETLENS_RUN_WORKLOAD_TESTS = "1"
try {
    python -m pytest tests/integration/test_historical_downloader_cli_integration.py -k "dense_m1_workload or ten_year_orchestration" -q -s
} finally {
    Remove-Item Env:MARKETLENS_RUN_WORKLOAD_TESTS -ErrorAction SilentlyContinue
}
```

No routine rerun of the already-passed live reimport or expensive benchmark is necessary solely to start Phase 5. Test changes according to risk.

## 10. Known limitations, risk register and deferred requirements

Priority labels describe proposed engineering follow-up, not an observed incident or a new implementation commitment.

| Risk / deferred item | Status / impact | Gate or mitigation |
|---|---|---|
| Total provider retrieval deadline | Unresolved; connect/read timeouts and bounded retries do not bound a multi-page fetch | Before unattended retrieval: enforce end-to-end deadline/cancellation, test slow pagination and repeated responses |
| Provider rate limits and cooldown | Manual suspension; automatic cooldown/resume policy not verified | Confirm terms and Retry-After semantics; persist safe cooldown if implementing automatic resume; do not blindly restart |
| Automated bulk-download permission | Unconfirmed; free historical access does not imply unlimited use | Check provider terms and permitted request volume before sustained imports |
| Historical availability and coverage | Ten-year real coverage unverified; 345 H1 candles only in final live interval | Check calendar/session expectations, holidays/DST, gaps, pagination completeness and data availability; mark coverage uncertain |
| Data freshness | No completed chart-level freshness policy/API | Phase 5 expose latest timestamp, age, coverage/availability and historical vs live label; distinguish scheduled closures |
| Dense transaction vs heartbeat | Potential lease-renewal row-lock contention; 30.53s batch passed | Reassess with larger real data and sustained load; preserve fencing and atomicity; never simply increase timeouts to hide root cause |
| Full-size database performance | No actual millions-of-candles benchmark, memory profile or disk growth verification | Monitor indexes, WAL, storage, query latency and transaction durations during incremental imports |
| Recovery and provenance scalability | Per-attempt revision queries and repeated window scans may grow expensive; index coverage needs verification | Profile actual plans; consider targeted index/bulk read changes only if justified |
| CLI preflight identity | Registration fixed to supported identity; persisted operation preflight needs explicit identity validation before arbitrary externally registered operations | Restrict operator workflow; verify series/source/feed/quote before exposing execution to other paths |
| Terminal preflight and diagnostics | Existing execution preflight may reject terminal retrieval based on current policy; class-only error messages and date-only listing can be limiting | Inspect current CLI; improve safe diagnostics and intraday reporting if needed |
| Direct persistence callers | Candle write service relies on caller transaction/lifecycle rules | Keep write access within guarded application services; do not introduce API bypasses |
| Audit depth | Current revision checks only; no full revision-sequence/as-of evidence or source comparison | Extend targeted audits before backtesting/reproducible ML claims |
| Dependency warning | One known Starlette/httpx deprecation warning | Address as a controlled compatibility update, not closure refactor |
| Backup operations | Phase 4 pre-migration restore validated; later fresh backup artifact unconfirmed; no off-device DR or automatic schedules | Maintain local backups; restore into isolated database periodically; record latest archive privately |
| Scheduled ingestion / live feed | Deferred | No unattended scheduler, automatic restart, streaming MT5 or paid feed in current acceptance |
| AI and quantitative execution | Planned later phases | No claim of implemented indicators, backtest, ML forecasting, LangGraph or MCP execution |
| Repository publication | Unconfirmed; inspected remote remains Phase 3 | Review local diff, commit/push and capture verified commit SHA before handoff |

## 11. Final acceptance and closure status

| Acceptance criterion | Status | Evidence |
|---|---|---|
| Provider integration and valid historical request/candle contracts | Verified within tested scope | Unit tests and real H1 BID retrieval |
| Reliable normalization and exact financial persistence | Verified within tested scope | Integration tests and live audit |
| Durable operation/window plan and import tracking | Verified | Migration, schema/integration tests and live operations |
| Retry, pacing and stop rules | Verified in tested scenarios | Retry/service/concurrency tests; cooldown gate remains |
| Execution ownership and recovery | Verified in tested scenarios | Concurrency, interruption, process termination confirmation and final regression |
| Large-batch and multi-year simulated orchestration | Verified | 10,080 M1 candles, 522 sparse windows |
| Two live operations and both idempotency levels | Verified | Actual CLI and audit logs, zero duplicate financial writes |
| Final lint/format/backend regression | Verified | 1,577 passed, 2 opt-in skipped, 1 known warning |
| Local README update | Confirmed by developer | Updated README artifact and confirmation |
| Git diff review, commit/push, remote CI | Unconfirmed | No final Git output or CI result supplied |
| Unattended or full ten-year live downloads | Deferred / not accepted | Operational and coverage gates unresolved |

**Decision:** Accept Phase 4 technical implementation for the stated bounded supervised use case. Transition to Phase 5 is appropriate once repository closure is recorded; do not block chart development on full historical ingestion. Do not label the entire system production-ready or claim unattended bulk ingestion is accepted.

### 11.1 Repository closure actions

Follow the established phase workflow: README updated → review final changes → commit and push implementation → finalize PDR and commit documentation → next development chat. This PDR was requested before receipt of final Git output; it records the pending state rather than fabricating a commit.

From repository root:

```powershell
git status --short
git diff --stat
git diff --check
# Review actual tracked diff and untracked files; stage only intended changes.
# Inspect staged names and content before committing.
git diff --cached --stat
git diff --cached --check
```

Do not stage `.env`, credentials, backups, virtual environments, test inventories or local data dumps. Use the actual reviewed changes for commits and push to the intended branch. Save this PDR under `docs/phase4-decision-record.md`; add the corresponding README documentation link if absent. Update the closure fields below once confirmed. Do not repeat live downloads just to produce Git evidence.

| Closure evidence | Value |
|---|---|
| Local tested implementation commit SHA | Pending confirmation |
| Remote published branch / commit SHA | Pending confirmation |
| PDR commit SHA | Pending confirmation |
| Remote CI result, if configured | Not checked for Phase 4 |
| Final closure date | Pending confirmation |

## 12. Phase 5 — TradingView-Style Dashboard handoff

### 12.1 Objective and business value

Convert the verified historical data foundation into a usable local gold research interface. Phase 5 is the read/visualization layer: users should be able to select a timeframe, navigate historical candles and understand the source and freshness of data without a live network dependency or automatic download. This unlocks later technical analysis overlays, research workflows, strategy evaluation and ML visualization.

Phase 5 is planned; no chart/query endpoint, frontend component, API schema or dependency version is asserted to exist beyond the inspected Phase 2/3 connectivity foundation. Inspect the local code before choosing exact interfaces and paths.

### 12.2 Inherited dependencies and contracts

- Local application DB `marketlens`, test DB `marketlens_test`, migration baseline `9c707c3a66dc`, registered XAU/USD Dukascopy default BID series (observed live series ID 1; do not hardcode numeric IDs as a general contract).
- Known-good data slice: H1, November 1–21, 2026 UTC (exclusive end), 345 persisted canonical candles and revisions as observed in the live audit. This is a useful manual chart fixture, not a guarantee all six timeframes are populated in the current DB.
- Financial series identity must include instrument/source/feed/quote; timeframe is a query dimension. Do not merge series or infer instrument from candle ID.
- `MarketCandleRepository.list_in_range` and `get_latest` were inspected in remote Phase 3 baseline: range reads use inclusive start/exclusive end, ascending open time and a default limit 1000; latest reads select descending then reverse to chronological order, default 200; baseline max query limit 5000. These are candidate reusable methods, not guaranteed unchanged local signatures. Inspect them before designing the API. In particular a range query limit selects earliest rows, not the most recent rows; choose initial chart loading behavior deliberately.
- `backend/app/api/health_routes.py`, `backend/app/main.py`, `frontend/src/App.tsx`, `frontend/package.json`, frontend health/config/test files and local repository/session factory are starting points for inspection. The remote tree does not establish every newer local frontend path. Preserve health endpoints and current setup.
- TradingView Lightweight Charts is the planned chart library. Confirm compatible current package/API, license and attribution requirements when implementing. No installation/version claimed yet.

### 12.3 Proposed read-path architecture

```mermaid
flowchart LR
    UI[React chart and timeframe selection] --> HTTP[FastAPI market data read endpoint]
    HTTP --> VAL[Validated query schema]
    VAL --> SVC[Read/query service]
    SVC --> REPO[Candle and identity repositories]
    REPO --> DB[(Canonical PostgreSQL candles)]
    SVC --> META[Source, interval, freshness metadata]
    META --> HTTP
    HTTP --> UI
```

This is proposed architecture, not existing code. The API must query the local database rather than invoke Dukascopy implicitly on each chart request. Keep query/presentation logic separate from write orchestration. Use deterministic serialization and preserve financial Decimal storage; chart-specific floating-point representation belongs at the display boundary and must not be fed back into canonical persistence or financial calculations.

### 12.4 Proposed grouped implementation plan

| Group | Planned deliverable | Acceptance / verification |
|---|---|---|
| 5.1 Requirements and code inspection | Inspect actual Phase 4 checkout, repositories, models, API/frontend wiring, data availability and query constraints | Clear read contract, no invented existing routes; agree freshness and chart behavior |
| 5.2 Backend market data query | Validated read-only query/schema/service/API; deterministic series resolution, timeframe/range and bounded limit; chronological candles and source metadata | Unit and PostgreSQL API integration tests for identity, ordering, bounds, empty data, malformed requests and unavailable DB |
| 5.3 Frontend data integration | Typed API client and query state; timeframe selection; loading, empty, stale and error behavior | Tests for response validation, selection changes, stale response races and no secret exposure |
| 5.4 Interactive chart | TradingView Lightweight Charts candlesticks, navigation, zoom/pan, selected timeframe and market overview | Correct OHLC/UTC rendering; chart lifecycle cleanup; no duplicate/out-of-order chart points; manual real-data check |
| 5.5 Coverage/freshness and quality | Visible historical/delayed label, latest available timestamp, gaps/availability information and bounded pagination if needed | No claims of live price; scheduled market closures differentiated from missing data where supported; unknown coverage disclosed |
| 5.6 Integration and closure | Backend/frontend regression, manual chart verification, README and PDR | Preserve Phase 4 data integrity, no implicit provider writes, document measured results and unresolved items |

This grouping is a proposed Phase 5 roadmap, not a final approved detailed subphase numbering. Adjust after actual source inspection. Avoid overengineering caching, streaming, separate chart microservices or arbitrary endpoint families before a useful read path works.

### 12.5 Design requirements and failure modes for Phase 5

- Query semantics: explicit series identity, supported timeframe, UTC-aware interval, exclusive end, bounded maximum records. Handle invalid identity and empty range distinctly. Do not trust arbitrary user-selected provider/series without validation. Use stable deterministic sorting and cursor/boundary semantics if adding historical pagination.
- Freshness: show timestamp/source/quote/timeframe and data availability. Current time minus latest candle is not alone proof of missing data because XAU/USD sessions close. Distinguish historical snapshots from live streams, incomplete candles from finalized candles, and unknown coverage from zero observations.
- Frontend: do not coerce missing prices to zero; ensure ascending unique chart timestamps; use UTC epoch conversion deliberately; account for timeframe switching, out-of-order HTTP responses, repeated mounts, resize and cleanup. Do not assume chart library is already installed.
- API reliability: return safe diagnostics for database failure, bounded read queries, local-only configuration, and no credential exposure. No chart request may silently start a download or mutate market data. Use appropriate empty/error semantics after inspecting current FastAPI conventions.
- Test plan: validate identity isolation, exact range boundary, limit, ordering, nullable volume, numeric serialization, unsupported timeframe, no rows, data source metadata, chart transformations, API failures and request race handling. Verify frontend lint/test/build and targeted backend tests; full regression at milestones. Use real local H1 data for manual acceptance and isolated test fixtures for automated writes.
- Future technical analysis: keep indicators deterministic and derived from verified candles; do not introduce RSI/EMA/MACD/ATR or trading signals merely to populate a visually impressive chart. Phase 6 owns the analysis engine.
- Backtesting/ML dependencies: preserve chronology, provenance and quality flags; design future revision/as-of policy and gap handling before using data as a reproducible quantitative dataset.

### 12.6 Next chat starter context

> Continue MarketLens AI Phase 5 — TradingView-Style Dashboard. Phase 4 technical implementation is accepted for supervised bounded historical downloads; local final regression 1,577 passed, 2 intentional workload skips, 1 known warning. Dense M1 benchmark 10,080 candles/revisions in 30.53s, 522 sparse windows in 53.96s. Real Dukascopy XAU/USD BID H1 Operations 1 and 2 completed for [2026-11-01, 2026-11-21) UTC; 345 unique candles/revisions in range, initial 322 inserts + 23 duplicates, reimport 345 duplicates + 0 inserts. Both integrity audits passed. Migration baseline 9c707c3a66dc. Read this PDR, current README, prior architecture and Phase 3 PDR; inspect the actual current repository before any dependent implementation. Reconcile Git publication status because the inspected remote was still Phase 3 when this PDR was written. Start with requirements, existing candle repository/API/frontend inspection and Phase 5 design; do not run another live download or redesign ingestion unnecessarily. Preserve series identity, Decimal/UTC, exclusive interval end and read-only chart behavior. Expose freshness/coverage uncertainty. Use staged mentoring, risk-based testing and exact file paths; no automatic trading or unattended bulk import. The first deliverable is a source-grounded read API/visualization plan, not an invented endpoint or a complete UI implementation before inspection.

## 13. Source and evidence register

The following source identifiers preserve review provenance without publishing private local paths or database credentials. The chat attachments are evidence, not files to commit to Git.

| Source | What was used |
|---|---|
| GitHub `Loyd22/marketlens-ai` `main`, tree `640c8c61bcb93f09758cda3e59c909941ee966fe` | Remote baseline inventory, README and predecessor documentation; remote behind local implementation |
| `docs/phase-1-architecture-decisions.md` (remote blob `b98a1862acb00a2a6273e540e616311dd1283578`) | Architectural continuity and original requirements |
| `docs/phase3-decision-record.md` (remote blob `a884845311fb8113338a06715daca0b8f20437c3`) | Persistence, transaction and backup design |
| Remote `backend/app/repositories/market_candle_repository.py` (blob `68b8d2caf428edaa9af759621a3b61bcff41d80b`) | Existing read/insert/correction primitives; verify local changes |
| Supplied old README `Pasted text(20261215-162456).txt`; updated `README.md` artifact | Phase 3 baseline vs updated Phase 4 scope and runbook |
| `Pasted text(20261127-164851).txt`, `Pasted text(20261205-093549).txt` | Model and write-service financial invariants |
| `Pasted text(20261203-154819).txt`, `Pasted text(20261206-083842).txt` | Provider mappings and provider-independent contracts |
| `Pasted text(20261206-130605).txt`, `Pasted text(20261206-141406).txt` | Migration source and actual backup/restore/upgrade evidence |
| `Pasted text(20261206-135341).txt`, `Pasted text(20261215-024944).txt` | Historical contracts and service source snapshots |
| `Pasted text(20261215-025835).txt`, `Pasted text(20261207-024321).txt` | Coordinator, guard, ingestion, supervisor snapshots |
| `Pasted text(20261215-124012).txt` | Recovery, import repository and retry policy snapshots; later patches documented during implementation |
| `Pasted text(20261215-150431).txt` | Identity registration, verification utility and progress repository evidence |
| `Pasted text(20261215-155748).txt`, `Pasted text(20261215-160046).txt` | Earlier test inventory and CLI integration source including financial integrity test |
| Phase 4 closure conversation, 2026-12-16 | Actual workload logs, live Operations 1/2, audit outputs, final regression and README update confirmation |

Provider usage policy references noted during readiness review: [Dukascopy historical price data documentation](https://wiki.dukascopy.com/en/development/data-export/) and [Dukascopy FAQ](https://www.dukascopy.com/swiss/english/about/faq/). They are follow-up references, not proof of unrestricted bulk-download permission. Current provider terms must be checked before sustained automated usage.

---

**Final decision:** Phase 4 provides the verified historical market data foundation for MarketLens AI. Keep the application local, preserve financial integrity and auditability, proceed with read-only chart functionality in Phase 5, and resolve unattended-download risks before expanding the operational scope. Record final Git publication evidence rather than assuming it.
