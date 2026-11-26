# MarketLens AI

**AI-Powered Gold (XAU/USD) Trading Research & Decision Support System**

## Overview

MarketLens AI is a personal-use, locally hosted research and decision-support application for Gold (XAU/USD). It is being developed incrementally as a complete, maintainable trading research platform and as an AI/software engineering portfolio project.

The planned system combines historical market data, technical indicators, economic news, evidence-backed AI research, strategy backtesting, and machine learning experiments.

The goal is to help users make informed trading decisions through reliable data, deterministic calculations, and structured AI-assisted research.

**MarketLens AI does not execute live trades automatically.**

**Current development status:** Phase 3 — Database Design & Persistence completed. Phase 4 — Market Data Integration is next.

> **Implemented vs. planned:** MarketLens AI currently has a working FastAPI backend, React/Vite frontend foundation, local PostgreSQL infrastructure, database models, Alembic migrations, SQLAlchemy repositories, idempotent candle persistence, historical candle revision tracking, market data import tracking, research-job persistence, lease management, atomic report finalization, and tested database backup/recovery procedures.
>
> External market data ingestion, trading charts, technical indicators, AI research execution, MCP tools, backtesting, and machine learning forecasting are not yet implemented.

## Planned Features

- Import and store historical XAU/USD OHLC candles from a verified provider.
- Display interactive candlesticks with multiple timeframes using TradingView Lightweight Charts.
- Calculate deterministic technical indicators: RSI, EMA, SMA, MACD, ATR, and market-structure signals.
- Retrieve economic news and events relevant to gold, including US CPI, NFP, and Federal Reserve announcements.
- Orchestrate structured, evidence-backed research with LangGraph and the OpenAI API.
- Expose approved, read-only research capabilities through MCP.
- Persist AI research jobs, reports, execution status, and relevant diagnostic information.
- Backtest trading strategies using reproducible historical data and realistic execution assumptions.
- Experiment with ML price forecasts using chronological validation and baseline comparisons.
- Detect stale, incomplete, missing, or invalid market data.

**Future enhancement:** Optional real-time broker data, potentially through MetaTrader 5. Automated live trading remains outside the project scope.

## Technology Stack

| Layer | Technology | State |
|---|---|---|
| Frontend | React, TypeScript, Vite | Phase 2 foundation implemented |
| Frontend quality | ESLint, Vitest, Testing Library | Phase 2 foundation implemented |
| Charting | TradingView Lightweight Charts | Planned — Phase 5 |
| Backend | Python 3.12, FastAPI, Pydantic | Phase 2 foundation implemented |
| Backend quality | Pytest, Ruff | Implemented — Phases 2–3 |
| Database | PostgreSQL 16, Docker Compose | Implemented — Phases 2–3 |
| Database access | SQLAlchemy 2.0, psycopg | Implemented — Phase 3 |
| Database migrations | Alembic | Implemented — Phase 3 |
| Persistence testing | PostgreSQL integration and concurrency tests | Implemented — Phase 3 |
| Quantitative analysis | Pandas, NumPy | Planned — Phase 6 |
| AI model integration | OpenAI API | Planned — Phase 8 |
| AI orchestration | LangGraph | Planned — Phase 9 |
| Tool integration | MCP | Planned — Phase 10 |
| Machine learning | Scikit-learn | Planned — Phase 12 |

Dependency ranges are defined in `backend/pyproject.toml` and the frontend's `package.json`.

Exact resolved versions may change when dependencies are installed or updated. Refer to the respective local environment and `frontend/package-lock.json`.

## Architecture

MarketLens AI follows a **Modular Monolith with Selective Hexagonal Architecture (Ports and Adapters)**.

The application is developed as one backend codebase, with modules organized by business responsibility.

Interfaces and adapters are introduced primarily where external dependencies may change, particularly historical market data providers.

### Planned Domain Modules

- Market Data
- Technical Analysis
- Economic News
- AI Research
- MCP Integration
- Backtesting
- ML Forecasting
- Reporting

The architecture prioritizes correctness, reliability, simplicity, maintainability, and controlled infrastructure costs.

### Planned Market Data Flow

```text
External Market Data Provider
    |
    v
Provider Adapter
    |
    v
Normalization & Validation
    |
    v
Market Data Service
    |
    v
Candle Repository
    |
    v
PostgreSQL
    |
    v
Query Service
    |
    v
FastAPI
    |
    v
React Dashboard
```

