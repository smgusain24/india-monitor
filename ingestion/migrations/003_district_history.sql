-- Migration 003: District boundary change history
-- Purpose: Records known district boundary changes (splits, merges, renames) since 2001.
-- Used to map historical dataset rows to the correct current (2024) LGD code.
-- Key events: Telangana bifurcation 2014/2016-2019 (23 new districts),
--             Andhra Pradesh reorganisation 2022 (doubled to 26 districts),
--             Jammu & Kashmir reorganisation 2019 (UT creation + new districts).

CREATE TABLE district_history (
    id              SERIAL PRIMARY KEY,
    lgd_code        INTEGER NOT NULL REFERENCES lgd_districts(lgd_code),
    event_type      TEXT NOT NULL,          -- 'split' | 'merge' | 'rename'
    old_name        TEXT,                   -- name before the event
    new_name        TEXT,                   -- name after the event (if rename)
    parent_lgd_code INTEGER,               -- for split events: the source district lgd_code
    effective_date  DATE,                   -- when the change took effect
    source          TEXT,                   -- e.g. 'gazette_notification', 'lgd_update'
    notes           TEXT,                   -- free-text context
    created_at      TIMESTAMPTZ DEFAULT NOW()
);

-- Index for looking up history of a specific district
CREATE INDEX idx_district_history_lgd ON district_history(lgd_code);

-- Index for tracing back from a parent district (split tracking)
CREATE INDEX idx_district_history_parent ON district_history(parent_lgd_code);
