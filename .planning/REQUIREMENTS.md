# Requirements: India Pulse

**Defined:** 2026-03-28
**Core Value:** Click any district on a map, instantly see all its civic data in one unified view

## v1 Requirements

Requirements for initial release. Each maps to roadmap phases.

### Data Infrastructure

- [x] **DATA-01**: LGD master table with canonical codes for all current Indian districts (~780)
- [x] **DATA-02**: District alias table mapping common name variants (Bangalore→Bengaluru, Bombay→Mumbai, etc.) to LGD codes
- [x] **DATA-03**: District history table tracking boundary changes (splits, merges, renames) since 2001
- [ ] **DATA-04**: India-compliant district boundary GeoJSON sourced from Survey of India (not OSM) keyed to LGD codes
- [ ] **DATA-05**: PMTiles file generated from compliant boundaries for MapLibre rendering

### Data Ingestion — Elections

- [x] **ELEC-01**: ECI Lok Sabha results ingested and LGD-normalised (1977–2024 minimum)
- [x] **ELEC-02**: Key fields stored: constituency, winner, party, votes, margin, turnout

### Data Ingestion — Agriculture

- [x] **AGRI-01**: Agmarknet daily mandi prices ingested and LGD-normalised
- [x] **AGRI-02**: Celery cron job fetches Agmarknet prices daily with staleness detection (reported_date vs fetched_at)
- [x] **AGRI-03**: Crop production data ingested (state-level, annual)

### Data Ingestion — Crime

- [x] **CRIM-01**: NCRB district-level crime data ingested and LGD-normalised (2015–2023)
- [x] **CRIM-02**: Crime data includes per-capita normalisation and data quality metadata (zero-submission flags)

### Data Ingestion — Demographics

- [x] **DEMO-01**: Census 2011 district-level indicators ingested (population, literacy, sex ratio, SC/ST %, urban %)
- [x] **DEMO-02**: NFHS-5 health indicators ingested (stunting, anaemia, vaccination rates)

### Backend API

- [ ] **API-01**: FastAPI serves `/api/v1/district/:lgd_code` returning all datasets for a district
- [ ] **API-02**: PostgreSQL + PostGIS stores all data with proper spatial indexes
- [ ] **API-03**: Redis caches API responses for frequently accessed districts
- [ ] **API-04**: Choropleth aggregate endpoint returns metric values for all districts (for map colouring)

### Interactive Map

- [ ] **MAP-01**: User can view India map at state level (default view) using MapLibre GL JS + PMTiles
- [ ] **MAP-02**: User can toggle to district-level view (or zoom triggers it)
- [ ] **MAP-03**: User can click a district to select it and open the data panel
- [ ] **MAP-04**: User can hover a district to see tooltip with key stat
- [ ] **MAP-05**: Map recolours as choropleth based on selected dataset/metric
- [ ] **MAP-06**: Map state (zoom, center, selected district) reflected in URL

### District Data Panel

- [ ] **PANEL-01**: User sees district header (name, state, population) when district is selected
- [ ] **PANEL-02**: User can switch between tabs: Elections, Agriculture, Crime, Demographics
- [ ] **PANEL-03**: Elections tab shows party history, turnout, margins for the district
- [ ] **PANEL-04**: Agriculture tab shows commodity price data for the district's region
- [ ] **PANEL-05**: Crime tab shows category breakdown and year-over-year data
- [ ] **PANEL-06**: Demographics tab shows Census indicators and NFHS health stats
- [ ] **PANEL-07**: Each tab shows data source attribution with link to original source

### Search & Navigation

- [ ] **NAV-01**: User can search for a district by name (fuzzy matching against alias table)
- [ ] **NAV-02**: Search result selection flies map to district and opens its panel

### URLs & Routing

- [ ] **URL-01**: Every district has a canonical URL: `/district/:slug`
- [ ] **URL-02**: Every state has a canonical URL: `/state/:slug`
- [ ] **URL-03**: Active tab reflected in URL: `/district/:slug/:tab`
- [ ] **URL-04**: Filters reflected in URL query params: `?year=2020`

### Design & UX

- [ ] **UX-01**: Bloomberg terminal aesthetic — dark/neutral palette, tight typography, dense data display
- [ ] **UX-02**: SvelteKit SSR for SEO and fast initial load
- [ ] **UX-03**: Tailwind CSS for consistent styling

### Infrastructure

- [ ] **INFRA-01**: Frontend deployed to Vercel
- [ ] **INFRA-02**: Backend (FastAPI + PostgreSQL + Redis + Celery) deployed to single VPS
- [ ] **INFRA-03**: GitHub Actions CI/CD pipeline

