-- Migration 004: Elections table
-- Purpose: One row per candidate per constituency per election cycle.
-- Covers Lok Sabha (LS) and Vidhan Sabha (VS) elections, 1977-2024.
-- Primary source: Lok Dhaba (TCPD, Ashoka University) CSVs + ECI for 2024.
-- Note: Constituency boundaries do NOT align 1-to-1 with administrative districts.
--       lgd_code here is the best-effort administrative district mapping.
--       A constituency may span multiple districts; we map to the primary district.

CREATE TABLE elections (
    id                  BIGSERIAL PRIMARY KEY,
    lgd_code            INTEGER REFERENCES lgd_districts(lgd_code),
    election_type       TEXT NOT NULL,          -- 'LS' (Lok Sabha) | 'VS' (Vidhan Sabha)
    year                INTEGER NOT NULL,
    constituency_name   TEXT NOT NULL,
    candidate_name      TEXT NOT NULL,
    party               TEXT,
    votes               INTEGER,
    vote_share          NUMERIC(5,2),           -- percentage, e.g. 45.23
    margin              INTEGER,                -- votes between winner and runner-up
    is_winner           BOOLEAN DEFAULT FALSE,
    turnout             NUMERIC(5,2),           -- voter turnout percentage
    state_name          TEXT,                   -- denormalised for query convenience
    created_at          TIMESTAMPTZ DEFAULT NOW(),

    CONSTRAINT uq_elections_candidate UNIQUE (lgd_code, election_type, year, constituency_name, candidate_name)
);

-- Primary query pattern: elections in a district across years
CREATE INDEX idx_elections_lgd_year ON elections(lgd_code, year);

-- Party-level queries
CREATE INDEX idx_elections_party ON elections(party);
