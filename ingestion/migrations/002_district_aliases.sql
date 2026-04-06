-- Migration 002: District alias mapping table
-- Purpose: Maps alternative district name spellings/variants to canonical LGD codes.
-- Alias key is stored lowercase-normalised for case-insensitive exact matching.
-- Examples: 'bangalore' -> 572, 'bombay' -> 502, 'orissa districts' -> relevant code
-- Extended incrementally as unmatched rows surface during ingestion.

CREATE TABLE district_aliases (
    alias       TEXT PRIMARY KEY,           -- lowercase, whitespace-normalised
    lgd_code    INTEGER NOT NULL REFERENCES lgd_districts(lgd_code),
    source      TEXT,                       -- 'manual' | 'ncrb' | 'eci' | 'agmarknet' | 'census'
    created_at  TIMESTAMPTZ DEFAULT NOW()
);

-- Index for reverse lookup: all aliases for a given district
CREATE INDEX idx_district_aliases_lgd ON district_aliases(lgd_code);
