# **Phase 3 — Database Design & Persistence Decision Record**

**Project:** MarketLens AI — AI-Powered Gold (XAU/USD) Trading Research & Decision Support System\
**Phase:** 3 — Database Design & Persistence\
**Status:** Completed\
**Record Date:** November 26, 2026\
**Purpose:** Architecture Decision Record (ADR), technical documentation, database schema reference, and handoff for the next development-phase chat.

## **1. Context and Goals**

MarketLens AI is a personal-use, localhost-only application designed to support evidence-based XAU/USD trading research.

The application will eventually combine historical market data, technical indicators, economic news, LangGraph AI research workflows, MCP tools, backtesting, and machine learning experiments.

Phase 3 focused on building the database and persistence foundation required to support these features.

The primary objectives were:

- Establish a reliable PostgreSQL schema.
- Preserve historical market data accurately.
- Prevent duplicate candle records.
- Support auditable corrections to historical data.
- Track market data ingestion.
- Persist AI research jobs and results.
- Support concurrent background workers safely.
- Implement transaction-safe operations.
- Verify backup and recovery procedures.

**Architecture decision:** Continue using a modular monolith with selective Ports and Adapters architecture. PostgreSQL runs locally through Docker.

Cloud deployment and paid real-time market data were excluded from this phase.

## **2. Core Architecture Decisions**

| Area                   | Decision                           | Rationale                                       |
| ---------------------- | ---------------------------------- | ----------------------------------------------- |
| Database               | PostgreSQL 16                      | Transaction safety, constraints, JSONB, locking |
| Database hosting       | Local Docker                       | Consistent with personal-use deployment         |
| ORM                    | SQLAlchemy 2.0                     | Organized Python database interaction           |
| Migrations             | Alembic                            | Version-controlled schema changes               |
| Database driver        | Psycopg                            | PostgreSQL connectivity                         |
| Repository pattern     | Separate persistence layer         | Maintainable application architecture           |
| Transaction management | Caller-controlled                  | Atomic business operations                      |
| Financial values       | Decimal / NUMERIC                  | Accurate price representation                   |
| Time handling          | UTC timestamps                     | Consistent historical market data               |
| Job queue              | PostgreSQL-backed                  | Avoid unnecessary infrastructure                |
| Worker concurrency     | `FOR UPDATE SKIP LOCKED`           | Prevent double claiming                         |
| Worker ownership       | Lease token and worker ID          | Protect against stale workers                   |
| Lease clock            | PostgreSQL `clock_timestamp()`     | Consistent expiration decisions                 |
| Testing                | Dedicated PostgreSQL test database | Isolation from application data                 |
| Backup                 | `pg_dump -Fc`                      | Reliable custom-format database backups         |
| Restore                | `pg_restore`                       | Recover schema and records                      |

## **3. Database Schema and Table Definitions**

**This section is the database reference for future development phases.**

Phase 3 implemented eight application tables and one Alembic migration-tracking table.

The column names below are based on the schema output and Phase 3 implementation records. The exact physical types for every column have not all been independently rechecked against the final migration; the migration and live schema remain authoritative.

### **3.1 Table:&#x20;**`instruments`

**Purpose:** Store the identity of trading instruments supported by MarketLens AI.

| Column           | Type         | Description                   |
| ---------------- | ------------ | ----------------------------- |
| `id`             | BIGINT       | Primary key                   |
| `symbol`         | VARCHAR(20)  | Unique instrument symbol      |
| `base_currency`  | VARCHAR(10)  | Base currency                 |
| `quote_currency` | VARCHAR(10)  | Quote currency                |
| `display_name`   | VARCHAR(100) | Human-readable name           |
| `is_active`      | BOOLEAN      | Whether instrument is enabled |
| `created_at`     | TIMESTAMPTZ  | Record creation timestamp     |

Example:

| symbol  | base_currency | quote_currency | display_name     |
| ------- | ------------- | -------------- | ---------------- |
| XAU/USD | XAU           | USD            | Gold / US Dollar |

**Constraints:** Primary key on `id`, unique symbol.

**Relationships:** One instrument can have many market data series and research jobs.

