# MarketLens AI — Phase 7: Economic News & Market Context

**Phase Decision Record (PDR) | PDR-007**

| Record metadata | Value |
|---|---|
| Prepared | 2026-12-30 (Asia/Manila) |
| Project | MarketLens AI — XAU/USD trading research and decision support |
| Scope | Phase 7.1–7.9: requirements, persistence, provider adapters, official-provider integration, ingestion/worker, API, Research Center, verification and closure |
| Implementation status | Implemented; full-system verification reported successful, subject to documented external provider limitations |
| Evidence status | GitHub source and commit inspection; actual local verification results supplied in the Phase 7.8 report; no new tests executed in preparing this record |
| Latest observed checkpoint | `78bb6807f37556c2b7bc6b70fe9406e7e234cdb3` — README update |
| Intended path | `docs/phase7-decision-record.md` |
| Repository | https://github.com/Loyd22/marketlens-ai |
| Next phase | Phase 8 — AI Research Foundation |

## 1. Executive summary

Phase 7 introduces an economic research foundation alongside the existing historical XAU/USD dashboard and deterministic technical-analysis engine. Official economic provider adapters normalize economic events, numerical observations and announcement metadata into typed domain contracts. PostgreSQL stores stable identities, append-only event and observation versions, source provenance, refresh operations, retrieval units and import attempts.

The application exposes validated read-only research queries and a transactional refresh-registration endpoint. A separate local economic ingestion worker executes queued work, retrieves provider information outside the financial write transaction, and persists normalized results and attempt outcomes atomically. The React Research Center displays stored calendar events, observations, revision history, news, provider availability and refresh progress.

Phase 7 intentionally does not interpret economic observations as trading signals. It produces traceable evidence intended for subsequent AI-assisted research and eventual backtesting. It does not execute live trades, add an AI model, implement LangGraph or expose MCP tools.

The verified operational provider is the Federal Reserve. Both controlled live refreshes finished with partial overall coverage due to incomplete news retrieval. BLS website access returned HTTP 403 during provider evaluation and remains disabled/inactive. The BLS Public Data API connectivity probe succeeded, but its time-series adapter and original-release vintage coverage are not implemented or established. Missing values remain missing.

Phase 7.8 reported **2,965 backend tests and 33 frontend tests passed**, zero failures, and live integration verification against local PostgreSQL, FastAPI, React and the economic worker. The exact full terminal transcript was not supplied with the final report. The repository implementation and documented checkpoints were inspected; reported runtime results are distinguished from directly inspected source evidence.

## 2. Business value and approved scope

Technical indicators describe historical market price behavior. Economic calendar events and macroeconomic announcements provide complementary evidence about the conditions that may affect gold and the US dollar. Bringing the two into one personal research application reduces fragmented research workflows, preserves source context, and provides reusable evidence for future AI interpretation.

Objectives:

- Maintain reliable, attributable records of supported US macroeconomic events and announcements.
- Preserve real source timestamps, reference periods, revisions and exact numerical values.
- Make missing observations, incomplete provider coverage and retrieval failures visible instead of inventing substitutes.
- Use authorized, primarily free sources with bounded retrieval and explicit configuration/activation.
- Keep external HTTP work separate from the API request and short database transactions.
- Safely retry eligible retrieval failures, recover abandoned work and prevent stale workers from publishing results.
- Provide a usable calendar, event details, observation history, economic news and refresh monitoring in the existing React application.
- Preserve historical market-data, technical-analysis and existing research-job persistence behavior.

Non-goals: comprehensive worldwide economic calendars; paid or real-time news subscriptions; scraped data obtained by bypassing access restrictions; guaranteed consensus forecasts; economic surprise calculations or predictive models; automatic trading recommendations; historical point-in-time reconstruction guarantees; order execution; AI agents; cloud deployment.

## 3. Milestones and architectural decisions

| Milestone | Outcome |
|---|---|
| 7.1 — Requirements and technical specifications | Approved US-focused event types, provider evaluation, provenance/time precision, refresh and query boundaries |
| 7.2 — Economic persistence | Domain contracts, nine tables, migration, source/event/observation/news repositories, refresh lifecycle, fenced import persistence and PostgreSQL concurrency tests |
| 7.3 — Provider architecture | Provider contracts, capabilities, registry, bounded HTTP transport and normalization; implemented within the provider-integration checkpoint |
| 7.4 — Official provider integration | BLS/Federal Reserve adapters, official RSS metadata, provider validation and documented live access limitations |
| 7.5 — Economic ingestion service and worker | Source initialization, durable planning, batch accounting, deterministic failure policy, ownership/heartbeat, recovery and controlled live ingestion #1 |
| 7.6 — Backend API integration | Public request/response contracts, consistent query repository/service, transactional registration, persisted progress, ten FastAPI endpoints and integration verification |
| 7.7 — Research Center frontend | Typed API client and runtime validation, hooks, calendar, details, revision history, news, provider monitoring, refresh lifecycle, navigation and responsive styling |
| 7.8 — Full-system verification | Backend/frontend suites, actual local API/browser integration, controlled refresh #2, duplicate prevention, correction of calendar filtering defect and regression tests |
| 7.9.1–7.9.2 — README and checkpoint | Updated README observed on GitHub at commit `78bb6807` |
| 7.9.3 — Decision record | This document; save to the indicated path and commit together with final README closure/link |
| 7.9.4 — Phase 8 handoff | Transfer evidence, limitations and approved next-phase scope; no Phase 8 implementation in this record |

### Architectural tradeoffs

