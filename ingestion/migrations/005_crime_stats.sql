-- Migration 005: Crime statistics table
-- Purpose: District-level crime data from NCRB "Crime in India" reports, 2015-2023.
-- Sources: data.gov.in CSV downloads where available; NCRB PDF extraction as fallback.
-- Note: Year-to-year format changes in NCRB reports require per-year column mappings.
--       Scanned PDFs (especially 2015-2017) may require OCR fallback.
--       rate_per_100k is derived at ingest time using population from demographics table.

CREATE TABLE crime_stats (
    id              BIGSERIAL PRIMARY KEY,
    lgd_code        INTEGER NOT NULL REFERENCES lgd_districts(lgd_code),
    year            INTEGER NOT NULL,
    crime_category  TEXT NOT NULL,          -- e.g. 'murder', 'rape', 'robbery', 'total_ipc'
    crime_count     INTEGER,
    population      INTEGER,               -- population used for rate calculation
    rate_per_100k   NUMERIC(10,2),         -- crimes per 100,000 population
    data_quality    TEXT DEFAULT 'complete',  -- 'complete' | 'partial' | 'missing' | 'disputed'
    source          TEXT,                   -- 'data_gov_in_csv' | 'ncrb_pdf' | 'ncrb_ocr'
    created_at      TIMESTAMPTZ DEFAULT NOW(),

    CONSTRAINT uq_crime_stats UNIQUE (lgd_code, year, crime_category)
);

-- Primary query pattern: crime in a district over years
CREATE INDEX idx_crime_stats_lgd_year ON crime_stats(lgd_code, year);