### **3.2 Table:&#x20;**`market_data_sources`

**Purpose:** Identify market data providers and preserve their provenance.

| Column        | Type         | Description                 |
| ------------- | ------------ | --------------------------- |
| `id`          | BIGINT       | Primary key                 |
| `code`        | VARCHAR(50)  | Unique provider identifier  |
| `name`        | VARCHAR(100) | Provider name               |
| `description` | TEXT         | Optional description        |
| `is_active`   | BOOLEAN      | Whether provider is enabled |
| `created_at`  | TIMESTAMPTZ  | Record creation timestamp   |

**Constraints:** Primary key on `id`, unique `code`.

**Relationships:** One source can provide multiple market data series.

The initially planned market data provider is Dukascopy. The provider integration itself was not implemented in Phase 3.

### **3.3 Table:&#x20;**`market_data_series`

**Purpose:** Identify a distinct stream of market data.

| Column          | Description                                   |
| --------------- | --------------------------------------------- |
| `id`            | Primary key                                   |
| `instrument_id` | Foreign key to `instruments.id`               |
| `source_id`     | Foreign key to `market_data_sources.id`       |
| `feed_code`     | Provider-specific market data feed identifier |
| `quote_type`    | Bid, ask, or mid quotation type               |
| `price_unit`    | Price-unit information for the series         |
| `created_at`    | Record creation timestamp                     |

**Design decision:** A market data series must distinguish the instrument, provider, feed, and quote type.

The candle timeframe is stored on the candle and import records in the implemented design.

**Relationships:** One series can contain many candles and data import operations.

**Data integrity rule:** Market data from different series must not be combined without an explicit transformation.

### **3.4 Table:&#x20;**`market_candles`

**Purpose:** Store canonical historical OHLC candle data.

| Column                    | Description                              |
| ------------------------- | ---------------------------------------- |
| `id`                      | Primary key                              |
| `series_id`               | Foreign key to `market_data_series.id`   |
| `timeframe`               | Candle timeframe, such as M1 or H1       |
| `open_time`               | Candle opening timestamp in UTC          |
| `open`                    | Opening price                            |
| `high`                    | Highest price                            |
| `low`                     | Lowest price                             |
| `close`                   | Closing price                            |
| `volume`                  | Volume, nullable when unavailable        |
| `is_complete`             | Indicates whether the candle is complete |
| `current_revision_number` | Current version of candle data           |
| `created_at`              | Record creation timestamp                |
| `updated_at`              | Last update timestamp                    |

**Important constraint:** Unique candle identity is determined by:

```
(series_id, timeframe, open_time)
```

This prevents duplicate canonical candles for the same series and timestamp.

**Design decisions:**

- Store price values using exact numeric types.
- Preserve UTC timestamps.
- Do not treat unavailable volume as zero.
- Prevent silent historical price modifications.
- Track authorized corrections through revision records.

### **3.5 Table:&#x20;**`market_candle_revisions`

**Purpose:** Maintain an audit history of historical candle values and corrections.

| Column            | Type          | Description                        |
| ----------------- | ------------- | ---------------------------------- |
| `id`              | BIGINT        | Primary key                        |
| `candle_id`       | BIGINT        | Foreign key to `market_candles.id` |
| `revision_number` | INTEGER       | Revision sequence                  |
| `open`            | NUMERIC(20,8) | Recorded opening price             |
| `high`            | NUMERIC(20,8) | Recorded high price                |
| `low`             | NUMERIC(20,8) | Recorded low price                 |
| `close`           | NUMERIC(20,8) | Recorded closing price             |
| `volume`          | NUMERIC(24,8) | Recorded volume                    |
| `is_complete`     | BOOLEAN       | Recorded completeness              |
| `import_id`       | BIGINT        | Related market data import         |
| `recorded_at`     | TIMESTAMPTZ   | Revision timestamp                 |
| `reason`          | VARCHAR(100)  | Reason for the revision            |

**Constraints:**

- Primary key on `id`.
- Unique `(candle_id, revision_number)`.
- Foreign keys to `market_candles` and `market_data_imports`.

