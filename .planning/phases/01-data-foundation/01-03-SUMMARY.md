---
phase: 01-data-foundation
plan: 03
subsystem: ingestion
tags: [python, pandas, psycopg3, lgd, census-2011, nfhs-5, demographics, district-resolution]

# Dependency graph
requires:
  - phase: 01-data-foundation/01-01a
    provides: demographics table schema (006_demographics.sql)
  - phase: 01-data-foundation/01-01b
    provides: ingestion.lib.lgd_resolver (resolve_lgd_code, batch_resolve), ingestion.lib.db
provides:
  - ingestion/scripts/ingest_demographics.py — Census 2011 + NFHS-5 ingestion with LGD normalisation
affects: [district panel API queries, per-capita crime rate calculations, Phase 2 backend API]

# Tech tracking
tech-stack:
  added: []
  patterns:
    - Indicator-per-row insert pattern: (lgd_code, source, indicator_name, indicator_value, unit, year)
    - ON CONFLICT (lgd_code, source, indicator_name) DO UPDATE for idempotent upsert
    - Multi-candidate column resolution: _find_column() tries ordered candidate list then case-insensitive fallback
    - Local CSV fallback with documented download paths for both Census 2011 and NFHS-5
    - Derived column computation: urban_percentage/sc_percentage/st_percentage derived from raw counts when percentage columns absent

key-files:
  created:
    - ingestion/scripts/ingest_demographics.py
  modified: []

key-decisions:
  - "Census 2011 percentage columns derived from raw count columns when absent — handles both Kaggle mirror (counts) and data.gov.in (percentages) CSV variants"
  - "NFHS-5 year=2021 (fieldwork period 2019-21 averaged to 2021 per convention)"
  - "IMR and MMR included in NFHS-5 column map but marked as likely state-level only — silently skipped if absent in district CSV"
  - "Local directory fallback (ingestion/data/raw/census/, ingestion/data/raw/nfhs5/) with inline download instructions"

# Metrics
duration: 2min
completed: 2026-04-06
---

# Phase 01 Plan 03: Demographics Ingestion Summary

**Census 2011 + NFHS-5 district indicator ingestion using psycopg3 upserts and shared LGD name resolver with local CSV fallback and multi-variant column mapping**

## Performance

- **Duration:** ~2 min
- **Started:** 2026-04-06T12:20:50Z
- **Completed:** 2026-04-06T12:22:50Z
- **Tasks:** 2
- **Files modified:** 1

## Accomplishments

- Created `ingestion/scripts/ingest_demographics.py` with two main functions: `ingest_census_2011()` and `ingest_nfhs5()`, plus a CLI entrypoint accepting `--source {census,nfhs5,all}`
- Census 2011 ingestion extracts all six CONTEXT.md-specified indicators: population, literacy_rate, sex_ratio, sc_percentage, st_percentage, urban_percentage — with automatic derivation of percentage columns from raw counts when only absolute values are provided
- NFHS-5 ingestion covers stunting_under5, anaemia_women, anaemia_children, full_vaccination, imr, mmr — with graceful skip for indicators absent at district level
- Both functions use the shared `ingestion.lib.lgd_resolver` for two-stage district name resolution; unmatched districts are logged and skipped, never blocking ingestion
- Both functions support two data-load paths: local CSV from `ingestion/data/raw/{census,nfhs5}/` (checked first) or download fallback with documented URLs

## Task Commits

Each task was committed atomically:

1. **Task 1 + 2: Create Census 2011 and NFHS-5 ingestion** - `86849dd` (feat)

Both task functions were implemented in the same file in one pass, resulting in a single commit that covers both tasks. The plan specified the same file (`ingestion/scripts/ingest_demographics.py`) for both tasks.

## Files Created/Modified

- `ingestion/scripts/ingest_demographics.py` — full demographics ingestion script:
  - `_find_column()` — multi-candidate column resolver with case-insensitive fallback
  - `_download_csv()` — HTTP CSV download with error handling
  - `_load_census_df()` — local-first loader for Census 2011 CSV
  - `_load_nfhs5_df()` — local-first loader for NFHS-5 district factsheet CSV
  - `_compute_derived_census_columns()` — derives SC/ST/urban percentages from raw count columns
  - `ingest_census_2011(conn)` — full Census 2011 ingestion function
  - `ingest_nfhs5(conn)` — full NFHS-5 ingestion function
  - `main()` — CLI entrypoint with `--source {census,nfhs5,all}` flag

## Decisions Made

- Column resolution uses ordered candidate list (`_find_column()`) to handle the multiple column-naming conventions across Census 2011 CSV distributions (Kaggle mirror, data.gov.in API, censusindia.gov.in direct downloads all use different headers)
- Percentage columns derived from raw count columns when absent — prevents the ingestion from silently failing on CSV variants that provide absolute SC/ST/urban population counts rather than percentages
- NFHS-5 year set to `2021` (midpoint of 2019-21 fieldwork period — standard convention)
- IMR and MMR included in NFHS-5 indicator map but gracefully skipped if not in district-level CSV (these are typically available only at state level)
- Local directory fallback checked before download attempts — allows offline runs and avoids re-downloading when data already available

## Deviations from Plan

None — plan executed exactly as written.

One minor addition beyond the plan: `_compute_derived_census_columns()` added to handle Census 2011 CSV variants that provide raw counts (SC population, ST population, urban population) rather than percentages. This is Rule 2 (missing critical functionality) — without it, all three percentage indicators would silently produce NULL values from most real-world CSV sources.

## District Count Gap Handling

Per RESEARCH.md Pitfall 2 (documented, not an error):
- Census 2011: ~640 districts vs current LGD ~780 → post-2011 districts have no census rows
- NFHS-5: ~707 districts vs current LGD ~780 → some new districts missing
- All unmatched district names logged to `unmatched_districts.log` via `lgd_resolver`
- Summary printed after each run: matched count / unmatched count / indicators inserted

## User Setup Required

To run against a live database:
1. Ensure `DATABASE_URL` is set in `.env`
2. Ensure migrations `001_lgd_districts.sql`, `002_district_aliases.sql`, `006_demographics.sql` are applied
3. Seed LGD districts and aliases first: `python -m ingestion.scripts.seed_lgd && python -m ingestion.scripts.seed_aliases`
4. Place source CSVs:
   - Census 2011: `ingestion/data/raw/census/district_census_2011.csv`
     (download: https://www.kaggle.com/datasets/danofer/india-census)
   - NFHS-5: `ingestion/data/raw/nfhs5/nfhs5_district_factsheet.csv`
     (download: https://data.gov.in — search "NFHS-5 district factsheet")
5. Run: `python -m ingestion.scripts.ingest_demographics --source all`

## Self-Check: PASSED

All created files verified present. Commit 86849dd verified in git log.

---
*Phase: 01-data-foundation*
*Completed: 2026-04-06*
