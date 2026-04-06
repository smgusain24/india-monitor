# Roadmap: India Pulse

## Overview

India Pulse is built data-first. The entire product is a read-only view over PostgreSQL, so the build order is non-negotiable: LGD infrastructure and dataset ingestion come before any API work, the PMTiles file must exist before MapLibre can render, and the API must be working before SvelteKit SSR load functions can be written. Six phases take this from empty repo to a live, open-source civic intelligence platform where any citizen can click a district and see unified elections, agriculture, crime, and demographics data.

## Phases
/gsd:discuss-phase 1
**Phase Numbering:**
- Integer phases (1, 2, 3): Planned milestone work
- Decimal phases (2.1, 2.2): Urgent insertions (marked with INSERTED)

Decimal phases appear between their surrounding integers in numeric order.

- [ ] **Phase 1: Data Foundation** - LGD infrastructure, all four dataset ingestion pipelines, Celery cron for Agmarknet
- [ ] **Phase 2: Map Tiles** - India-compliant district + state boundary PMTiles file generated from Survey of India sources
- [ ] **Phase 3: Backend API** - FastAPI domain routers for all 4 datasets, Redis caching, choropleth aggregate endpoint
- [ ] **Phase 4: Interactive Map + SvelteKit Shell** - Full-screen choropleth map, district click navigation, URL as single source of truth
- [ ] **Phase 5: District Data Panel** - Tabbed data panel for all 4 datasets, data attribution, data quality indicators
- [ ] **Phase 6: Open Source + Launch Prep** - Infrastructure deployment, CI/CD, OSS artifacts, search/navigation, final UX polish

## Phase Details

### Phase 1: Data Foundation
**Goal**: All four civic datasets are ingested, LGD-normalised, and queryable in PostgreSQL with zero unmatched district rows
**Depends on**: Nothing (first phase)
**Requirements**: DATA-01, DATA-02, DATA-03, ELEC-01, ELEC-02, AGRI-01, AGRI-02, AGRI-03, CRIM-01, CRIM-02, DEMO-01, DEMO-02
**Success Criteria** (what must be TRUE):
  1. A SQL query on `lgd_districts` returns all ~780 current Indian districts with canonical codes
  2. A SQL query on `district_aliases` resolves "Bangalore", "Bombay", "Orissa", and other known variants to their correct LGD codes
  3. Every ingestion script emits zero rows in `unmatched_districts.log` — no district in any dataset fails to resolve to an LGD code
  4. A SQL query for any given LGD code returns election results (1977–2024), crime data (2015–2023), demographic indicators (Census 2011 + NFHS-5), and agriculture prices without NULL dataset blocks
  5. Agmarknet Celery cron runs daily, upserts new prices, and records both `reported_date` and `fetched_at` so staleness is detectable
**Plans:** 5/7 plans executed
  - [ ] 01-01-PLAN.md -- PostgreSQL schema, migration runner, shared libs, LGD master + alias seeding
  - [ ] 01-02-PLAN.md -- Election results ingestion (Lok Dhaba CSV, 1977-2024)
  - [ ] 01-03-PLAN.md -- Demographics ingestion (Census 2011 + NFHS-5)
  - [ ] 01-04-PLAN.md -- Crime data ingestion (NCRB 2015-2023, per-capita normalisation)
  - [ ] 01-05-PLAN.md -- Agriculture ingestion (Agmarknet backfill + Celery cron + crop production)

### Phase 2: Map Tiles
**Goal**: A legally compliant India PMTiles file exists and serves district + state boundaries with LGD codes as feature IDs
**Depends on**: Phase 1 (LGD codes needed as feature property in tiles)
**Requirements**: DATA-04, DATA-05
**Success Criteria** (what must be TRUE):
  1. The `.pmtiles` file renders all Indian state and district boundaries in a local MapLibre test page
  2. Kashmir and Arunachal Pradesh boundary lines match Survey of India official depiction (verified visually against reference map)
  3. Every district feature in the tile set has a `lgd_code` property that matches the `lgd_districts` master table with zero orphans
  4. The PMTiles file is hosted (Cloudflare R2 or VPS) and accessible via HTTP range requests — not Vercel static files
**Plans**: TBD

