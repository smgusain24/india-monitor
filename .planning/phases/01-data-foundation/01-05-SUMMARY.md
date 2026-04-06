---
phase: 01-data-foundation
plan: 05
subsystem: database
tags: [celery, redis, agmarknet, data-gov-in, agri-prices, crop-production, lgd, tenacity, tqdm]

# Dependency graph
requires:
  - phase: 01-01b
    provides: lgd_resolver.py (batch_resolve, load_alias_lookup, load_lgd_lookup, resolve_lgd_code)
  - phase: 01-01a
    provides: agri_prices and crop_production PostgreSQL table schemas

provides:
  - Agmarknet 2-3 year historical backfill script via data.gov.in API (26 staple commodities)
  - Celery Beat daily cron firing at 06:00 IST (00:30 UTC) for Agmarknet price fetch
  - Daily fetch Celery task with 3-retry tenacity exponential backoff and per-mandi staleness tracking
  - State-level annual crop production ingestion with ON CONFLICT upsert

affects:
  - phase 3 (backend API) — agri_prices queryable by lgd_code; crop_production queryable at state level by crop+year
  - phase 6 (infrastructure) — Celery workers + Redis broker need deployment; raw storage migration to S3/R2

# Tech tracking
tech-stack:
  added:
    - celery>=5.3 (Celery Beat periodic task scheduler)
    - tenacity>=8.2 (retry with exponential backoff)
    - tqdm>=4.66 (progress bars during backfill)
    - redis-py>=5.0 (Celery broker/backend — via REDIS_URL)
    - requests>=2.31 (data.gov.in HTTP API calls)
  patterns:
    - Celery task named with full dotted path for Beat discovery without eager import
    - ON CONFLICT DO UPDATE upsert with fetched_at always updated for staleness detection
    - tenacity @retry wrapping HTTP calls; Celery bind retry wrapping task-level failures
    - Raw API JSON persisted to ingestion/data/raw/agmarknet/{YYYY-MM-DD}/ before parsing
    - State name resolution via lgd_districts table (no fuzzy matching — state names are stable)

key-files:
  created:
    - ingestion/scripts/ingest_agri_backfill.py
    - ingestion/tasks/__init__.py
    - ingestion/tasks/celery_app.py
    - ingestion/tasks/agri_prices.py
    - ingestion/scripts/ingest_crop_production.py
  modified: []

key-decisions:
  - "01-05: COMMODITIES list has 26 items — all major grain/pulse/vegetable/fruit/oil staples; names match data.gov.in API field values"
  - "01-05: Beat schedule at crontab(hour=0, minute=30) UTC = 06:00 IST (IST=UTC+5:30 per RESEARCH.md Pitfall 6)"
  - "01-05: Mandi-to-district resolution: try district field first (threshold=85), fall back to mandi_name field (threshold=80)"
  - "01-05: Raw API responses saved to local filesystem during Phase 1; S3 migration commented in code for Phase 6"
  - "01-05: State name mapping uses simple in-memory dict from lgd_districts table (SELECT DISTINCT state_lgd_code, state_name)"

patterns-established:
  - "Pattern: Celery task full dotted name — use name= in @app.task decorator so Beat can reference without eager import"
  - "Pattern: Double retry layer — tenacity wraps HTTP calls (network errors), Celery bind retry wraps task-level failures"
  - "Pattern: Raw-before-parse — persist raw API JSON to disk before any parsing; parse errors don't lose data"

requirements-completed:
  - AGRI-01
  - AGRI-02
  - AGRI-03

# Metrics
duration: 6min
completed: 2026-04-06
---

# Phase 1 Plan 05: Agmarknet Ingestion and Crop Production Summary

**Celery Beat daily cron at 06:00 IST with 3x tenacity retry for Agmarknet mandi prices (26 commodities), plus 2-3 year backfill script and state-level crop production ingestion.**

## Performance

