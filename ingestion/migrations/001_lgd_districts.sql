-- Migration 001: LGD Districts master table
-- Purpose: Canonical district reference table using official Local Government Directory codes.
-- All other tables join to this via lgd_code foreign key.
-- Source: lgdirectory.gov.in / data.gov.in

CREATE TABLE lgd_districts (
    lgd_code        INTEGER PRIMARY KEY,
    district_name   TEXT NOT NULL,
    state_lgd_code  INTEGER NOT NULL,
    state_name      TEXT NOT NULL,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ DEFAULT NOW()
);

-- Index for filtering by state (common join pattern)
CREATE INDEX idx_lgd_districts_state ON lgd_districts(state_lgd_code);

-- Case-insensitive name lookup (used by alias seeding and fuzzy matching)
CREATE INDEX idx_lgd_districts_name_lower ON lgd_districts(LOWER(district_name));