**Design decision:** Historical corrections are versioned and auditable.

This matters because future backtesting and ML research must distinguish data corrections from original observations.

### **3.6 Table:&#x20;**`market_data_imports`

**Purpose:** Track the execution, progress, and results of historical market data ingestion.

| Column                     | Description                            |
| -------------------------- | -------------------------------------- |
| `id`                       | Primary key                            |
| `series_id`                | Foreign key to `market_data_series.id` |
| `timeframe`                | Timeframe being imported               |
| `requested_start`          | Requested historical range start       |
| `requested_end`            | Requested historical range end         |
| `status`                   | Import lifecycle status                |
| `attempt_count`            | Number of attempts                     |
| `received_count`           | Number of records received             |
| `inserted_count`           | Number of records inserted             |
| `duplicate_count`          | Number of existing records encountered |
| `invalid_count`            | Number of invalid records              |
| `correction_count`         | Number of historical corrections       |
| `last_committed_open_time` | Latest persisted progress checkpoint   |
| `heartbeat_at`             | Latest activity timestamp              |
| `error_message`            | Failure information                    |
| `started_at`               | Import start timestamp                 |
| `updated_at`               | Last update timestamp                  |
| `finished_at`              | Import completion timestamp            |

**Design decisions:**

- Import progress must be persisted.
- Repeated ingestion must not create duplicates.
- Partial failures must be diagnosable.
- Import operations should support retrying without losing completed work.
- Actual candle writes must remain transaction-safe.

**Important distinction:** Import tracking and the full external market data ingestion connector are separate components. The tracking layer is implemented; the Dukascopy connector remains future work.

### **3.7 Table:&#x20;**`research_jobs`

**Purpose:** Persist AI research requests and manage background worker ownership.

| Column             | Type         | Description                     |
| ------------------ | ------------ | ------------------------------- |
| `id`               | UUID         | Primary key                     |
| `instrument_id`    | BIGINT       | Foreign key to `instruments.id` |
| `status`           | VARCHAR(20)  | Job execution state             |
| `request_payload`  | JSONB        | Research request parameters     |
| `attempt_count`    | INTEGER      | Number of execution attempts    |
| `max_attempts`     | INTEGER      | Maximum permitted attempts      |
| `priority`         | SMALLINT     | Queue priority                  |
| `created_at`       | TIMESTAMPTZ  | Creation timestamp              |
| `started_at`       | TIMESTAMPTZ  | First execution timestamp       |
| `finished_at`      | TIMESTAMPTZ  | Completion/failure timestamp    |
| `next_attempt_at`  | TIMESTAMPTZ  | Retry eligibility timestamp     |
| `lease_expires_at` | TIMESTAMPTZ  | Worker lease expiration         |
| `locked_by`        | VARCHAR(100) | Worker identifier               |
| `lease_token`      | UUID         | Unique ownership token          |
| `last_error`       | TEXT         | Latest failure information      |

**Allowed statuses:**

```
queued
running
completed
failed
cancelled
```

**Important database constraints:**

- `attempt_count >= 0`
- `max_attempts > 0`
- `attempt_count <= max_attempts`
- Running jobs must have worker ownership credentials.
- Nonrunning jobs cannot retain active lease credentials.

**Concurrency decision:** Workers claim jobs using `SELECT ... FOR UPDATE SKIP LOCKED`.

**Time authority:** PostgreSQL's `clock_timestamp()`.

**Recovery policy:** An expired job is requeued when attempts remain, or marked failed when the attempt limit has been reached.

### **3.8 Table:&#x20;**`research_reports`

**Purpose:** Persist generated AI research reports and their supporting metadata.

| Column                  | Description                                      |
| ----------------------- | ------------------------------------------------ |
| `id`                    | UUID primary key                                 |
| `job_id`                | UUID foreign key to `research_jobs.id`           |
| `report_schema_version` | Structured report format version                 |
| `report_content`        | JSONB research output                            |
| `evidence_manifest`     | JSONB supporting evidence and source information |
| `model_info`            | JSONB information about the AI model             |
| `quality_status`        | Report completeness classification               |
| `input_tokens`          | Optional input token count                       |
| `output_tokens`         | Optional output token count                      |
| `estimated_cost_usd`    | Optional estimated model cost                    |
| `created_at`            | Report creation timestamp                        |

