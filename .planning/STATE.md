# Project State

## Project Reference

See: .planning/PROJECT.md (updated 2026-03-28)

**Core value:** Click any district on a map, instantly see all its civic data in one unified view
**Current focus:** Phase 1 — Data Foundation

## Current Position

Phase: 1 of 6 (Data Foundation)
Plan: 2 of TBD in current phase
Status: In progress
Last activity: 2026-04-06 — Plan 01b complete: shared lib modules (db, lgd_resolver, unmatched_log) and seed scripts (seed_lgd, seed_aliases)

Progress: [██░░░░░░░░] 10%

## Performance Metrics

**Velocity:**
- Total plans completed: 2
- Average duration: 3.5 min
- Total execution time: 0.12 hours

**By Phase:**

| Phase | Plans | Total | Avg/Plan |
|-------|-------|-------|----------|
| 01-data-foundation | 2 | 7 min | 3.5 min |

**Recent Trend:**
- Last 5 plans: 01-01a (3 min), 01-01b (4 min)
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

### Pending Todos

None yet.

### Blockers/Concerns

- Phase 1: Alias table scope unknown until each source (ECI, NCRB, Census, Agmarknet) is inspected manually. Budget 2–5 days per dataset.
- Phase 1: ECI and NCRB older PDFs may use pre-Unicode encodings or be scanned images — OCR fallback paths may be needed.
- Phase 1: Agmarknet has no official API — scraping approach and rate limits need investigation before Celery task is written.
- Phase 2: India-compliant boundary source (Bhuvan vs MapmyIndia vs OGD) needs hands-on validation of LGD code coverage before committing.

## Session Continuity

Last session: 2026-04-06
Stopped at: Completed 01-01b-PLAN.md — shared lib modules and seed scripts created
Resume file: None