The database models, repositories, and candle persistence operations have been implemented in Phase 3.

External provider integration, ingestion orchestration, market data API endpoints, and frontend charting remain future work.

Historical market data will retain its source identity, quote type, timeframe, UTC timestamp, and quality information to support data integrity and reproducibility.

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

The actual background worker execution loop, LangGraph workflow, AI model integration, and frontend research interface remain planned.

The OpenAI model will interpret verified evidence rather than act as the authoritative calculator for market prices, indicators, or trading performance.

### Current Application Connectivity Flow

```text
React (localhost:5173)
    |
    v
HTTP GET /health/db
    |
    v
FastAPI (127.0.0.1:8000)
    |
    v
SQLAlchemy + psycopg
    |
    v
PostgreSQL (127.0.0.1:5435)
    |
    v
SELECT 1
    |
    v
JSON Health Status
    |
    v
React Connectivity Screen
```

`GET /health` verifies that the API responds.

`GET /health/db` verifies database connectivity and reports a failure when PostgreSQL is unavailable.

The current frontend is a development connectivity interface, not the completed trading dashboard.

## Database & Persistence

**Status:** Implemented and tested in Phase 3.

MarketLens AI uses PostgreSQL 16, SQLAlchemy 2.0, and Alembic to maintain structured and reliable data persistence.

The database layer is designed to support historical market data, ingestion tracking, background AI research jobs, and reproducible reports.

### Database Tables

Phase 3 implemented eight application tables and the Alembic migration-tracking table.

| Table | Responsibility |
|---|---|
| `instruments` | Stores supported trading instruments such as XAU/USD |
| `market_data_sources` | Stores market data provider information |
| `market_data_series` | Identifies market data by instrument, provider, feed, and quote type |
| `market_candles` | Stores normalized historical OHLC candles |
| `market_candle_revisions` | Tracks authorized corrections to historical candles |
| `market_data_imports` | Tracks import status, progress, and failures |
| `research_jobs` | Stores research requests, execution status, retries, and worker ownership |
| `research_reports` | Stores research output, evidence, model metadata, and usage information |
| `alembic_version` | Tracks applied database migrations |

**Initial Alembic migration:** `e2fa48c3300a`

For detailed table columns, relationships, constraints, and architectural decisions, see the Phase 3 Decision Record.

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

The external market data ingestion connector is not yet implemented.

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

The queue persistence foundation is implemented, but actual background worker scheduling and execution remain future development work.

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

Integration tests use the separate `marketlens_test` database.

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

## Design Principles

1. Build a reliable **localhost-only**, single-user application instead of introducing unnecessary distributed infrastructure.
2. Keep deterministic market calculations and financial rules in tested Python code.
3. Use AI for grounded research interpretation with validated structured outputs.
4. Preserve market data provenance, timestamps, quote types, freshness, and quality.
5. Make imports idempotent and historical analyses reproducible.
6. Recover research jobs safely after worker failure while enforcing retry and cost limits.
7. Keep database transactions short and preserve atomicity.
8. Use PostgreSQL as the authoritative source for research-job lease expiration.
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

The Phase 3 initial migration is:

```text
e2fa48c3300a
```

Database migrations must be applied before using persistence operations that depend on the application tables.

**Safety:** Back up existing application data before applying potentially destructive migrations.

### 5. Run the FastAPI Server

From `backend/`:

```powershell
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Available development endpoints:

| Endpoint | Purpose |
|---|---|
| `http://127.0.0.1:8000/health` | API process health |
| `http://127.0.0.1:8000/health/db` | PostgreSQL connectivity |
| `http://127.0.0.1:8000/docs` | FastAPI interactive API documentation |

Database persistence services are implemented but are not yet exposed as complete trading or research APIs.

### 6. Start the React Frontend

Open another PowerShell terminal:

```powershell
cd frontend

npm ci

Copy-Item .env.example .env.local

npm run dev
```

Example frontend configuration:

```dotenv
VITE_API_BASE_URL=http://127.0.0.1:8000
```

Open:

`http://localhost:5173`

The current interface is a development connectivity screen.

The planned TradingView-style trading dashboard will be implemented in Phase 5.

**Security note:** Vite variables prefixed with `VITE_` are exposed to the browser. Never store secrets, database passwords, or private API keys in frontend environment variables.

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