**Allowed quality statuses:**

```
complete
limited
```

**Constraints:**

- Primary key on `id`.
- Unique `job_id`, enforcing one report per research job.
- `report_schema_version >= 1`.
- Nonnegative token and cost values where provided.
- Valid report quality status.

**Decision:** Saving the research report and completing the corresponding job must happen within the same database transaction.

### **3.9 Table:&#x20;**`alembic_version`

**Purpose:** Track the currently applied database migration revision.

| Column        | Description                         |
| ------------- | ----------------------------------- |
| `version_num` | Applied Alembic revision identifier |

**Current applied migration:**

```
e2fa48c3300a
```

**Migration file:**

`e2fa48c3300a_initial_marketlens_schema.py`

## **4. Database Relationships**

The implemented relational model can be summarized as follows:

**instruments**

**market_data_series**

**market_candles**

**market_candle_revisions**

**research_jobs**

**research_reports**

Other relationships: market_data_sources → market_data_series; market_data_series → market_data_imports; market_data_imports → market_candle_revisions.

**Relationship rule:** Foreign keys protect referential integrity, while uniqueness and CHECK constraints protect domain-specific invariants.

## **5. Persistence and Transaction Decisions**

### **5.1 Repository responsibilities**

The repository layer performs database access and persistence operations.

Higher-level services coordinate application logic across repositories.

**Decision:** Repositories may flush changes, but the caller owns transaction commit and rollback.

This allows related business operations to remain atomic.

### **5.2 Candle persistence**

Repeated ingestion of an identical candle must not create duplicate records.

Historical corrections must be explicit, authorized, and recorded in `market_candle_revisions`.

### **5.3 Research job claiming**

An eligible research job can be claimed by only one worker at a time.

PostgreSQL row locks prevent competing workers from simultaneously taking ownership of the same job.

### **5.4 Lease renewal**

Lease renewal requires:

- Matching worker ID.
- Matching lease token.
- Running job status.
- Unexpired ownership.

Renewal must not shorten an existing lease.

### **5.5 Expired-job recovery**

Recovery must clear expired ownership credentials.

An expired job can be requeued or failed depending on its remaining attempts.

Locked jobs may be skipped and recovered in a later pass.

### **5.6 Research report finalization**

Report publication and job completion occur atomically.

A stale worker must not publish a completed report after losing ownership.

**Operational rule:** Transactions should be short. Database row locks must not be held during slow LLM or network operations.

## **6. Testing and Verification**

Phase 3 used PostgreSQL integration tests with a separate `marketlens_test` database.

Test coverage included:

- Schema constraints and foreign keys.
- Repository persistence and rollback.
- Idempotent candle insertion.
- Historical candle corrections.
- Import progress tracking.
- Atomic research job claiming.
- Invalid worker ownership rejection.
- Lease renewal and expiration.
- Retry scheduling and attempt exhaustion.
- Concurrent job recovery and finalization.
- Atomic research report persistence.

### **Standard backend verification**

Run from `backend/`:

```
python -m ruff check . --fix
python -m ruff format .
python -m ruff check .
python -m ruff format --check .
python -m pytest -q
```

The user confirmed successful checks during Phase 3 development. No unverified final aggregate test count is recorded.

## **7. Phase 3.7 — Database Backup and Restoration**

A manual database backup-and-restore process was implemented and tested.

**Original database:** `marketlens`

**Original backup:** `backups/marketlens_phase3_20261126_224413.dump`

**Backup format:** PostgreSQL custom archive.

### **Verified results**

| Check                               | Result |
| ----------------------------------- | ------ |
| Backup file created                 | Passed |
| Archive readable                    | Passed |
| Nine tables restored                | Passed |
| Alembic revision matched            | Passed |
| Record counts matched               | Passed |
| Eight foreign keys validated        | Passed |
| Constraint metadata matched         | Passed |
| Index definitions matched           | Passed |
| Sample application records restored | Passed |
| UUID and JSONB values preserved     | Passed |
| Foreign-key relationship preserved  | Passed |

