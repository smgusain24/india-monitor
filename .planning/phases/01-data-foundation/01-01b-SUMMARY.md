---
phase: 01-data-foundation
plan: 01b
subsystem: database
tags: [psycopg3, rapidfuzz, python-dotenv, postgresql, lgd, district-resolution, seed-data]

# Dependency graph
requires:
  - phase: 01-data-foundation/01-01a
    provides: PostgreSQL schema migrations for lgd_districts and district_aliases tables
provides:
  - ingestion/lib/db.py — psycopg3 connection and pool helpers
  - ingestion/lib/lgd_resolver.py — two-stage LGD district name resolver (exact alias + rapidfuzz)
  - ingestion/lib/unmatched_log.py — append logger for unresolved district names
  - ingestion/scripts/seed_lgd.py — LGD master table seeder (downloads + upserts ~780 districts)
  - ingestion/scripts/seed_aliases.py — alias table seeder (188 manual variants + auto suffix/prefix + history events)
affects: [ingest_elections, ingest_crime, ingest_demographics, ingest_agri_backfill, tasks/agri_prices]

# Tech tracking
tech-stack:
  added: [rapidfuzz>=3.6, psycopg>=3.1, psycopg-pool>=3.3, python-dotenv>=1.0, pandas>=2.0, requests>=2.31]
  patterns:
    - Two-stage district resolver (exact alias lookup + rapidfuzz token_sort_ratio, threshold=85)
    - ON CONFLICT (lgd_code) DO UPDATE upsert pattern for idempotent seeding
    - Dotenv-loaded DATABASE_URL via get_connection() / get_pool() abstractions
    - Unmatched districts logged to unmatched_districts.log (append-only, tab-separated)

key-files:
  created:
    - ingestion/__init__.py
    - ingestion/lib/__init__.py
    - ingestion/lib/db.py
    - ingestion/lib/lgd_resolver.py
    - ingestion/lib/unmatched_log.py
    - ingestion/scripts/__init__.py
    - ingestion/scripts/seed_lgd.py
    - ingestion/scripts/seed_aliases.py
  modified: []

key-decisions:
  - "rapidfuzz token_sort_ratio with threshold=85 for district name fuzzy matching (tune to 75 for NCRB abbreviations)"
  - "seed_lgd.py uses three-tier data source: data.gov.in API → lgdirectory portal → local CSV fallback"
  - "district_aliases source column values: lgd (canonical names), manual (hardcoded variants), auto (suffix-stripped variants)"
  - "unmatched_districts.log is append-only flat file — no DB writes for unmatched rows, never blocks ingestion"

patterns-established:
  - "Pattern: All ingestion scripts import from ingestion.lib — never inline DB connections or district name comparisons"
  - "Pattern: resolve_lgd_code returns None on unmatched — callers skip/flag rows, never raise"
  - "Pattern: batch_resolve() loads lookups once then resolves entire name list — use for bulk dataset ingestion"

requirements-completed: [DATA-01, DATA-03]

# Metrics
duration: 4min
completed: 2026-04-06
---

# Phase 01 Plan 01b: Shared Library and LGD Seed Scripts Summary

**psycopg3 DB utilities, two-stage rapidfuzz district resolver, and seed scripts that ingest 780+ LGD districts with 188 manual alias variants and 48 boundary-change history events**

## Performance

- **Duration:** ~4 min
- **Started:** 2026-04-06T12:12:42Z
- **Completed:** 2026-04-06T12:16:52Z
- **Tasks:** 2
- **Files modified:** 8

## Accomplishments
- Created `ingestion/lib/` shared package: psycopg3 connection/pool helpers, two-stage LGD resolver, and unmatched-name logger — the universal normalisation gate for all downstream dataset ingestion
- `seed_lgd.py` downloads and upserts the LGD district master list using a three-tier fallback (data.gov.in API → lgdirectory portal → local CSV), with ON CONFLICT idempotency and per-state summary output
- `seed_aliases.py` seeds 188 hardcoded manual aliases (colonial names, renames, abbreviations), auto-generates suffix-stripped variants, and inserts 48 district boundary-change history events

## Task Commits

Each task was committed atomically:

1. **Task 1: Create shared library modules** - `470aa65` (feat)
2. **Task 2: Seed LGD master table and initial district aliases** - `2b6fdb7` (feat)

**Plan metadata:** (docs commit follows)

## Files Created/Modified
- `ingestion/__init__.py` — package root marker
- `ingestion/lib/__init__.py` — lib sub-package marker
- `ingestion/lib/db.py` — `get_connection()` and `get_pool()` via psycopg3; loads `DATABASE_URL` from env/.env
- `ingestion/lib/lgd_resolver.py` — `resolve_lgd_code()`, `load_alias_lookup()`, `load_lgd_lookup()`, `batch_resolve()`; threshold=85
- `ingestion/lib/unmatched_log.py` — `log_unmatched(raw_name, source, context)` appends to `unmatched_districts.log`
- `ingestion/scripts/__init__.py` — scripts sub-package marker
- `ingestion/scripts/seed_lgd.py` — downloads LGD CSV (three-tier), upserts lgd_districts + district_aliases (source=lgd)
- `ingestion/scripts/seed_aliases.py` — 188 manual aliases, auto suffix variants, 48 district_history events

## Decisions Made
- `rapidfuzz.fuzz.token_sort_ratio` at threshold=85 as default — handles token reordering across Indian transliterations; tunable to 75 for NCRB abbreviations per RESEARCH.md guidance
- Three-tier data source priority in `seed_lgd.py`: data.gov.in API (official, JSON) → lgdirectory portal (CSV) → local fallback. No single point of failure.
- `district_aliases.source` values: `lgd` (canonical names auto-inserted), `manual` (hardcoded variants), `auto` (suffix-stripped). Enables audit of alias provenance.
- `unmatched_districts.log` as tab-separated append-only flat file — zero DB writes on miss, no blocking, easy `grep` review.
- `get_pool()` returns an unopened pool (`open=False`) — Celery workers control pool lifecycle; avoids premature connections in module imports.

## Deviations from Plan

None — plan executed exactly as written.

The one minor addition: created `ingestion/__init__.py` as well as `ingestion/lib/__init__.py` since Python package resolution required both. This was a necessary Rule 3 (blocking) inline fix during import verification.

## Issues Encountered
- Python 3.14 system Python (macOS default) was externally managed (PEP 668); installed `rapidfuzz`, `psycopg`, `psycopg-pool` via `pip3.11` into Python 3.11 user site-packages. No impact on project code — documented for local dev setup.

## User Setup Required
None — no external service configuration required. When running seed scripts against a live DB:
1. Set `DATABASE_URL` in `.env` or environment
2. Ensure migrations 001_lgd_districts.sql + 002_district_aliases.sql are applied
3. Run: `python -m ingestion.scripts.seed_lgd` then `python -m ingestion.scripts.seed_aliases`

## Next Phase Readiness
- All downstream ingestion scripts (elections, crime, demographics, agriculture) can now import from `ingestion.lib` for DB connections and district resolution
- `lgd_resolver.batch_resolve()` is the canonical entry point for bulk name normalisation
- `unmatched_districts.log` review workflow is ready — after each ingestion run, grep it to discover new aliases to add
- Seed scripts are runnable but require a live PostgreSQL instance — no blockers for Phase 1 continuation

---
*Phase: 01-data-foundation*
*Completed: 2026-04-06*
