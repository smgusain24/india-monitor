---
gsd_state_version: 1.0
milestone: v1.0
milestone_name: milestone
status: unknown
last_updated: "2026-04-06T12:26:34.020Z"
progress:
  total_phases: 1
  completed_phases: 0
  total_plans: 7
  completed_plans: 4
---

# Project State

## Project Reference

See: .planning/PROJECT.md (updated 2026-03-28)

**Core value:** Click any district on a map, instantly see all its civic data in one unified view
**Current focus:** Phase 1 — Data Foundation

## Current Position

Phase: 1 of 6 (Data Foundation)
Plan: 6 of 7 in current phase
Status: In progress
Last activity: 2026-04-06 — Plan 01-04 complete: NCRB crime ingestion with CSV/PDF fallback, per-capita normalisation, data quality metadata

Progress: [███░░░░░░░] 20%

## Performance Metrics

**Velocity:**
- Total plans completed: 6
- Average duration: 4 min
- Total execution time: 0.33 hours

**By Phase:**

| Phase | Plans | Total | Avg/Plan |
|-------|-------|-------|----------|
| 01-data-foundation | 6 | 26 min | 4 min |

**Recent Trend:**
- Last 5 plans: 01-01b (4 min), 01-02 (4 min), 01-03 (2 min), 01-05 (6 min), 01-04 (4 min)
- Trend: Stable

*Updated after each plan completion*

## Accumulated Context

### Decisions

Decisions are logged in PROJECT.md Key Decisions table.
Recent decisions affecting current work:

- Project init: LGD codes as canonical district ID — only reliable cross-dataset join key
- Project init: All data in PostgreSQL (no static JSON) — uniform API layer, simpler frontend
- Project init: Data-first build order — real data from day one, no mock/placeholder phase
- Project init: MapLibre + PMTiles over Mapbox/Google — self-hostable, no API keys
- Project init: PMTiles must be hosted on Cloudflare R2 or VPS (not Vercel) — file size 500MB–2GB exceeds Vercel static limits
- 01-01a: Plain .sql migration files with custom runner — no Alembic/ORM per CONTEXT.md; schema_migrations tracks applied files
- 01-01a: crop_production uses state_lgd_code (not district FK) — production data only reliable at state level
- 01-01a: demographics uses indicator-per-row design — accommodates Census 118 attributes + variable NFHS-5 coverage
- 01-01b: rapidfuzz token_sort_ratio threshold=85 default; tune to 75 for NCRB abbreviations
- 01-01b: seed_lgd.py uses three-tier source: data.gov.in API → lgdirectory portal → local CSV fallback
- 01-01b: district_aliases.source values: lgd (canonical), manual (hardcoded), auto (suffix-stripped)
- 01-01b: unmatched_districts.log is append-only flat file — no DB writes on miss, never blocks ingestion
- 01-03: Census 2011 percentage columns derived from raw count columns when absent — handles Kaggle mirror CSV variant
- 01-03: NFHS-5 year=2021 (midpoint of 2019-21 fieldwork period); IMR/MMR gracefully skipped if state-level only
- 01-03: Local CSV fallback checked before download for both Census and NFHS-5 sources
- [Phase 01-data-foundation]: 01-02: Lok Dhaba (TCPD) primary election source — pre-cleaned CSVs; ECI 2024 CSV is optional supplement
- [Phase 01-data-foundation]: 01-02: Constituency-to-district mapping is approximate — use explicit district column when available, fuzzy match constituency name as fallback
- [Phase 01-data-foundation]: 01-02: Multi-candidate column name resolution handles Lok Dhaba CSV version variability without code changes
- 01-05: COMMODITIES list has 26 items — names match data.gov.in API commodity field values; adjustment may be needed based on actual API response
- 01-05: Beat schedule at crontab(hour=0, minute=30) UTC = 06:00 IST (IST=UTC+5:30)
- 01-05: Mandi-to-district resolution: try district field first (threshold=85), fall back to mandi_name (threshold=80)
- 01-05: Raw API responses saved to local filesystem during Phase 1; S3 migration path commented in code for Phase 6
- 01-05: State name mapping for crop production uses simple dict from lgd_districts (SELECT DISTINCT state_lgd_code, state_name)
- 01-04: NCRB LGD resolution threshold=75 (vs standard 85) for abbreviation-heavy NCRB district names
- 01-04: Zero-submission districts inserted with crime_count=0, data_quality='missing' — never silently omitted
- 01-04: Scanned-image PDFs (2015-2017 NCRB) flagged as data_quality='partial' — OCR pipeline deferred to future plan
- 01-04: YEAR_MAPPINGS dict at module level for NCRB format changes 2015-2023 — extensible without function changes

### Pending Todos

None yet.

### Blockers/Concerns

- Phase 1: Alias table scope unknown until each source (ECI, NCRB, Census, Agmarknet) is inspected manually. Budget 2–5 days per dataset.
- Phase 1: ECI and NCRB older PDFs may use pre-Unicode encodings or be scanned images — OCR fallback paths may be needed.
- Phase 2: India-compliant boundary source (Bhuvan vs MapmyIndia vs OGD) needs hands-on validation of LGD code coverage before committing.

## Session Continuity

Last session: 2026-04-06
Stopped at: Completed 01-04-PLAN.md — NCRB crime ingestion with CSV/PDF fallback, per-capita normalisation, and zero-submission flagging
Resume file: None