| Decision | Rationale and tradeoff |
|---|---|
| Modular monolith with selective Ports & Adapters | Preserve existing architecture; isolate external provider behavior without deploying a separate microservice |
| PostgreSQL as authoritative persistence and queue | Durable progress, constraints, transactions and recovery using existing infrastructure; avoid Redis/Celery/another database |
| Official-provider adapters rather than general web search | Traceable origin and deterministic ingestion; limited coverage, access restrictions, provider-specific formats and incomplete RSS history |
| Explicit source configuration and DB activation | Prevent unintended provider requests after process restart; additional operator responsibility when onboarding or re-enabling a provider |
| Stable identities plus immutable version rows | Preserve revision evidence and avoid duplicate content; more relational tables/joins than overwriting latest values |
| Decimal values and explicit timestamp precision | Retain exact sourced data and avoid fabricated times; downstream consumers must handle unavailable data and variable precision |
| Durable registration separate from execution | API responds without blocking on external requests; an independent local worker must remain running to process queued work |
| One active economic operation globally | Simplifies duplicate/conflict management and local workload supervision; no parallel economic refresh operations |
| Bounded retries and suspension | Protect providers and avoid persistent retry loops; some failures require explicit operator review rather than automatic resumption |
| Read-only repeatable-read snapshots for API queries | Consistent evidence and progress within each response; consecutive page requests are not guaranteed to share the same snapshot |
| Native Fetch, typed contracts, validation and hooks | Matches existing frontend conventions and avoids additional state libraries; runtime validation and cancellation must be implemented explicitly |
| Conservative completeness claims | Partial results can still be useful, but must not appear as verified historical coverage; AI/backtest consumers require explicit availability policy |

## 4. Supported economic domain and source visibility

The current scope is US economic evidence, not a general multi-country calendar.

| Domain type | Supported values |
|---|---|
| Country | `US` |
| Events | `cpi_release`, `nfp_release`, `fed_rate_decision`, `fomc_statement` |
| Indicators | `cpi_mom`, `cpi_yoy`, `core_cpi_mom`, `core_cpi_yoy`, `nfp_change`, `fed_rate_lower`, `fed_rate_upper` |
| Numerical value types | `actual`, `forecast`, `previous` |
| Units | `percent`, `jobs` |
| Event status | `scheduled`, `released`, `postponed`, `cancelled` |
| News category | `inflation`, `employment`, `monetary_policy`, `gold`, `other` |
| Timestamp precision | `second`, `minute`, `date_only`, `unknown` |
| Provider capability | `calendar`, `observations`, `news` |
| Provider coverage | `complete`, `partial` |

An enum or schema-supported indicator is not a claim of live coverage. BLS release ingestion is currently unavailable; a forecast field is only populated from actual sourced information. The current verified Federal Reserve adapter provides numerical interest-rate evidence, not a general forecast or consensus service. News consists of official metadata and links, not unrestricted article scraping or LLM-generated market sentiment.

### Identity and reference-period policy

- Stable US monthly release key: `us:{event_type}:{YYYY-MM}`, with the reference period represented by a month-start calendar date. CPI and NFP include this stable reference period; changing a scheduled release date does not create a different monthly event identity.
- FOMC event key: `us:{event_type}:{meeting_date}` using ISO calendar date; rate decisions and statements have distinct event types. Rescheduled FOMC identity reconciliation may require future explicit rules; a changed meeting date is not automatically inferred to be the same event.
- Observation identity preserves event, source, indicator, value type and reference period. Previous-period values remain associated with the actual earlier reference period rather than being silently folded into the current period.
- Source-specific event versions and observation versions retain original version keys. Stable article keys identify stored news items. An identity with incompatible immutable content is rejected/classified as a conflict, not silently overwritten.
- Numerical values are finite Decimal values. PostgreSQL `NUMERIC(24,8)` supports up to 16 integral and eight fractional digits; values that require silent rounding or exceed the supported magnitude are rejected. NFP changes are whole jobs. API values are serialized as decimal strings, including valid negative values where allowed.

## 5. Provider evaluation, implementation and limitations

### Decisions and actual results

| Source | Implementation | Operational decision |
|---|---|---|
| BLS (`bls`) | Official BLS website release calendar, archive/release parsing, CPI/NFP observations and RSS announcement metadata | Preserve adapter and deterministic tests. Keep disabled/inactive because website requests returned HTTP 403. No access bypass or fabricated observations. |
| Federal Reserve (`federal_reserve`) | Official FOMC calendar, statement parsing, target range observations and official RSS metadata | Enabled and active for verified local operations. Retain partial coverage and actual retrieval evidence. |
| BLS Public Data API v1 | Connectivity probe only (series CUUR0000SA0) | HTTP 200 / REQUEST_SUCCEEDED, 37 records. Not an implemented provider adapter. Time-series values cannot substitute for original release/vintage evidence. |
| Alternative commercial or other economic sources | Not implemented | Evaluate authorization, licensing, coverage, vintage/revision semantics, rate limits, cost and reliability separately before adoption. |

Phase 7.4 provider verification recorded:

- BLS calendar, observation and news website requests: 403 Forbidden.
- Federal Reserve calendar: successful with partial coverage, four events.
- Federal Reserve observations: successful, four released events and four observations.
- Federal Reserve news: successful with partial coverage, four articles.
- No rejected records in successful Federal Reserve probes; no database writes during the provider-only verification.

See [Phase 7.4 provider verification](phase7-provider-verification.md). The reported connectivity probe does not establish unlimited service use or complete release histories. Provider authorization and terms should be reviewed when access patterns or sources change. Do not work around rate limits, access restrictions or missing licensing.

### HTTP transport and normalization

The transport validates the request URL, uses HTTPS with certificate verification, accepts only the configured subset of official hosts (`www.bls.gov`, `api.bls.gov`, `www.federalreserve.gov`), and disallows credential-bearing or unexpected URLs and redirects. JSON POST is restricted to approved BLS API paths. Response handling validates HTTP status, expected media type and bounded body size, and rejects malformed JSON, nonfinite numbers and unsupported response encodings. Header/status handling and per-host pacing are centralized; adapters parse normalized batches rather than writing to the database.

| Setting | Default | Bounds/behavior |
|---|---:|---|
| Connection timeout | 5 s | Positive, at most 60 s |
| Read timeout | 20 s | Positive, at most 120 s |
| Response size | 5 MiB | 1 KiB to 50 MiB |
| Minimum per-host interval | 1 s | 0.5–60 s within the shared transport instance |
| Hidden HTTP retries | 0 | Retry/cooldown policy is owned by ingestion execution |
| Source flags | Both false | Explicitly enable only authorized sources |

