# India Pulse

## What This Is

An open source civic intelligence platform that makes Indian government data visually accessible and explorable. Users click on any district or state on an interactive map and see a rich, unified data panel — elections, agriculture, crime, and demographics — all in one place. Built for curious citizens, journalists, and activists.

## Core Value

Click any district on a map, instantly see all its civic data in one unified view. If nothing else works, this interaction must.

## Requirements

### Validated

(None yet — ship to validate)

### Active

- [ ] Interactive India map (state + district level) with MapLibre GL JS + PMTiles
- [ ] District data panel with tabbed view (Elections, Agriculture, Crime, Demographics)
- [ ] All 4 dataset categories cleaned, LGD-normalised, and served from PostgreSQL
- [ ] Time series charts with D3.js (animated/scrubbable where data supports)
- [ ] Deep-link URLs reflecting full UI state (`/district/nagpur/crime?year=2020`)
- [ ] Choropleth colouring per active dataset/metric
- [ ] Dataset submission form → auto-creates GitHub Issue
- [ ] Open Graph meta tags for rich social previews per district
- [ ] Daily cron for agriculture prices (Agmarknet)
- [ ] Open source repo with contribution guidelines and dataset schema docs

### Out of Scope

- News RAG / journalism aggregation — separate system, different complexity class
- Corruption tracker — requires entity graph + legal data, v3+
- User accounts / authentication — not needed for a read-only data explorer
- Alerts and subscriptions — requires user accounts
- Mobile app — web-first; map interactions need dedicated mobile treatment (v2)
- State cultural profiles — Wikipedia/Wikidata integration parked for v2
- Multilingual UI — Hindi minimum parked for v2
- Embeddable iframes — parked for v2
- Radio / YouTube / social media ingestion — not a media platform

## Context

**Data landscape:** India has enormous publicly available civic data (elections since 1951, district-level crime, daily commodity prices, census demographics) scattered across dozens of government portals with inconsistent formatting. District names, state names, and district codes vary per dataset. No unified, interactive visualisation exists.

**LGD normalisation is the critical infrastructure:** All datasets normalised to Local Government Directory (LGD) codes as the canonical district identifier. Every dataset goes through fuzzy matching → LGD code lookup → canonical storage. An alias table maps known alternate names (e.g., "Bangalore" → Bengaluru LGD code). District boundary changes over time (splits, merges, renames) must be handled.

**Data cleaning is a major effort:** Each source (ECI, Agmarknet, NCRB, Census/NFHS) has different formats, encodings, and sometimes PDF tables. Per-dataset Python cleaning scripts will be built, all included in the repo for reproducibility. Data cleaning happens as a dedicated phase before UI work — the app uses real data from day one.

**Architecture decision — all data in PostgreSQL:** Unlike the original PRD's hybrid approach (static JSON + DB), all datasets will be served uniformly through PostgreSQL via FastAPI. This simplifies the frontend (single API pattern) and the mental model. No static JSON flat files.

**Design reference:** Bloomberg terminal aesthetic. Dense, data-rich, editorial. Reference: worldmonitor.app. Dark/neutral palette, tight typography, no decorative fluff.

**Target audience:**
- Curious citizens: understand their own district, share discoveries
- Journalists & researchers: quick reference, source for stories
- Activists & NGOs: ground advocacy in data, highlight neglected districts

## Constraints

- **Tech stack — Frontend:** SvelteKit + Tailwind CSS + MapLibre GL JS + D3.js
- **Tech stack — Backend:** FastAPI (Python) + PostgreSQL + PostGIS + Redis + Celery
- **Tech stack — Map tiles:** PMTiles (self-hostable, no API key dependency)
- **Infrastructure:** Vercel (frontend) + single VPS (API + DB) for v1
- **Data sources:** Only publicly available government datasets — no proprietary data
- **Editorial stance:** Data presented without political framing — no editorial positions on outcomes
- **License:** MIT — all ingestion scripts, schemas, and normalisation utilities included

## Key Decisions

| Decision | Rationale | Outcome |
|----------|-----------|---------|
| LGD codes as canonical district ID | Only reliable cross-dataset join key; government standard | — Pending |
| All data in PostgreSQL (no static JSON) | Uniform API layer, simpler frontend, single serving pattern | — Pending |
| Data-first build order | Real data from day one, no mock/placeholder phase | — Pending |
| MapLibre + PMTiles over Mapbox/Google | Self-hostable, no API keys, free, open source aligned | — Pending |
| GitHub Issues for dataset submissions | Keeps contributions open to non-technical users while maintaining editorial control | — Pending |
| SvelteKit over Next.js/Nuxt | SSR for SEO, fast initial load, smaller bundle, good DX | — Pending |

---

# IMPORTANT
Absolutely no git add or commit or push commands.

*Last updated: 2026-03-28 after initialization*
