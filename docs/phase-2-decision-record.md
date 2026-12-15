# MarketLens AI — Phase 2 Decision Record

**Phase:** 2 — Project Setup & Development Environment
**Status:** Completed (per development-session confirmation)
**Recorded:** 2026-11-11
**Document type:** Phase decision record / engineering handoff
**Repository:** https://github.com/Loyd22/marketlens-ai
**Suggested path:** `docs/phase-2-decision-record.md`

## 1. Purpose and scope

Phase 2 established a working, **localhost-only** development foundation for MarketLens AI, a personal XAU/USD trading research and decision-support application that also serves as an engineering portfolio project.

Phase 2 focused on toolchain setup, repository organization, a basic FastAPI API, a React/TypeScript frontend, PostgreSQL infrastructure, environment configuration, and foundational tests. **No financial-domain tables, market-data ingestion, trading chart, indicators, agents, MCP tools, backtesting, or ML forecasting were implemented in this phase.** These remain assigned to subsequent phases in the project roadmap.

## 2. Decisions adopted

| ID | Decision | Rationale and trade-off | Status |
|---|---|---|---|
| P2-01 | Keep the application on the local Windows machine; do not deploy the application to the cloud. | Simple personal operation, no hosting fees; local startup and backup are the user's responsibility. | Adopted |
| P2-02 | Maintain one Git repository with `backend/`, `frontend/`, `docs/` and root infrastructure files. | Clear separation of concerns without splitting into microservices. | Adopted |
| P2-03 | Use GitHub repository `Loyd22/marketlens-ai` as the remote source of truth. | Version history, cross-phase handoffs, and portfolio visibility. | Adopted; first push confirmed |
| P2-04 | Public source repository, while application and data remain local/private. | Recruiters can inspect code; requires strict secret and personal-data hygiene. | Adopted |
| P2-05 | Use Python **3.12** with a dedicated `backend/.venv` environment. | Isolates Python dependencies from Miniconda base and other projects. | Implemented |
| P2-06 | Manage backend dependencies through `backend/pyproject.toml` and editable development installation (`pip install -e ".[dev]"`). | Reproducible dependency declaration and convenient local development; existing version ranges are not an exact dependency lock. | Implemented |
| P2-07 | Use FastAPI + Uvicorn, with route modules separate from `app/main.py`. | Minimal maintainable HTTP foundation; no premature service/repository abstraction for health checks. | Implemented |
| P2-08 | Keep `GET /health` independent of database availability; add `GET /health/db` for SQL connectivity. | Distinguishes API liveness from database connectivity and makes failures diagnosable. | Implemented; user reports working |
| P2-09 | Use React + TypeScript + Vite for the frontend. | Establishes typed browser application before dashboard development in Phase 5. | Implemented |
| P2-10 | Use ESLint, Vitest, React Testing Library, and TypeScript build checks for frontend quality; Ruff and Pytest for backend quality. | Low-cost automated checks at meaningful milestones. | Implemented; user reports passing |
| P2-11 | Use PostgreSQL **16** in Docker Compose with its own project, named volume, and localhost-only host port **5435**. | Isolates MarketLens from other PostgreSQL containers using host ports 5432–5434; data persists across normal container restarts. | Implemented; SQL query confirmed |
| P2-12 | Keep root database credentials in an ignored `.env`; version only `.env.example`. | Prevents accidental disclosure through the public repository. | Adopted |
| P2-13 | Use Pydantic Settings for backend configuration and SQLAlchemy with psycopg for connectivity. | Centralizes validation and DB access without implementing domain models early. | Implemented per reported Phase 2 integration |
| P2-14 | Restrict FastAPI CORS to explicitly configured local frontend origins. | Permits browser-to-API development calls while avoiding unrestricted origins. | Implemented per reported Phase 2 integration |
| P2-15 | Show only a minimal frontend connectivity screen during Phase 2. | Verifies React → FastAPI → PostgreSQL end-to-end without pulling Phase 5 dashboard work forward. | Implemented; user reports working |
| P2-16 | Test and review in consolidated, **risk-based milestones**, not after every folder or trivial file operation. | Reduces unnecessary ceremony while retaining rigor for authentication, data integrity, numerical calculations, failure handling, and AI behavior. | Adopted for future phases |
| P2-17 | Update the root README and push verified work at the end of each development phase. | Preserves accurate handoffs and a navigable portfolio history. | Adopted; user reports Phase 2 final push complete |

## 3. Development environment observed