These are application-side safety controls, not guarantees of provider quotas or a globally enforced rate limit across multiple processes. Connection/read timeouts are not a hard total wall-clock deadline for an entire multi-request refresh. Heartbeat supervision cannot forcibly interrupt a synchronous request already in progress.

Adapter batches carry provider code, original request, declared coverage, versioned records, rejected-candidate count and warnings. Calendar batches contain events only; observations can include events needed for linking but not articles; news batches contain article metadata only. Partial coverage requires an explanation. Normalization checks source identity, timestamp validity, stable keys, compatible event/indicator identity, URL/provenance, exact numeric storage suitability and conflicting records before fenced persistence.

## 6. Data provenance and temporal correctness

Preserve these separate facts:

| Field/concept | Meaning |
|---|---|
| Scheduled time/date | When a source says an event is planned |
| Released time/date | When release actually occurred, only if supported by source evidence |
| Publication time/date | When the source says a document/announcement was published |
| Provider seen time | Optional time reported or derived from provider evidence according to adapter semantics |
| Retrieved time | When MarketLens retrieved the source information |
| Import attempt | Durable database reference for the ingestion execution that persisted the record |
| Snapshot time | PostgreSQL transaction timestamp associated with a query response |

Timezone-aware stored instants are normalized to UTC. Date-only evidence is stored separately from a precise instant; unknown evidence has neither date nor instant. Minute timestamps cannot include fabricated seconds; second timestamps cannot include microseconds. Import retrieval and snapshot timestamps can retain finer resolution. Absolute publication/release instants and provider-seen times must not be later than the record's retrieval time; future scheduled event evidence is valid.

Source provenance includes provider identity, publisher, source URL, external ID, optional source version, published timestamp/precision, provider-seen time, retrieved time and import-attempt ID. Version/article content hashes provide deterministic evidence identifiers.

The content fingerprint is SHA-256 of canonical JSON with schema version 1 and a record-type discriminator. Keys are sorted and Decimal/date/datetime serialization is deterministic. `retrieved_at`, `provider_seen_at` and `import_attempt_id` are excluded from stable content hashing so a retrieval timestamp change alone is not a revision. Identity/version keys and content hash must be interpreted together. The hash is an integrity aid, not authentication of source truth or proof that all historical versions are present.

**Important temporal boundary:** The query API exposes latest retrieved versions and revision history, not a point-in-time `as_of` endpoint that reconstructs exactly what was known at an arbitrary historical time. Subsequent historical backtesting must use a conservative availability policy tied to actual evidence, publication precision, retrieval and revision visibility. Do not apply a current revised value retrospectively to an earlier trade. Phase 8 should identify the evidence snapshot and its limitations, rather than claim historical point-in-time completeness.

## 7. Persistence architecture

Migration: `backend/migrations/versions/4c44f9b46ce8_add_economic_context_persistence.py`  
Down revision: `9c707c3a66dc`

Phase 7 adds nine economic tables to the previous ten application tables. The developer's schema inspection reported 19 application tables plus `alembic_version`. Both application and integration test databases were reported at revision `4c44f9b46ce8` during Phase 7.8.

| Table | Responsibility and main relationships |
|---|---|
| `economic_sources` | Provider code, name, website, activation. Parent for source-scoped versions, observations, news and refresh units |
| `economic_events` | Stable event identity, country/type/reference period; monthly uniqueness policy |
| `economic_event_versions` | Event/source/version identity, title, status, schedule/release precision, provenance, content hash and import attempt |
| `economic_observations` | Stable event/source/indicator/value-type/reference-period identity |
| `economic_observation_versions` | Observation/version identity, exact value, provenance, content hash and import attempt |
| `economic_news_articles` | Source/article identity, headline/category/description, publication/source metadata and import attempt |
| `economic_refresh_operations` | Durable request bounds, lifecycle, timestamps and lease ownership |
| `economic_refresh_units` | One planned provider/capability/range unit per operation identity, retry budget, status and next retry |
| `economic_import_attempts` | Ordered execution attempts per unit; running/terminal status, execution token, timestamps, counters and diagnostics |

```text
economic_sources 1 ─── n economic_event_versions n ─── 1 economic_events
economic_sources 1 ─── n economic_observations n ─── 1 economic_events
economic_observations 1 ─── n economic_observation_versions
economic_sources 1 ─── n economic_news_articles

economic_refresh_operations 1 ─── n economic_refresh_units
economic_sources             1 ─── n economic_refresh_units
economic_refresh_units       1 ─── n economic_import_attempts

economic_import_attempts    1 ─── n economic_event_versions
economic_import_attempts    1 ─── n economic_observation_versions
economic_import_attempts    1 ─── n economic_news_articles
```

SQLAlchemy models, foreign keys, unique and partial indexes, checks, bounded field lengths, timestamp precision constraints and source/capability validation provide defense in depth. The unique active operation index prevents independently committing simultaneous active operations; one running attempt per unit is enforced. Natural identity uniqueness and version keys protect historical records.

Financial records are written only through a valid executing import attempt associated with the correct active source, unit capability, operation and worker ownership. Identity/version repositories distinguish duplicate content from incompatible collisions, preserving existing records. Repositories are caller-transaction-controlled; they do not independently commit partial batches.

## 8. Ingestion, transaction integrity and recovery

### Work registration and lifecycle

```text
Frontend POST refresh request
    -> FastAPI and Pydantic validation
    -> transactional registration service
    -> deterministic planning + enqueue (operation and units atomic)
    -> PostgreSQL durable queue
    -> local economic worker discovers eligible operation
    -> claim operation lease and start eligible unit/attempt
    -> HTTP fetch outside financial write transaction
    -> validate/normalize batch
    -> fenced persistence + attempt outcome (one write transaction)
    -> settle operation or schedule retry
    -> API read-only progress snapshot
    -> React reloads after terminal status
```

Request bounds are timezone-aware and normalized to UTC; start is inclusive, end exclusive, start strictly earlier than end and maximum duration 366 days. Provider registry contains only configured adapter codes; the source must separately be registered and database-active. Initialization registers official definitions without automatically activating them. A request cannot enqueue work for inactive/unconfigured sources.