### Open Source

- [ ] **OSS-01**: Public GitHub repo with MIT license
- [ ] **OSS-02**: All data ingestion scripts included in repo
- [ ] **OSS-03**: Dataset schema documented for contributors
- [ ] **OSS-04**: CONTRIBUTING.md with guide for adding datasets

## v2 Requirements

Deferred to future release. Tracked but not in current roadmap.

### Charts & Visualisation

- **VIZ-01**: Time series charts with D3.js (animated/scrubbable)
- **VIZ-02**: Animated choropleth time-series playback
- **VIZ-03**: District percentile ranking ("Rank 87/700 in crime rate")

### Social & Sharing

- **SHARE-01**: Open Graph meta tags per district for rich social previews
- **SHARE-02**: Dataset submission form → auto-creates GitHub Issue
- **SHARE-03**: CSV/JSON data download per district per dataset
- **SHARE-04**: Embeddable iframes for journalists

### Internationalisation

- **I18N-01**: Hindi UI translation
- **I18N-02**: Regional language support

### Content

- **CONT-01**: State cultural profiles (Wikipedia/Wikidata integration)
- **CONT-02**: Cross-dataset correlation hints

## Out of Scope

| Feature | Reason |
|---------|--------|
| User accounts / authentication | No value for read-only explorer; deep links replace saved views |
| News RAG / journalism aggregation | Different complexity class entirely; separate system |
| Corruption tracker | Requires entity graph + legal data; v3+ |
| Alerts and subscriptions | Requires user accounts infrastructure |
| Mobile native app | Web-first; map interactions need dedicated mobile treatment |
| AI-generated district summaries | Hallucination risk severe for civic/political data |
| Comment sections / community forum | Moderation burden; political trolling risk |
| Political commentary / development rankings | Composite rankings imply political positions; undermines neutral stance |
| Real-time data for static datasets | Elections/census/crime are not real-time; false freshness is an anti-pattern |

## Traceability

Which phases cover which requirements. Updated during roadmap creation.

| Requirement | Phase | Status |
|-------------|-------|--------|
| DATA-01 | Phase 1 | Complete |
| DATA-02 | Phase 1 | Complete |
| DATA-03 | Phase 1 | Complete |
| DATA-04 | Phase 2 | Pending |
| DATA-05 | Phase 2 | Pending |
| ELEC-01 | Phase 1 | Complete |
| ELEC-02 | Phase 1 | Complete |
| AGRI-01 | Phase 1 | Complete |
| AGRI-02 | Phase 1 | Complete |
| AGRI-03 | Phase 1 | Complete |
| CRIM-01 | Phase 1 | Complete |
| CRIM-02 | Phase 1 | Complete |
| DEMO-01 | Phase 1 | Complete |
| DEMO-02 | Phase 1 | Complete |
| API-01 | Phase 3 | Pending |
| API-02 | Phase 3 | Pending |
| API-03 | Phase 3 | Pending |
| API-04 | Phase 3 | Pending |
| MAP-01 | Phase 4 | Pending |
| MAP-02 | Phase 4 | Pending |
| MAP-03 | Phase 4 | Pending |
| MAP-04 | Phase 4 | Pending |
| MAP-05 | Phase 4 | Pending |
| MAP-06 | Phase 4 | Pending |
| PANEL-01 | Phase 5 | Pending |
| PANEL-02 | Phase 5 | Pending |
| PANEL-03 | Phase 5 | Pending |
| PANEL-04 | Phase 5 | Pending |
| PANEL-05 | Phase 5 | Pending |
| PANEL-06 | Phase 5 | Pending |
| PANEL-07 | Phase 5 | Pending |
| NAV-01 | Phase 6 | Pending |
| NAV-02 | Phase 6 | Pending |
| URL-01 | Phase 4 | Pending |
| URL-02 | Phase 4 | Pending |
| URL-03 | Phase 4 | Pending |
| URL-04 | Phase 4 | Pending |
| UX-01 | Phase 5 | Pending |
| UX-02 | Phase 4 | Pending |
| UX-03 | Phase 5 | Pending |
| INFRA-01 | Phase 6 | Pending |
| INFRA-02 | Phase 6 | Pending |
| INFRA-03 | Phase 6 | Pending |
| OSS-01 | Phase 6 | Pending |
| OSS-02 | Phase 6 | Pending |
| OSS-03 | Phase 6 | Pending |
| OSS-04 | Phase 6 | Pending |

**Coverage:**
- v1 requirements: 47 total
- Mapped to phases: 47
- Unmapped: 0

---
*Requirements defined: 2026-03-28*
*Last updated: 2026-03-28 after roadmap creation*
