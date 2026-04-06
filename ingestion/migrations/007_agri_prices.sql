-- Migration 007: Agricultural mandi prices
-- Purpose: Daily commodity prices from Agmarknet, per mandi (market), LGD-normalised.
-- Source: data.gov.in Agmarknet API (primary); direct Agmarknet scraping (fallback).
-- Cron: Daily at 06:00 IST (00:30 UTC) via Celery Beat.
-- Staleness tracking: reported_date (when price was valid) + fetched_at (when we fetched it).
--                    Per-mandi granularity per CONTEXT.md decision.
-- Upsert pattern: ON CONFLICT (lgd_code, commodity, mandi_name, reported_date)
--                 DO UPDATE SET ... fetched_at = NOW()
-- Commodities covered: top 20-30 staples (rice, wheat, onion, potato, tomato,
--                      dal varieties, sugar, milk, mustard, groundnut, etc.)

CREATE TABLE agri_prices (
    id              BIGSERIAL PRIMARY KEY,
    lgd_code        INTEGER NOT NULL REFERENCES lgd_districts(lgd_code),
    commodity       TEXT NOT NULL,          -- e.g. 'Onion', 'Rice', 'Wheat'
    mandi_name      TEXT NOT NULL,          -- market name as reported by Agmarknet
    reported_date   DATE NOT NULL,          -- date the price was valid (from source)
    min_price       NUMERIC(10,2),          -- minimum price (INR per quintal)
    max_price       NUMERIC(10,2),          -- maximum price (INR per quintal)
    modal_price     NUMERIC(10,2),          -- modal (most common) price (INR per quintal)
    fetched_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),  -- when this row was fetched/updated

    CONSTRAINT uq_agri_prices UNIQUE (lgd_code, commodity, mandi_name, reported_date)
);

-- Primary query: price trend for a district over time
CREATE INDEX idx_agri_prices_lgd_date ON agri_prices(lgd_code, reported_date DESC);

-- Commodity-level queries across districts
CREATE INDEX idx_agri_prices_commodity ON agri_prices(commodity);