Planning uses the database-generated operation creation time as the cutoff. Calendar units may include future dates, while observation/news units are clipped to planning time and empty/future-only historical units are skipped. Default unit attempt budget: three. Provider/capability order is deterministic. No eligible work or no available provider results in an explicit error; an incomplete operation and its units are rolled back atomically.

A global active operation covers `pending`, `running` or `retry_wait`. Registering an identical active range reuses the original plan and operation ID; a different active range conflicts rather than scheduling competing work. Database uniqueness and transaction handling guard against concurrent requests, not just a UI button lock.

### State and outcomes

| Status | Meaning |
|---|---|
| pending | Registered, not yet executed |
| running | Valid worker ownership and eligible execution |
| retry_wait | Work remains; scheduled retry/recovery is pending |
| completed | All units completed when the operation settles |
| partial | Terminal units contain mixed results or partial coverage |
| failed | All units failed when the operation settles |

Attempts have running/completed/partial/failed states. A complete batch with no conflicts/rejections can complete even if everything is a duplicate. Partial coverage or conflict/rejection may produce partial outcomes when accepted records exist; no accepted records in an incomplete batch is a failed attempt. An operation terminates completed if all units completed, failed if all failed, otherwise partial.

For each finalized import outcome:

```text
received_count = inserted_count + duplicate_count + revision_count
                 + rejected_count + conflict_count

persisted_count = inserted_count + revision_count
```

Attempt counts classify candidates, not unique economic events or future historical coverage. Progress counts terminal units (completed + partial + failed). An operation can reach 100% finished with partial or failed coverage. The frontend must not equate progress percentage with success percentage.

### Ownership, heartbeat and recovery

- PostgreSQL database time is authoritative for lease checks, due retries and recovery.
- Claiming and starting work are transactional; row locks and eligibility rules coordinate competing processes.
- Worker has a unique identity, operation lease token and attempt execution token. Stale tokens, expired lease or mismatched unit/attempt cannot finalize records.
- Default standalone worker poll interval: two seconds. Default lease: 120 seconds. Heartbeat renewal protects valid execution during retrieval; finalization rechecks ownership.
- Financial writes, classified counts and attempt finalization commit together. If an enclosing transaction fails, a later session must not see partially published records/outcomes.
- Expired active ownership is recovered and released; the abandoned running attempt is failed with `worker_lease_expired`. If budget remains, a retry is scheduled (default recovery delay 30 seconds); otherwise the affected unit becomes failed.
- A worker lost lease cannot continue to publish stale data. An unexpected failure or abandoned work must not be represented as a successful import.
- A stopped worker does not process pending jobs. Do not mark an operation failed solely because a browser disconnected or a worker process was deliberately stopped before work began.

### Failure classification

| Failure | Action |
|---|---|
| Temporary connection, timeout or unavailable provider without required provider-wide cooldown | Retry within budget; scheduled delays 30 and 120 seconds (attempts 1 and 2) |
| 401/403 access denial | Suspend provider pending explicit review; do not automatically retry around restrictions |
| 429 rate limit or provider-wide cooldown | Suspend provider pending explicit review; preserve safe cooldown information |
| Invalid content or unsupported request | Fail explicitly |
| Contract/identity conflict | Fail or classify record conflict/rejection according to persistence boundary; do not overwrite |
| Unknown internal exception | No automatic generic retry |
| Database/ownership failure | Propagate/rollback; use recovery and ownership rules rather than classify as normal provider failure |

Suspension is an operational safety mechanism, not a request to bypass provider restrictions. Source reactivation requires explicit review and a configured adapter.

## 9. Main module responsibilities

Paths below are relative to `backend/app/` unless otherwise specified. These are representative Layer/Module boundaries, not a full file inventory.

| Path | Responsibility |
|---|---|
| `economic_context/contracts.py` | Typed events, observations, timestamps, provenance and news |
| `economic_context/event_identity.py` | Shared stable US monthly/FOMC event keys |
| `economic_context/ports.py`, `provider_contracts.py`, `provider_registry.py` | Provider interface, batches, capabilities and configured adapter resolution |
| `economic_context/http_transport.py`, `provider_factory.py` | Bounded shared HTTP transport and configured provider construction |
| `economic_context/bls_*.py` | BLS calendar, release archive/parser, observations, RSS and unified provider |
| `economic_context/federal_reserve_*.py` | FOMC calendar, statement parsing, observations, RSS and unified provider |
| `economic_context/rss_news.py`, `failure_policy.py`, `exceptions.py` | Official news parsing, failure classification and domain errors |
| `models/economic_context.py`, `models/economic_refresh.py` | ORM persistence models and DB constraints |
| `repositories/economic_source_repository.py`, `economic_event_repository.py` | Source and stable event identity management |
| `repositories/economic_event_version_repository.py`, `economic_observation_repository.py`, `economic_news_repository.py` | Idempotent versioned evidence writes |
| `repositories/economic_persistence_utils.py` | Numeric/provenance validation, canonical content hashes, import/source checks |
| `repositories/economic_refresh_operation_repository.py`, `economic_refresh_unit_repository.py`, `economic_refresh_lifecycle_repository.py` | Queue claim, lease ownership, attempt/outcome accounting, settling and recovery |
| `services/economic_source_initialization_service.py`, `economic_refresh_planning_service.py` | Register sources, explicit activation and deterministic refresh planning |
| `services/economic_batch_normalization_service.py`, `economic_batch_persistence_service.py`, `economic_import_persistence_service.py` | Validate and persist a provider batch in ownership-fenced transaction |
| `services/economic_import_failure_service.py`, `economic_ingestion_execution_service.py`, `economic_lease_heartbeat.py`, `economic_ingestion_worker.py` | Failure actions, worker execution, heartbeat and recovery |
| `repositories/economic_context_query_repository.py`, `services/economic_context_query_service.py` | Consistent economic query snapshots, latest versions and version history |
| `services/economic_refresh_registration_service.py`, `economic_refresh_progress_service.py` | Atomic registration and sanitized public progress |
| `schemas/economic_context_query.py`, `schemas/economic_refresh.py` | Validated public API contracts |
| `api/economic_context_routes.py`, `main.py` | Synchronous HTTP routing, dependency integration, error mapping and router registration |