- **Duration:** 6 min
- **Started:** 2026-04-06T12:20:50Z
- **Completed:** 2026-04-06T12:26:22Z
- **Tasks:** 2
- **Files modified:** 5 created

## Accomplishments

- Agmarknet backfill script fetches historical prices for 26 staple commodities via data.gov.in API with rate-limited batching (groups of 10, 1s sleep), lgd_resolver for mandi-to-district resolution, and ON CONFLICT upsert tracking both reported_date and fetched_at per mandi
- Celery app configured with Beat schedule `crontab(hour=0, minute=30)` (06:00 IST) for daily price fetch; daily task uses tenacity 3x exponential backoff and persists raw JSON before parsing
- Crop production script ingests state-level annual data, maps state names to state_lgd_codes from lgd_districts, computes yield_per_hectare, handles multiple column naming conventions across data.gov.in dataset versions

## Task Commits

Each task was committed atomically:

1. **Task 1: Agmarknet backfill script and Celery daily cron task** - `740f3ce` (feat)
2. **Task 2: Crop production ingestion script** - `8626e6c` (feat)

**Plan metadata:** (docs commit — see below)

## Files Created/Modified

- `ingestion/scripts/ingest_agri_backfill.py` — 2-3 year historical Agmarknet backfill via data.gov.in API; 26 commodities; batch rate limiting; lgd_resolver integration; ON CONFLICT upsert
- `ingestion/tasks/__init__.py` — empty package init for Celery task discovery
- `ingestion/tasks/celery_app.py` — Celery app 'india_pulse' with Redis broker/backend; Beat schedule at 00:30 UTC = 06:00 IST
- `ingestion/tasks/agri_prices.py` — daily fetch task; max_retries=3; tenacity stop_after_attempt(3) wait_exponential; lgd_resolver; ON CONFLICT upsert
- `ingestion/scripts/ingest_crop_production.py` — state-level annual crop production; state name alias table; yield_per_hectare computed at ingest; ON CONFLICT upsert

## Decisions Made

- COMMODITIES list has 26 items — all names match data.gov.in API commodity field values where possible; some require adjustment based on actual API response (noted in script comment)
- Mandi resolution strategy: try district field first (threshold=85), fall back to mandi_name at lower threshold (80) — mandis are often named for their town, not administrative district
- Raw API responses saved to local filesystem (`ingestion/data/raw/agmarknet/{YYYY-MM-DD}/`) during Phase 1 per RESEARCH.md Open Question 5; S3 migration path commented in code
- State name mapping uses simple dict lookup from `SELECT DISTINCT state_lgd_code, state_name FROM lgd_districts` — no fuzzy matching needed for stable state-level names; handles historical aliases (Orissa→Odisha, etc.) inline

## Deviations from Plan

None — plan executed exactly as written.

## Issues Encountered

None.

## User Setup Required

**DATA_GOV_API_KEY** — Required for Agmarknet backfill and daily fetch task.
- Register at: https://data.gov.in/user/register
- Add to `.env`: `DATA_GOV_API_KEY=your_key_here`
- Public keys limited to 10 commodities/request; registered keys have higher throughput

**REDIS_URL** — Required for Celery broker/backend.
- Default: `redis://localhost:6379/0`
- Set in `.env` if Redis is not on localhost

Start workers once keys are configured:
```bash
celery -A ingestion.tasks.celery_app worker --loglevel=info
celery -A ingestion.tasks.celery_app beat   --loglevel=info
```

## Next Phase Readiness

- agri_prices table ready for daily price data once Celery workers are running and DATA_GOV_API_KEY is set
- crop_production table ready for ingestion once CSV files are downloaded from data.gov.in
- lgd_resolver integration complete across all agri ingestion paths — district matching consistent with other datasets
- Phase 3 (backend API) can query agri_prices by lgd_code and reported_date range, and crop_production by state_lgd_code, crop, year

---
*Phase: 01-data-foundation*
*Completed: 2026-04-06*
