-- Migration 008: Crop production data (state-level, annual)
-- Purpose: Annual crop production statistics at state level.
--          District-level crop production data is not consistently available
--          across sources, so this table is intentionally state-level.
-- Source: data.gov.in catalog crop production datasets.
-- Note: No lgd_code FK here — state_lgd_code references the state-level LGD code,
--       not a district. State-level so no district normalisation required.

CREATE TABLE crop_production (
    id                  BIGSERIAL PRIMARY KEY,
    state_lgd_code      INTEGER NOT NULL,   -- state LGD code (not district)
    state_name          TEXT NOT NULL,       -- denormalised for convenience
    crop                TEXT NOT NULL,       -- e.g. 'Rice', 'Wheat', 'Cotton'
    season              TEXT,               -- 'Kharif' | 'Rabi' | 'Zaid' | 'Annual'
    year                INTEGER NOT NULL,   -- crop year (e.g. 2022 for 2022-23)
    area_hectares       NUMERIC,            -- area under cultivation
    production_tonnes   NUMERIC,            -- total production
    yield_per_hectare   NUMERIC,            -- derived: production / area
    source              TEXT,               -- 'data_gov_in' | 'indiastat'
    created_at          TIMESTAMPTZ DEFAULT NOW(),

    CONSTRAINT uq_crop_production UNIQUE (state_lgd_code, crop, season, year)
);

-- Primary query: crop production in a state over years
CREATE INDEX idx_crop_production_state_year ON crop_production(state_lgd_code, year);