The core architecture remains a modular monolith. Existing market-data/technical-analysis APIs and established research-job repositories are not replaced. Economic refresh operations are not the same queue as research jobs or historical refreshes.

## 10. Economic Context API

Base URL: `/api/v1/economic-context`. Swagger is available at http://127.0.0.1:8000/docs.

| Method | Path | Public contract / use |
|---|---|---|
| GET | `/sources` | EconomicSourcesResponse; provider configuration, registration, availability, capability retrieval history |
| GET | `/events` | EconomicEventsQuery / EconomicEventsResponse; date, provider, event type, status, pagination |
| GET | `/events/{event_id}` | EconomicProviderQuery / EconomicEventDetailResponse; stable identity, latest provider versions and grouped observations |
| GET | `/events/{event_id}/versions` | EconomicEventVersionsQuery / EconomicEventVersionsResponse; paginated historical versions |
| GET | `/observations/{observation_id}/versions` | EconomicPaginationQuery / EconomicObservationVersionsResponse; numerical revision history |
| GET | `/news` | EconomicNewsQuery / EconomicNewsResponse; date/provider/category filters |
| POST | `/refresh-operations` | EconomicRefreshRequest / EconomicRefreshRegisteredResponse; atomic durable enqueue, no external fetch |
| GET | `/refresh-operations/active` | EconomicRefreshStatusResponse or null |
| GET | `/refresh-operations/latest` | EconomicRefreshStatusResponse or null |
| GET | `/refresh-operations/{operation_id}` | EconomicRefreshStatusResponse; units, attempts, progress and cumulative counts |

### Query rules

- Calendar/news dates are US Eastern calendar dates, start inclusive and end exclusive, with a maximum 366-day range. A date label is not a UTC instant; DST-aware conversions are handled by the backend rather than a fixed offset.
- Page default 50, maximum 100, maximum offset 10,000. Each page includes `snapshot_at`, pagination limit/offset/has_more and items.
- Latest event versions are ranked by `retrieved_at DESC, id DESC` per event/source before date/status filtering. Latest observation version is chosen per stable observation identity; revision history sorts latest retrieved first.
- Prefer schedule, then release evidence. For a released event whose schedule and release are both unknown, publication evidence may supply a calendar filter/display fallback. Unknown evidence remains unknown; if no valid date is available, a date-based listing cannot include it.
- Group observations by provider, indicator, unit and reference period. The actual, forecast and previous entries are independently nullable full evidence objects. Do not invent an actual/forecast/previous value, aggregate different providers, or imply two reference periods are directly comparable without explanation.
- Source availability is true only if configured, database-registered and active. Existing stored records can still be retrieved when the source becomes inactive. Freshness exposes last attempt and last completed/partial result per capability, not a provider freshness SLA or coverage guarantee.
- Database BIGINT IDs must be positive and bounded. The JavaScript client additionally rejects unsafe integer IDs instead of rounding them.

Every query/progress request opens its own read-only repeatable-read snapshot using the established PostgreSQL snapshot infrastructure. ORM mappings and validation occur in that consistent context. Different requests/pages can observe newer data; there is no server-issued durable pagination snapshot token.

### HTTP policy

| Response | Meaning |
|---|---|
| 200 | Successful read, or existing active refresh reused; null is normal for missing active/latest operation |
| 201 | New refresh operation registered |
| 404 | Missing event, observation or requested operation ID |
| 409 | Conflicting active refresh range |
| 422 | Invalid input or invalid refresh request |
| 500 | Inconsistent stored data/internal economic contract failure |
| 503 | Database or provider configuration unavailable |

The static `active` and `latest` routes precede the dynamic operation ID route. Public error responses and attempt summaries must use safe bounded information; SQL details, credentials, raw provider diagnostics, execution tokens, lease tokens and worker identifiers are excluded. The API request handler does not directly call an external provider. Dependency construction creates the configured registry, and the separate worker owns retrieval.

## 11. Research Center frontend

The existing React/Vite terminal now exposes a functional **Research** workspace integrated with navigation from the **Markets** workspace. Markets retains its chart, historical refresh, indicator overlays/panes, market structure and verified analysis behavior.

| Frontend path relative to `frontend/src/` | Responsibility |
|---|---|
| `types/economicContext.ts` | TypeScript API contracts |
| `services/economicContextApi.ts` | Native Fetch and runtime HTTP response validation |
| `hooks/useEconomicContext.ts` | Source/event/news requests, filters and pagination lifecycle |
| `hooks/useEconomicEventDetail.ts` | Event/detail and revision requests |
| `hooks/useEconomicRefresh.ts` | Refresh registration, discovery, polling, restoration, retry and stale-response protection |
| `utils/economicContextFormatting.ts` | Timestamp/value/status formatting without fabricating precision |
| `components/research/ResearchCenter.tsx` | Research workspace coordination and reload signal |
| `components/research/EconomicCalendar.tsx` | Calendar filters, pagination, selected event and publication fallback label |
| `components/research/EconomicEventDetail.tsx`, `EconomicRevisionHistory.tsx` | Source-specific observations and revision history |
| `components/research/EconomicNews.tsx`, `EconomicSourceStatus.tsx` | News, safe source links, provider status and retrieval history |
| `components/research/EconomicRefreshPanel.tsx` | Refresh form, operation progress, units/attempts and import counts |
| `components/research/ResearchFields.tsx`, `ResearchCenter.css` | Shared presentation, responsive styling |
| `App.tsx`, `App.css` | Navigation and existing dashboard integration |

Implementation follows the existing React state and Fetch patterns. Query parameters are validated, API payloads are checked rather than blindly type-cast, and financial Decimal strings are retained. AbortController cancels obsolete requests; stale-completion protection prevents older responses from replacing the current data. Pagination is server-side. Provider content is rendered as text with validated web links, not embedded untrusted HTML.

