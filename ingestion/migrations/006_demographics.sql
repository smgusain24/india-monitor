-- Migration 006: Demographics table
-- Purpose: Core demographic indicators per district from Census 2011 and NFHS-5.
-- Sources:
--   census_2011: data.gov.in / census2011.co.in (640 districts; new districts post-2011 will have NULL)
--   nfhs_5: data.gov.in "NFHS-5 India Districts Factsheet Data (Provisional)" (707 districts)
-- Key indicators:
--   Census 2011: population, literacy_rate, sex_ratio, urban_pct, sc_pct, st_pct
--   NFHS-5: imr (infant mortality), stunting_pct, anaemia_pct, vaccination_pct, mmr

CREATE TABLE demographics (
    id              BIGSERIAL PRIMARY KEY,
    lgd_code        INTEGER NOT NULL REFERENCES lgd_districts(lgd_code),
    source          TEXT NOT NULL,          -- 'census_2011' | 'nfhs_5'
    indicator_name  TEXT NOT NULL,          -- e.g. 'population', 'literacy_rate', 'imr'
    indicator_value NUMERIC,
    unit            TEXT,                   -- e.g. 'count', 'percent', 'per_1000_births'
    year            INTEGER,               -- reference year (2011 for census, 2019-21 for NFHS-5)
    created_at      TIMESTAMPTZ DEFAULT NOW(),

    CONSTRAINT uq_demographics UNIQUE (lgd_code, source, indicator_name)
);

-- Primary query pattern: all indicators for a district from a specific source
CREATE INDEX idx_demographics_lgd_source ON demographics(lgd_code, source);
