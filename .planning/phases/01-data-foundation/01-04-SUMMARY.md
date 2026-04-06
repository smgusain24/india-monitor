---
phase: 01-data-foundation
plan: 04
subsystem: ingestion
tags: [python, pandas, psycopg3, lgd, ncrb, crime, tabula-py, camelot-py, per-capita, data-quality]

# Dependency graph
requires:
  - phase: 01-data-foundation/01-01a
    provides: crime_stats table schema (004_crime_stats.sql)
  - phase: 01-data-foundation/01-01b
    provides: ingestion.lib.lgd_resolver (resolve_lgd_code, load_lgd_lookup, load_alias_lookup), ingestion.lib.db
  - phase: 01-data-foundation/01-03
    provides: demographics table populated with Census 2011 population by lgd_code
provides:
  - ingestion/scripts/ingest_crime.py — NCRB crime data ingestion with CSV/PDF fallback, per-capita normalisation, and data quality metadata
affects: [district panel API queries, crime analysis endpoints, Phase 3 backend API]

# Tech tracking
tech-stack:
  added: []
  patterns:
    - YEAR_MAPPINGS dict pattern for handling per-year NCRB column name variability
    - tabula-py lattice->stream cascade for PDF table extraction
    - camelot-py as secondary PDF extraction fallback
    - Scanned-image PDF detection via empty DataFrame check with OCR warning (not implementation)
    - rate_per_100k = (crime_count / population) * 100_000 per-capita formula
    - Zero-submission district detection: all_lgd_codes - seen_lgd_codes after parsing
    - Data quality enum: complete / partial / missing / disputed

key-files:
  created:
    - ingestion/scripts/ingest_crime.py
  modified: []

key-decisions:
  - "NCRB LGD resolution uses threshold=75 (vs default 85) to handle abbreviations in NCRB district names"
  - "Scanned-image PDFs (2015-2017) flagged as data_quality='partial' with log warning — full OCR pipeline deferred"
  - "Zero-submission districts inserted explicitly with crime_count=0, rate_per_100k=0.0, data_quality='missing'"
  - "DISPUTED_DISTRICTS dict for hardcoding known data quality issues (e.g. UP underreporting)"
  - "data_source column records 'csv' vs 'pdf' vs 'pdf_ocr_required' per row"

patterns-established:
  - "Pattern: YEAR_MAPPINGS at module level — add new year entries without touching function logic"
  - "Pattern: _load_year_data() returns (DataFrame, source_string) — source propagated to crime_stats.data_source"
  - "Pattern: Per-year all_lgd_codes - seen_lgd_codes diff for zero-submission flagging"

requirements-completed: [CRIM-01, CRIM-02]

# Metrics
duration: 4min
completed: 2026-04-06
---

# Phase 01 Plan 04: NCRB Crime Ingestion Summary

**NCRB district crime data 2015-2023 with tabula-py/camelot-py PDF fallback, Census 2011 per-capita normalisation, and four-tier data quality metadata including zero-submission district flagging**

## Performance

- **Duration:** ~4 min
- **Started:** 2026-04-06T12:29:33Z
- **Completed:** 2026-04-06T12:33:40Z
- **Tasks:** 1
- **Files modified:** 1

## Accomplishments

- Created `ingestion/scripts/ingest_crime.py` with `YEAR_MAPPINGS` dict covering 2015-2023 NCRB column name variations, handling all eight crime categories (murder, robbery, theft, kidnapping & abduction, riots, dowry deaths, crimes against women, cybercrimes from 2017+)
- Implements CSV primary path (data.gov.in URLs + local file fallback) with PDF cascade fallback (tabula-py lattice → stream → camelot-py) and scanned-image detection per RESEARCH.md Pitfall 1
- Per-capita normalisation queries `demographics` table for Census 2011 population; missing population gracefully downgrades `data_quality` to `'partial'` rather than failing
- Zero-submission districts computed as `all_lgd_codes - seen_lgd_codes` and explicitly inserted with `crime_count=0`, `data_quality='missing'` — never silently omitted

## Task Commits

Each task was committed atomically:

1. **Task 1: NCRB crime data ingestion with CSV + PDF fallback** - `64fecb3` (feat)

**Plan metadata:** (docs commit below)

## Files Created/Modified

- `ingestion/scripts/ingest_crime.py` — full NCRB crime ingestion script:
  - `YEAR_MAPPINGS` — per-year column name mappings for 2015-2023 NCRB format changes
  - `DATA_GOV_IN_CSV_URLS` / `NCRB_PDF_URLS` — source URL registries
  - `_load_year_data(year)` — CSV primary path with PDF cascade fallback; returns (df, source)
  - `_extract_pdf_tables(pdf_path)` — tabula-py lattice → stream cascade
  - `_try_camelot_extraction(pdf_path)` — camelot-py secondary fallback
  - `_normalise_columns(df, year)` — applies year-specific column mapping, drops header repeat rows
  - `_load_population_map(conn)` — queries demographics for Census 2011 population
  - `_load_all_lgd_codes(conn)` — full active LGD code set for zero-submission detection
  - `_process_year(conn, year, ...)` — per-year orchestration with LGD resolution at threshold=75
  - `_upsert_rows(conn, rows)` — batch upsert via ON CONFLICT (lgd_code, year, crime_category) DO UPDATE
  - `ingest_crime(years, conn)` — main function with per-year summary table output
  - `main()` — CLI entrypoint with `--years` flag

## Decisions Made

- LGD resolution threshold set to 75 (vs standard 85) for NCRB data — per RESEARCH.md, NCRB uses more abbreviations in district names
- Scanned-image PDFs flagged as `data_quality='partial'` with a log warning; full OCR pipeline (pytesseract + pdf2image) not implemented — plan explicitly deferred this
- `DISPUTED_DISTRICTS` dict at module level for documenting known data quality issues (UP underreporting etc.) — extensible without code changes
- `data_source` column propagates 'csv' vs 'pdf' vs 'pdf_ocr_required' per crime row for audit traceability

## Deviations from Plan

None — plan executed exactly as written.

## Issues Encountered

None.

## User Setup Required

To run against a live database:
1. Ensure `DATABASE_URL` is set in `.env`
2. Ensure migrations `001_lgd_districts.sql`, `002_district_aliases.sql`, `004_crime_stats.sql`, `005_demographics.sql` are applied
3. Run demographics ingestion first: `python -m ingestion.scripts.ingest_demographics --source census`
4. Run: `python -m ingestion.scripts.ingest_crime` (all years) or `python -m ingestion.scripts.ingest_crime --years 2019 2020 2021`
5. Review `unmatched_districts.log` after first run to discover NCRB-specific aliases to add

Note: tabula-py requires Java installed; camelot-py requires Ghostscript. These are system dependencies.

## Next Phase Readiness

- `crime_stats` table will be fully populated after running `ingest_crime.py` against a live DB
- All four Phase 1 core datasets are now covered: elections (01-02), demographics (01-03), crime (01-04), agriculture (01-05)
- Data quality metadata enables API filtering (e.g., exclude `data_quality='missing'` rows from trend analysis)
- `unmatched_districts.log` review workflow in place — run script once, grep log for NCRB-specific mismatches, add aliases to `seed_aliases.py`

## Self-Check: PASSED

File `ingestion/scripts/ingest_crime.py` verified present. Commit `64fecb3` verified in git log.

---
*Phase: 01-data-foundation*
*Completed: 2026-04-06*