The refresh form uses explicit UTC date boundaries separate from Eastern calendar filtering. It prevents duplicate submission, distinguishes HTTP 201 creation from HTTP 200 reuse, restores a persisted active operation through discovery, and polls active operations approximately every three seconds without overlapping requests. A connection-lost registration has ambiguous outcome; the client must reconcile operation status before resubmission rather than automatically retry POST. Terminal results stop polling and trigger a reload of stored economic data, including partial outcomes.

The UI deliberately distinguishes an empty calendar, missing observation, disabled provider, failed query and partial refresh. Imported records remain accessible after source deactivation. Publication fallback is labeled clearly. No LLM research, trading recommendation or trading order is generated by this workspace.

## 12. Local operation and configuration

The repository remains a localhost-only application. The verified local addresses:

| Component | Address/command |
|---|---|
| PostgreSQL 16 | 127.0.0.1:5435 |
| FastAPI | http://127.0.0.1:8000 |
| API docs | http://127.0.0.1:8000/docs |
| React/Vite | http://127.0.0.1:5173 (localhost equivalent) |
| Normal database | `marketlens` |
| Integration test database | `marketlens_test` |

From project root, the existing Windows launcher starts PostgreSQL, FastAPI, historical worker and Vite:

```powershell
.\scripts\start-marketlens.ps1
```

The launcher does not start the economic worker. From `backend/`, with its virtual environment activated:

```powershell
python -m app.services.economic_ingestion_worker
```

Keep this a separate terminal process. It processes persisted eligible operations while running and handles expired ownership recovery. The standalone worker refuses to run when the normal settings target `marketlens_test`.

Private project-root `.env` settings for the verified configuration:

```dotenv
ECONOMIC_BLS_ENABLED=false
ECONOMIC_FEDERAL_RESERVE_ENABLED=true
```

Both provider flags default false in source. Enabling a configuration flag alone is not database activation; source registration and explicit activation are distinct. Review source status before any real refresh. BLS remains disabled until access, authorization, coverage and release correctness are separately verified. Optional `ECONOMIC_BLS_API_KEY` is a secret setting, not proof that a BLS time-series adapter is implemented. Never put database credentials or provider/model keys in frontend VITE variables, source control, test output or logs.

Use `python -m alembic upgrade head` from backend after reviewing migrations and backing up existing data as appropriate. No new service, cache, reverse proxy, cloud database or paid data feed was introduced. Existing Docker volumes and backup procedures remain relevant.

## 13. Verification evidence and results

### 13.1 Persistence and provider milestone evidence

- Alembic autogeneration and upgrade from `9c707c3a66dc` to `4c44f9b46ce8` reported successful in the dedicated test database.
- Developer schema inspection reported 19 application tables, including all nine economic tables.
- Phase 7.4 provider record: **2,764 passed, 0 failed, 2 skipped, 6 warnings in 90.34 seconds**; Ruff lint/format passed.
- Phase 7.5 live ingestion record: operation #1 documented with partial provider coverage; developer confirmed regression success, but exact final counts were not supplied at that checkpoint.
- Phase 7.6 route/integration verification reported complete. Exact Phase 7.6 final transcript/counts not recorded here.
- Phase 7.7 reported lint/test/build success with 32 frontend tests passed across four test files, 0 failed and 7.92 s Vitest duration; synthetic browser data used for that milestone. This is an earlier checkpoint count, not the final Phase 7.8 result.

### 13.2 Final Phase 7.8 automated verification

Reported by Codex and reviewed by the developer after the calendar-filter defect was corrected. Treat this as supplied verification evidence, not a test run executed by the author of this document.

| Backend command | Reported result |
|---|---|
| `python -m ruff check .` | PASS |
| `python -m ruff format --check .` | PASS — 234 files |
| `python -m pytest -q -rs` | 2,965 passed; 0 failed; 2 skipped; 7 warnings; 87.88 s |

Two skipped tests were opt-in historical workload tests. Seven warnings were reported: six dependency deprecations and one inaccessible pytest cache warning. Optional workload performance is not verified by the final regression run.

| Frontend command | Reported result |
|---|---|
| `npm run lint` | PASS |
| `npm run test` | 33 passed, 0 failed; four test files; 11.61 s |
| `npm run build` | PASS; 55 modules transformed |

Combined successful test executions: **2,998** (2,965 backend + 33 frontend). The counts are not a single runner's count and do not establish exhaustive test coverage.

The regression suite includes typed contract validation, identity/version persistence, Postgres schema/transaction/concurrency checks, provider parsing and normalization, retry/ownership and worker recovery, query snapshots, public error mapping, registration reuse/conflict, API/worker/persistence integration using a synthetic provider, and frontend response/render/request lifecycle tests. Full-system verification additionally exercised actual backend data and the authorized live refresh. Tests use isolated synthetic data, not fabricated records in the normal application database.

### 13.3 Actual local environment and API/browser verification

| Area | Reported verification |
|---|---|
| PostgreSQL 16.15 | Healthy; application and test databases separate |
| Alembic | `4c44f9b46ce8` verified in both databases |
| FastAPI and React/Vite | HTTP 200 on verified localhost addresses |
| Provider configuration | Federal Reserve configured, registered, active; BLS registered, disabled, inactive |
| Live Economic Context read API | 27 successful HTTP 200 requests across all nine GET route types |
| Returned evidence | Four events/details, eight event versions, four observation histories, eight news articles; actual numerical values, provenance, publication timestamps, missing forecasts and pagination verified |
| Markets workspace | 200 stored XAU/USD candles, SMA/EMA/RSI/MACD/ATR, market structure, matching analysis dataset fingerprints, timeframe and indicator reset |
| Research workspace | Calendar, observations, revisions, news, workspace switching, refresh registration and monitoring |
| Mobile verification | 390 px viewport; no page-level horizontal overflow reported |
| Browser runtime | No runtime exceptions reported during verified research workflow |

Screenshots and full local transcripts were not added to this repository by this record. No machine-specific temporary screenshot links or private database credentials are included.