The following configurations were observed during Phase 2 rather than inferred from a generic starter template:

| Item | Observed configuration |
|---|---|
| OS | Windows 11 Pro, build 26200, x64 |
| CPU | Intel Core i7-10750H, 6 cores / 12 logical processors |
| RAM | Approximately 15.87 GB system RAM |
| Storage | C: drive free space improved to approximately 56.5 GB |
| Python | 3.12.4, virtual environment created with `python -m venv .venv` |
| Python manager | Miniconda also installed; `.venv` selected in VS Code for the backend |
| Node/npm | Node.js 22.18.0 / npm 10.9.3, NVM for Windows present |
| Git | 2.50.1.windows.1 |
| Docker | Engine 28.4.0; Compose 2.39.2; WSL2 Docker backend |
| Docker allocation | 12 CPUs visible and approximately 7.69 GiB available to Docker at inspection time |
| PostgreSQL | Image `postgres:16`; running server reported PostgreSQL 16.15 |

**Version note:** Backend package installation during Phase 2 resolved FastAPI 0.162.3, Uvicorn 0.54.0, Pydantic 2.14.3, Pytest 9.2.0, Ruff 0.17.4, and HTTPX 0.28.1 at that time. These are *observed install results*, not guaranteed locked versions; consult the checked-in dependency files and local installed environment for the authoritative current state.

## 4. Application and infrastructure boundaries

### 4.1 Current connectivity path

```text
React / Vite (http://localhost:5173)
         |
         | HTTP request, permitted by configured CORS
         v
FastAPI (http://127.0.0.1:8000)
         |
         | SQLAlchemy + psycopg, SELECT 1
         v
PostgreSQL 16 (127.0.0.1:5435 -> container :5432)
         |
         v
Docker named volume: marketlens_postgres_data
```

### 4.2 Health endpoint contracts

- `GET /health`: reports the FastAPI process is responding, without relying on PostgreSQL.
- `GET /health/db`: checks database connectivity with a basic SQL query; reports a controlled unavailable response when the database cannot be reached.

The database health endpoint confirms *connectivity*, not schema correctness, migrations, market-data freshness, or business readiness.

### 4.3 Repository files established or used

```text
marketlens-ai/
├── .github/workflows/            # Reserved for CI; no CI workflow verified in Phase 2
├── backend/
│   ├── app/
│   │   ├── api/health_routes.py
│   │   ├── core/config.py
│   │   ├── core/database.py
│   │   └── main.py
│   ├── tests/                    # API health tests
│   ├── pyproject.toml
│   └── .venv/                    # Local only, ignored by Git
├── frontend/
│   ├── src/App.tsx
│   ├── src/App.test.tsx
│   ├── src/services/healthApi.ts
│   ├── src/test/setup.ts
│   ├── vite.config.ts
│   ├── package.json
│   └── .env.example
├── docs/
│   └── phase-1-architecture-decisions.md
├── compose.yaml
├── .env.example
├── .env                        # Local only, ignored by Git
├── .gitignore
└── README.md
```

*This reflects files discussed and implemented during the phase, not a fresh file-by-file audit of the remote repository. Only populated directories are tracked by Git.*

## 5. Verification evidence and limitations

| Area | Evidence recorded in conversation | Conclusion |
|---|---|---|
| Git | `git init -b main` and `git push -u origin main` succeeded; later user confirmed Phase 2 update was done. | Initial remote setup verified; final milestone push user-confirmed. |
| Backend environment | Activated `.venv` interpreter path shown under `backend/.venv/Scripts/python.exe`; editable install succeeded. | Python isolation and initial dependency installation verified. |
| Backend endpoint/tests | Initial import problem corrected; user later reported health endpoint and checks passed. | Working per user report; no independent execution in this document. |
| Frontend | Vite starter launched; Vitest test mismatch corrected; user reported checks passed. | Working per user report. |
| PostgreSQL | Docker container created; `psql` returned `marketlens`, `marketlens_user`, PostgreSQL 16.15; stop/start succeeded. | Local database connectivity verified. |
| Full integration | User confirmed React/FastAPI/PostgreSQL integration and checks worked. | Completed per user report. |
| Persistent volume | Docker created `marketlens_postgres_data` and container restarted. | Volume exists; a full data-retention and backup/restore test remains for Phase 3. |

Do not interpret successful health tests as verification of market-data correctness, production reliability, or financial analysis features.

## 6. Security and operational decisions