### Phase 3: Backend API
**Goal**: A working FastAPI serving all 4 dataset domains with Redis caching and a choropleth aggregate endpoint for all 750+ districts
**Depends on**: Phase 1 (data in PostgreSQL)
**Requirements**: API-01, API-02, API-03, API-04
**Success Criteria** (what must be TRUE):
  1. `GET /api/v1/district/567` returns a combined JSON response with elections, agriculture, crime, and demographics data for that LGD code
  2. `GET /api/v1/choropleth?metric=crime_rate` returns a value for every district in under 500ms (materialized view or equivalent)
  3. A second request to any district endpoint returns the cached response from Redis (verifiable via response headers or logs)
  4. The API is browsable via OpenAPI docs at `/docs` with all endpoints documented
**Plans**: TBD

### Phase 4: Interactive Map + SvelteKit Shell
**Goal**: A user can open the app, see India choropleth on a MapLibre map, click any district, and have the URL update to reflect the full navigation state
**Depends on**: Phase 2 (PMTiles file), Phase 3 (choropleth API endpoint)
**Requirements**: MAP-01, MAP-02, MAP-03, MAP-04, MAP-05, MAP-06, URL-01, URL-02, URL-03, URL-04, UX-02
**Success Criteria** (what must be TRUE):
  1. A user opening the app sees India rendered as a choropleth map with district boundaries at district zoom and state boundaries at state zoom
  2. A user clicking any district sees a tooltip with a key stat and the URL updates to `/district/:slug`
  3. A user sharing a deep link URL (e.g., `/district/nagpur/crime?year=2020`) — the recipient sees the map centered on Nagpur with the district highlighted and the Crime tab active
  4. A user selecting a different dataset metric sees the choropleth recolour without a page reload
  5. MapLibre initializes inside `onMount` only — the server never crashes from missing `window`/`document`
**Plans**: TBD

### Phase 5: District Data Panel
**Goal**: A user clicking any district sees a tabbed data panel with elections, agriculture, crime, and demographics data — including data quality context
**Depends on**: Phase 3 (all 4 dataset API endpoints), Phase 4 (SvelteKit routing + URL state)
**Requirements**: PANEL-01, PANEL-02, PANEL-03, PANEL-04, PANEL-05, PANEL-06, PANEL-07, UX-01, UX-03
**Success Criteria** (what must be TRUE):
  1. A user clicking a district sees a panel header showing district name, state, and population
  2. A user can switch between Elections, Agriculture, Crime, and Demographics tabs — each loads data for that district
  3. Crime data is displayed as per-capita rate (per 100,000) by default with a tooltip surfacing the `data_completeness` field (complete / partial / missing / disputed)
  4. Agriculture prices show `reported_date` prominently — not `fetched_at` — so the user can see if data is genuinely fresh
  5. Every tab footer shows the data source name with a link to the original government source
**Plans**: TBD

### Phase 6: Open Source + Launch Prep
**Goal**: The platform is deployed to production, the repo is public with contribution infrastructure, and users can search for any district by name
**Depends on**: Phase 4 (working map), Phase 5 (working panel)
**Requirements**: NAV-01, NAV-02, INFRA-01, INFRA-02, INFRA-03, OSS-01, OSS-02, OSS-03, OSS-04
**Success Criteria** (what must be TRUE):
  1. A user typing "Bangalore" in the search box sees Bengaluru as a result, selects it, and the map flies to that district with the panel opening
  2. The frontend is live on Vercel and the FastAPI + PostgreSQL + Redis + Celery stack is running on VPS — the production URL loads India Pulse with real data
  3. A GitHub Actions CI/CD run completes green on a pull request to the repo
  4. A new contributor can follow CONTRIBUTING.md to understand the dataset schema, run ingestion scripts locally, and submit a new dataset as a GitHub Issue
**Plans**: TBD

## Progress

**Execution Order:**
Phases execute in numeric order: 1 → 2 → 3 → 4 → 5 → 6

| Phase | Plans Complete | Status | Completed |
|-------|----------------|--------|-----------|
| 1. Data Foundation | 5/7 | In Progress|  |
| 2. Map Tiles | 0/TBD | Not started | - |
| 3. Backend API | 0/TBD | Not started | - |
| 4. Interactive Map + SvelteKit Shell | 0/TBD | Not started | - |
| 5. District Data Panel | 0/TBD | Not started | - |
| 6. Open Source + Launch Prep | 0/TBD | Not started | - |