### 13.4 Controlled live ingestion evidence

| Metric | Operation #1 (Phase 7.5) | Operation #2 (Phase 7.8) |
|---|---:|---:|
| Verification date | 2026-12-30 | 2026-12-30 |
| Provider | Federal Reserve | Federal Reserve |
| Requested interval | Approx. 90 days | 2026-12-08 00:00 UTC → 2026-12-11 00:00 UTC, exclusive |
| Terminal status | partial | partial |
| Execution duration | Approx. 4.28 s | 3.21 s |
| Received | 20 | 8 |
| Inserted | 16 | 0 |
| Duplicate | 0 | 8 |
| Revision | 4 | 0 |
| Rejected | 0 | 0 |
| Conflict | 0 | 0 |
| Persisted count (inserted + revision) | 20 | 0 |

Operation #1 committed eight event versions, four observation versions and eight economic news articles. The operation demonstrated initial persistence, import accounting and ownership release; its partial status reflects incomplete RSS coverage. See [Phase 7.5 ingestion verification](phase7-ingestion-verification.md).

Operation #2 was explicitly authorized as one bounded live Federal Reserve refresh. The frontend registered the operation via HTTP 201. Unit-level outcomes:

| Capability | Status | Received | Duplicates |
|---|---|---:|---:|
| Calendar | completed | 2 | 2 |
| Observations | completed | 4 | 4 |
| News | partial | 2 | 2 |
| Total | partial | 8 | 8 |

The report confirms one frontend registration request, pending operation restoration after browser reload, duplicate submission protection, polling and worker execution, stored-data reload, import accounting, ownership release and no remaining active operation. The temporary economic worker was stopped after verification. All eight received candidates were duplicates, with no new inserts or revisions. This is positive evidence of repeat-ingestion idempotency, not a failure to load data.

The two durations are observed controlled executions, not benchmarks, guarantees, or evidence of unrestricted historical retrieval.

## 14. Discovered defect and correction

### Calendar filtering omission (Phase 7.8)

**Symptom:** The Research Center returned zero calendar events for a period containing four already stored Federal Reserve events.

**Root cause:** The latest released event versions had unknown schedule and release timestamps. The original date filter considered only schedule/release evidence, so latest records with neither valid timestamp could not match the date window.

**Correction:** For released events only, when both schedule and release timestamps are unavailable, use publication evidence for date filtering/display. Preserve known schedule/release precedence, stored original timestamps and native time precision. The frontend labels the fallback explicitly as publication, never as actual release time.

**Verification:** All four events became accessible. Three backend regression tests and one frontend regression test were added. Final backend and frontend regression results above were reported after this correction.

Files in the observed fix commit:

- `backend/app/repositories/economic_context_query_repository.py`
- `backend/tests/integration/test_economic_context_query_repository.py`
- `frontend/src/components/research/EconomicCalendar.tsx`
- `frontend/src/App.test.tsx`

Commit: `e5d2596fd5b35b9c6900dc51aeac47f52375ba9d`.

This correction is not a historical release reconstruction. Publication and release can differ. Consumers must not infer a missing actual release instant using the fallback or apply calendar date membership as a point-in-time availability guarantee.

### Provider restriction (not an application defect)

BLS website adapters returned HTTP 403 and remain disabled. The direct index series API probe succeeded, but is not a replacement for exact original release values and vintages. Do not bypass access restrictions, enable a blocked provider simply to make a test pass, or invent missing economic data.

## 15. Risks, operational limitations and deferred work

| Limitation / risk | Required treatment |
|---|---|
| Federal Reserve RSS coverage partial | Retain partial status; do not claim complete history |
| BLS live calendar/release/news access blocked | Keep disabled/inactive; evaluate authorized alternatives and verify separately |
| Missing consensus forecasts or previous-period observations | Preserve null and reference-period identity; no invented values or default zero |
| Unverified broad historical economic coverage | Explicitly qualify analysis and avoid extrapolating coverage from successful bounded requests |
| Current latest-version queries not point-in-time replay | Future backtest must handle release, publication, retrieval, revision availability and cutoff explicitly |
| Date-only or unknown release timestamps | Preserve precision; do not invent minute/second times; publication fallback remains distinct |
| Provider parser drift and authorization changes | Maintain deterministic fixtures and review live provider behavior before changes or activation |
| FOMC key based on meeting date | Do not silently reconcile changed meeting identities or merge records without evidence |
| Source retrieval history not freshness SLA | Expose last attempt and last completed/partial result separately from data validity/coverage |
| Per-host pacing scoped to transport instance | Avoid concurrent unapproved provider load; do not claim a global quota or hard total request deadline |
| Synchronous HTTP cannot be forcibly cancelled by heartbeat | Keep bounded transport and ownership checks; prevent stale persistence after a lease is lost |
| Separate economic worker startup | Operator must supervise worker; queued requests wait when stopped |
| Test skips and deprecations/cache warning | Historical workloads remain not verified; track dependency/cache warnings and review later |
| Local single-user operation | Preserve backups, environment isolation, local-only exposure and no automatic order execution |

No trading-performance benchmark, verified profitability, complete economic coverage, real-time broker data, AI evaluation result, autonomous research agent or live order functionality is claimed. Phase 7 closes with these limitations explicitly documented.

## 16. Git checkpoints and evidence status

The following commits were directly observed in the repository's main history on 2026-12-30. Commit links refer to source/changes, not independent execution of the local tests.