- Bind PostgreSQL's published host port to `127.0.0.1`, not all interfaces.
- Keep `.env`, `.env.local`, virtual environments, `node_modules`, logs, backups, and generated data out of Git.
- Commit sanitized `.env.example` templates only; never copy real credentials or private trade records into them.
- Treat `VITE_` environment variables as **public browser configuration**, never a place for secrets.
- Use a Docker **named volume** for database persistence; a volume is **not** a backup.
- Avoid `docker compose down -v` in normal operation because it removes Compose-managed volumes.
- Public GitHub visibility does **not** imply public hosting, public PostgreSQL access, or a requirement to expose personal trading activity.
- Restrict research tools to read-only permissions in future phases, consistent with Phase 1 decisions.

## 7. Problems encountered and resolutions

| Issue | Cause / interpretation | Resolution |
|---|---|---|
| Docker CLI existed but server connection failed | Docker Desktop/WSL2 engine was stopped. | Started Docker Desktop; `docker info` then showed server information. |
| Python imports marked unresolved in VS Code | Pylance was selecting a Miniconda interpreter, not backend `.venv`. | Selected `backend/.venv/Scripts/python.exe`. |
| Pytest initially could not import `app.main` | Application entry-point file had not been established at the expected import path. | Created FastAPI `app/main.py` and health route files. |
| Vitest starter test failed | Assertion expected older starter heading `Vite + React`, while generated Vite app displayed `Get started`. | Updated assertion to match actual rendered heading. |
| JSON error in `package.json` | Missing comma between `preview` and `test` scripts. | Corrected JSON script syntax. |
| Ruff/Pylance errors during DB setup | Missing `SQLAlchemyError` import and unused imports in route module. | Corrected imports, retained DB error handling at connection boundary. |
| Too many low-value checks | Setup tasks were verified one at a time. | Adopted consolidated, risk-based testing and milestone review. |

## 8. Deferred decisions and explicit non-goals

These items must **not** be assumed complete based on Phase 2:

- Phase 3: domain schema, keys, constraints, indexes, SQLAlchemy models, Alembic migrations, data retention, and real backup/restore procedures.
- Phase 4: free historical XAU/USD provider proof of concept, normalization, ingestion, and candle-quality controls.
- Phase 5: TradingView Lightweight Charts and the user-facing trading dashboard.
- Phases 6–7: deterministic technical indicators and economic/news integrations.
- Phases 8–10: OpenAI research schemas, LangGraph worker execution, checkpointing, and MCP integration.
- Phases 11–12: strategy backtesting and ML evaluation.
- Phase 13: complete cross-feature dashboard integration.
- Phase 14: broader integration tests, failure injection, AI evaluations, security/performance reviews, and operations hardening.
- Cloud hosting and automatic live trade execution remain **out of scope**.

## 9. Phase 3 handoff: Database Design & Persistence

### Inputs from Phase 2

- Running PostgreSQL 16 instance accessible from Windows at `127.0.0.1:5435`.
- Local credentials supplied through ignored root `.env`.
- Basic SQLAlchemy/psycopg connectivity and health endpoint.
- Existing architecture and market-data identity decisions in `docs/phase-1-architecture-decisions.md`.

### Phase 3 design obligations

1. Define instrument, provider, source/quote-series, timeframe, candle, import, research-job, and report entities with clear ownership and relationships.
2. Preserve provenance (provider and quote type), timestamps and timezone, timeframe, OHLC validity, and data quality metadata.
3. Enforce idempotency with PostgreSQL uniqueness constraints; define explicit handling for historical corrections and partial imports.
4. Design migration history and indexes based on real queries, not speculation.
5. Define worker-job ownership and atomic claim/recovery semantics where the schema requires them, without implementing the LangGraph workflow prematurely.
6. Implement and test database backup **and restoration**, not simply named-volume persistence.
7. Add focused tests for constraints, migrations, and data integrity; use representative fixtures.

### Scope discipline

Phase 3 should establish database contracts and persistence. Historical provider ingestion belongs to Phase 4, the chart to Phase 5, and AI orchestration to later phases. Avoid premature adapters, services, or application features that are not needed for schema acceptance tests.

## 10. Decision record maintenance

This document records the decisions made in Phase 2. New material decisions should be documented with their rationale, trade-offs, and verification evidence in the relevant phase record. If a prior decision changes, record the replacement decision and reason instead of silently rewriting the historical context.

**Phase-end rule:** Complete relevant checks, update `README.md` and the phase record, review the diff, then commit and push to GitHub before starting the next phase.