The backup and restoration tests used two isolated databases:

- `marketlens_restore_test`
- `marketlens_restore_verify`

The original `marketlens` database was not used as a restoration target.

### **Backup safety decisions**

- Exclude `backups/` from Git.
- Never commit database archives or credentials.
- Back up before important schema migrations.
- Test restoration using isolated databases.
- Maintain additional protected copies on separate storage.
- Add backup automation when the application begins storing substantial real market data.

## **8. Known Limitations and Deferred Features**

Phase 3 completed the database foundation, not the full trading research application.

The following are still pending:

| Feature                                    | Status          |
| ------------------------------------------ | --------------- |
| Dukascopy historical market data connector | Not implemented |
| Candlestick chart dashboard                | Not implemented |
| Technical indicator calculations           | Not implemented |
| LangGraph research execution               | Not implemented |
| MCP tools                                  | Not implemented |
| Background worker execution loop           | Not implemented |
| Automatic lease heartbeat scheduling       | Not implemented |
| Economic news research                     | Not implemented |
| Backtesting engine                         | Not implemented |
| Machine learning forecasting               | Not implemented |
| Automated backups                          | Not implemented |
| Large historical-data recovery testing     | Not implemented |

These features should reuse the existing schema and persistence layer where appropriate.

## **9. Architectural Rules for Future Development**

The following decisions must be preserved unless a later architecture review explicitly changes them.

**Database integrity:** Maintain foreign keys, uniqueness constraints, and validation rules.

**Financial data:** Preserve exact decimal values, UTC timestamps, series identity, and candle correction history.

**Transactions:** Keep commits controlled by application services or callers. Avoid long-running database transactions.

**Worker ownership:** Validate worker ID, lease token, status, and lease expiration before renewing or finalizing jobs.

**Application structure:** Maintain separation between API routes, schemas, services, repositories, database models, background workers, and AI orchestration.

**Testing:** Continue using `marketlens_test` and add targeted concurrency tests for ownership-sensitive operations.

**Architecture:** Continue with the localhost-only modular monolith. Do not introduce unnecessary distributed infrastructure.

## **10. Next Development Phase Handoff**

### **Completed foundation**

Phase 3 provides:

- PostgreSQL schema and migrations.
- Eight application tables and their relationships.
- SQLAlchemy repository layer.
- Idempotent candle persistence.
- Historical candle revision tracking.
- Market data import persistence.
- Research job claiming and recovery.
- Lease-based worker ownership.
- Atomic research report finalization.
- Integration and concurrency tests.
- Validated manual backup and restoration.

### **Requirements for the next phase**

Before implementing new functionality:

1. Inspect the actual source code, ORM models, migrations, repositories, and tests.
2. Trace the existing data flow from service to repository to PostgreSQL.
3. Reuse the established database schema and transaction boundaries.
4. Avoid creating duplicate models or unnecessary abstractions.
5. Add targeted tests for new functionality.
6. Keep the application localhost-only unless the project scope changes.

The exact scope of Phase 4 should follow the approved Phase 1 development roadmap.

### **Phase completion workflow**

At the end of each phase, continue following:

**Update README → Verify → Commit and push to GitHub → Create Phase Decision Record → Start next-phase chat.**

The decision record serves as the technical context for the next conversation.

## **11. Final Phase 3 Decision**

**Status: Completed**

Phase 3 established the PostgreSQL persistence foundation for MarketLens AI.

The implemented design supports consistent market data storage, auditable historical corrections, persistent research-job management, concurrency-safe worker ownership, and atomic research report publication.

Database backup and restoration were also successfully tested at both the schema and sample-data levels.

**The next phase can build on this foundation without redesigning the existing database architecture.**

**Documentation note:** For the definitive column names, SQL types, defaults, nullability, and constraints, use the applied Alembic migration and PostgreSQL schema. This record preserves the known table structures and architectural contracts, but should not replace direct schema inspection before database-dependent code changes.