| Checkpoint | Commit |
|---|---|
| Economic persistence and refresh lifecycle | [26b8b018](https://github.com/Loyd22/marketlens-ai/commit/26b8b018cfac179c668e69b09a5e0d18f709568c) |
| Official economic providers | [7dd2a9b7](https://github.com/Loyd22/marketlens-ai/commit/7dd2a9b7eceb4af2137bf0aa41bcd0ea4a961d7f) |
| Economic ingestion engine and worker | [947e3c28](https://github.com/Loyd22/marketlens-ai/commit/947e3c28f1da76e6173eee7870853eac0735f949) |
| Economic Context query and refresh API | [5f67617c](https://github.com/Loyd22/marketlens-ai/commit/5f67617c7270c034eaee235ea7c8004afaeefe8c) |
| Research Center frontend | [76b7d9ab](https://github.com/Loyd22/marketlens-ai/commit/76b7d9abcf16a3508731a0fc4695f455ac4daaa8) |
| Full-system verification and calendar correction | [e5d2596f](https://github.com/Loyd22/marketlens-ai/commit/e5d2596fd5b35b9c6900dc51aeac47f52375ba9d) |
| Phase 7 README update | [78bb6807](https://github.com/Loyd22/marketlens-ai/commit/78bb6807f37556c2b7bc6b70fe9406e7e234cdb3) |

The final PDR commit SHA cannot be known before this file is committed. Link this record from README and update closure status in the documentation checkpoint; avoid including unrelated pre-existing `.env.example` changes.

## 17. Definition of Done and closure assessment

| Acceptance criterion | Status / evidence |
|---|---|
| Approved architecture and scoped economic requirements | PASS — implementation and mentor/developer decisions |
| Nine new tables and migration applied | PASS — reported schema/migration verification |
| Authorized provider architecture and limits | PASS — provider contracts and bounded transport |
| Full live BLS release coverage | NOT VERIFIED — disabled due to restrictions; outside accepted usable-provider baseline |
| Federal Reserve live integration | PASS for controlled retrieval workflow; PARTIAL provider coverage |
| Economic identity, provenance, exact values and revision persistence | PASS — code inspection and reported tests/live reads |
| Atomic registration, duplicate handling, worker execution and recovery | PASS — reported automated integration and controlled live lifecycle; concurrency/recovery tests |
| Ten Economic Context endpoints | PASS — implemented, tested, nine GET types plus authorized live POST |
| Research Center and existing dashboard | PASS — reported actual local browser verification |
| Complete final automated regression | PASS — 2,998 passed, zero failures; two skipped workloads and seven backend warnings documented |
| Optional historical performance workloads | NOT VERIFIED — opt-in tests skipped |
| Documentation and decisions | README checkpoint observed; this record and handoff are final closure actions |

**Engineering assessment:** Phase 7 implementation is accepted with explicitly documented provider coverage limits. The application's economic research workflow is operational in the verified local environment. The implementation is not evidence of complete historical economic data or trading readiness. Documentation closure and the Phase 8 handoff precede implementation of the next major phase.

## 18. Phase 8 — AI Research Foundation handoff

The approved README roadmap identifies Phase 8 as AI Research Foundation. Phase 9 is LangGraph Research Workflow; Phase 10 is MCP Tool Integration; backtesting and ML forecasting remain later phases. Do not prematurely implement those features in Phase 8.

### Existing foundations to inspect and reuse

- Phase 3 research-job/report models and repositories: durable requests, atomic claiming, lease ownership, recovery and report publication. These persistence foundations exist; the AI research execution workflow is not yet implemented.
- Phase 4/5 market-data query services, canonical series/timeframe identity, historical revisions and data-quality/freshness behavior.
- Phase 6 deterministic technical-analysis domain, bounded consistent candle snapshots, explicit availability, confirmed market structure and versioned input/output dataset SHA-256 fingerprints. The frontend verifies the output dataset against the loaded chart dataset.
- Phase 7 economic domain, query services, provenance, revision history, typed timestamps, provider status, configured source registry, durable economic ingestion and Research Center.

### Proposed Phase 8 scope for evaluation (not yet approved implementation decisions)

1. Define the business use case and evidence-backed research report contract, including intended inputs, user question, analysis cutoff, accessible evidence, limitations and explicit non-goals.
2. Inspect the existing research-job/report schema, repositories and service boundaries before proposing changes.
3. Evaluate the official OpenAI API and SDK, model selection, structured output capabilities, cost/token bounds, timeouts, retries and secrets management using current official documentation. Do not assume a model or framework before validation.
4. Establish a bounded model integration abstraction and Pydantic-validated output schema. Treat the model as a consumer/interpreter of evidence, not the authoritative calculator for prices, indicators, reported economic values or backtest statistics.
5. Define deterministic evidence collection and provenance references to market/technical/economic data, with explicit handling of stale data, partial provider coverage, missing forecasts, unavailable timestamps and revision visibility. Distinguish source publication, release, retrieval and snapshot times.
6. Require structured outputs, grounded evidence references, output validation, safe failure states and explicit uncertainty. Provider/news text is untrusted data: protect the prompt and application from prompt injection; never grant arbitrary network, SQL or execution access.
7. Define verification and evaluation: test deterministic code, schema validation, model error handling and representative grounded research outputs separately from probabilistic model quality. Measure correctness, grounding, unsupported claims, schema accuracy, latency and cost using appropriate fixtures and controlled live checks.
8. Keep user-approved, bounded AI calls; never expose API keys, provider credentials or private data to unauthorized systems. Preserve localhost-only operation and no automated trade execution.

Requirements, provider/model decisions and actual file changes must be approved during the next conversation. Phase 8 should establish the AI research foundation; a fully orchestrated agent workflow, MCP tools and integrated AI report dashboard belong to subsequent roadmap phases unless the developer explicitly revises the roadmap.

### Handoff checklist

- Supply this PDR-007 and the current README.md to the next development chat.
- Reference the repository and latest committed source; inspect actual files before making implementation-dependent changes.
- Preserve the earlier decision records when needed, particularly PDR-006 for technical availability and timestamp policy and Phase 3 for research persistence.
- Retain the prior verification record's exact counts and distinguish them from future runs.
- Begin by introducing Phase 8 in simple language, explain business value and system connection, and propose a roadmap. Wait for developer approval before implementation.
- Continue step-by-step senior engineering mentorship: business requirements, architecture, complete implementation code with Tagalog class/function/method comments, targeted tests and risk-based verification. No automatic live trade execution.

---

**End of PDR-007.** Phase 7 economic context is implemented and reported verified for the local research workflow, with partial Federal Reserve coverage, BLS unavailable, and no claimed point-in-time historical replay. Next: Phase 8 — AI Research Foundation.