The test database must remain separate from `marketlens`.

### 8. Run Frontend Quality Checks

From `frontend/`:

```powershell
npm run lint
npm run test
npm run build
```

These checks validate frontend linting, automated tests, and production-build compatibility.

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

Stop FastAPI and Vite development servers using `Ctrl + C`.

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

MarketLens AI uses a modular backend architecture with separate persistence models, repositories, services, tests, and migration infrastructure.

The following is a high-level representation of the implemented and planned structure, not an exhaustive file inventory.

```text
marketlens-ai/
├── .github/
│   └── workflows/
│
├── backend/
│   ├── app/
│   │   ├── api/
│   │   │   └── health_routes.py
│   │   ├── core/
│   │   │   ├── config.py
│   │   │   └── database.py
│   │   ├── models/
│   │   ├── repositories/
│   │   ├── services/
│   │   └── main.py
│   │
│   ├── alembic/
│   │   └── versions/
│   ├── tests/
│   │   └── integration/
│   ├── pyproject.toml
│   └── alembic.ini
│
├── frontend/
│   ├── src/
│   │   ├── services/
│   │   │   └── healthApi.ts
│   │   ├── test/
│   │   │   └── setup.ts
│   │   ├── App.test.tsx
│   │   └── App.tsx
│   ├── package.json
│   ├── package-lock.json
│   └── vite.config.ts
│
├── docs/
│   ├── phase-1-architecture-decisions.md
│   ├── phase2-decision-record.md
│   └── phase3-decision-record.md
│
├── backups/                 # Local only; excluded from Git
├── compose.yaml
├── .env.example
├── .gitignore
└── README.md
```

New modules and supporting files will be introduced as their development phases require them.

Local `.env` files, Python virtual environments, `node_modules`, and database archives are not committed to Git.

## Development Roadmap

MarketLens AI is a **15-phase project**.

The roadmap provides the development baseline. Implementation details may be refined through testing, technical evaluation, and engineering decisions.

| Phase | Name | Scope | Status |
|---|---|---|---|
| 01 | Requirements & System Design | Define functionality, architecture, module responsibilities, data flows, functional and non-functional requirements, and acceptance criteria. | Completed |
| 02 | Project Setup & Development Environment | Establish Git, FastAPI, React, TypeScript, Docker, local PostgreSQL, environment configuration, linting, and automated testing. | Completed |
| 03 | Database Design & Persistence | Implement database schema, relationships, constraints, indexes, SQLAlchemy repositories, Alembic migrations, research-job persistence, and backup/recovery procedures. | Completed |
| 04 | Market Data Integration | Integrate free historical XAU/USD data; validate and normalize candles; handle provider failures and persist reliable data. | Next |
| 05 | TradingView-Style Dashboard | Build interactive gold candlesticks, timeframes, market overview, chart navigation, and freshness indicators. | Planned |
| 06 | Technical Analysis Engine | Implement deterministic RSI, EMA, SMA, MACD, ATR, trend analysis, and support/resistance. | Planned |
| 07 | Economic News & Market Context | Integrate gold-related news, US CPI, NFP, Federal Reserve events, and macroeconomic context. | Planned |
| 08 | AI Research Foundation | Integrate the OpenAI API, structured outputs, schemas, prompts, evidence handling, validation, and errors. | Planned |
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
- Deterministic calculations must be performed in tested application code.
- Worker ownership and research report publication must use the established transaction and lease rules.

## Architecture Documentation

The following documents preserve the technical decisions and implementation context across development phases:

- [Phase 1 — Architecture Decisions](docs/phase-1-architecture-decisions.md)
- [Phase 2 — Project Setup Decision Record](docs/phase2-decision-record.md)
- [Phase 3 — Database Design & Persistence Decision Record](docs/phase3-decision-record.md)

Each record documents the architecture, implementation decisions, verification results, constraints, and next-phase handoff.

For detailed database table names, columns, foreign keys, transaction rules, research-job lifecycle behavior, and backup validation, refer to the Phase 3 Decision Record and the applied Alembic migration.

## Disclaimer

MarketLens AI is a trading research and decision-support application.

Its calculations, forecasts, backtesting results, and AI-generated research reports do not guarantee future market performance or financial outcomes.

The system is intended to assist with analysis and decision-making, not automatically execute live trades.