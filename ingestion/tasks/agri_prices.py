"""Daily Agmarknet price fetch Celery task.

Triggered by Celery Beat at 06:00 IST (00:30 UTC) daily.
Fetches yesterday's mandi prices from data.gov.in Agmarknet API,
resolves mandi district names to LGD codes, and upserts into agri_prices.

Retry policy:
    max_retries=3 (Celery bind)
    tenacity: 3 attempts, exponential backoff 4s → 60s
    Per CONTEXT.md: "Retry 3 times with exponential backoff. Log failures."

Staleness tracking:
    reported_date — the actual market date from Agmarknet (yesterday)
    fetched_at    — NOW() at insert time
    Granularity: per mandi (market), not aggregated at district level.
    Per CONTEXT.md: "Staleness tracking: Per mandi granularity."

Raw response storage:
    Saved to ingestion/data/raw/agmarknet/{YYYY-MM-DD}/ on local filesystem.
    S3 migration note in ingest_agri_backfill.py applies here too.
"""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

import requests
from tenacity import (
    RetryError,
    retry,
    stop_after_attempt,
    wait_exponential,
)

from ingestion.lib.db import get_pool
from ingestion.lib.lgd_resolver import (
    load_alias_lookup,
    load_lgd_lookup,
    resolve_lgd_code,
)
from ingestion.tasks.celery_app import app

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants — shared with backfill script
# ---------------------------------------------------------------------------

COMMODITIES: list[str] = [
    # Grains
    "Rice",
    "Wheat",
    "Maize",
    "Bajra(Pearl Millet/Cumbu)",
    "Jowar(Sorghum)",
    "Ragi (Finger Millet/Nagli/Koda)",
    # Pulses
    "Arhar (Tur/Red Gram)(Whole)",
    "Moong Dal (Green Gram Dal)",
    "Urad (Black Gram)",
    "Gram(Chick Pea)(Whole)",
    "Masur Dal (Lentil)",
    # Vegetables
    "Onion",
    "Potato",
    "Tomato",
    "Green Peas",
    "Cauliflower",
    "Cabbage",
    "Brinjal",
    # Fruits
    "Banana",
    "Apple",
    "Mango",
    # Others
    "Sugar",
    "Milk",
    "Groundnut",
    "Mustard Oil",
    "Soyabean",
]

DATA_GOV_API_URL = (
    "https://api.data.gov.in/resource/9ef84268-d588-465a-a308-a864a43d0070"
)

RAW_DATA_DIR = Path(__file__).parent.parent / "data" / "raw" / "agmarknet"

API_SLEEP_SECONDS = 1
API_PAGE_LIMIT = 500


# ---------------------------------------------------------------------------
# Tenacity retry decorator — wraps individual HTTP calls
# ---------------------------------------------------------------------------

def _retry_http():
    """Return a tenacity retry decorator for API calls."""
    return retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=4, max=60),
        reraise=True,
    )


# ---------------------------------------------------------------------------
# API helpers
# ---------------------------------------------------------------------------

@_retry_http()
def _fetch_page(
    commodity: str,
    target_date: date,
    api_key: str,
    offset: int,
    session: requests.Session,
) -> dict:
    """Fetch one page of Agmarknet prices with tenacity retry."""
    params = {
        "api-key": api_key,
        "format": "json",
        "filters[commodity]": commodity,
        "filters[arrival_date][from]": target_date.strftime("%d/%m/%Y"),
        "filters[arrival_date][to]": target_date.strftime("%d/%m/%Y"),
        "offset": offset,
        "limit": API_PAGE_LIMIT,
    }
    resp = session.get(DATA_GOV_API_URL, params=params, timeout=30)
    resp.raise_for_status()
    return resp.json()


def _save_raw_response(commodity: str, date_str: str, data: dict) -> None:
    """Save raw API JSON response to local filesystem."""
    day_dir = RAW_DATA_DIR / date_str
    day_dir.mkdir(parents=True, exist_ok=True)
    safe_name = (
        commodity
        .replace("/", "_")
        .replace(" ", "_")
        .replace("(", "")
        .replace(")", "")
    )
    out_path = day_dir / f"{safe_name}.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    log.debug("Saved raw response to %s", out_path)


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------

def _parse_date(raw: str) -> Optional[date]:
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(raw.strip(), fmt).date()
        except ValueError:
            continue
    return None


def _to_numeric(value) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(str(value).replace(",", "").strip())
    except (ValueError, TypeError):
        return None


def _parse_records(raw_records: list[dict]) -> list[dict]:
    """Normalise raw API records into structured dicts."""
    parsed = []
    for rec in raw_records:
        try:
            reported_date = _parse_date(
                rec.get("arrival_date") or rec.get("Arrival_Date", "")
            )
            if reported_date is None:
                continue
            parsed.append({
                "mandi_name": (
                    rec.get("market") or rec.get("Market", "")
                ).strip(),
                "district_raw": (
                    rec.get("district") or rec.get("District", "")
                ).strip(),
                "commodity": (
                    rec.get("commodity") or rec.get("Commodity", "")
                ).strip(),
                "reported_date": reported_date,
                "min_price": _to_numeric(
                    rec.get("min_price") or rec.get("Min_x0020_Price")
                ),
                "max_price": _to_numeric(
                    rec.get("max_price") or rec.get("Max_x0020_Price")
                ),
                "modal_price": _to_numeric(
                    rec.get("modal_price") or rec.get("Modal_x0020_Price")
                ),
            })
        except Exception as exc:
            log.debug("Skipping malformed record %s: %s", rec, exc)
    return parsed


# ---------------------------------------------------------------------------
# Database upsert — ON CONFLICT pattern (RESEARCH.md Pattern 2)
# ---------------------------------------------------------------------------

_UPSERT_SQL = """
INSERT INTO agri_prices
    (lgd_code, commodity, mandi_name, reported_date,
     min_price, max_price, modal_price, fetched_at)
VALUES
    (%(lgd_code)s, %(commodity)s, %(mandi_name)s, %(reported_date)s,
     %(min_price)s, %(max_price)s, %(modal_price)s, NOW())
ON CONFLICT (lgd_code, commodity, mandi_name, reported_date)
DO UPDATE SET
    min_price   = EXCLUDED.min_price,
    max_price   = EXCLUDED.max_price,
    modal_price = EXCLUDED.modal_price,
    fetched_at  = EXCLUDED.fetched_at
"""


def _upsert_rows(conn, rows: list[dict]) -> None:
    """Upsert resolved rows into agri_prices table."""
    if not rows:
        return
    with conn.cursor() as cur:
        for row in rows:
            cur.execute(_UPSERT_SQL, row)
    conn.commit()


# ---------------------------------------------------------------------------
# Core fetch logic for one commodity
# ---------------------------------------------------------------------------

def _fetch_commodity_for_date(
    commodity: str,
    target_date: date,
    api_key: str,
    conn,
    lgd_lookup: dict,
    alias_lookup: dict,
    session: requests.Session,
) -> tuple[int, int, int]:
    """Fetch and upsert one commodity's prices for a single date.

    Returns (fetched, matched, unmatched) counts.
    """
    fetched = matched = unmatched = 0
    offset = 0
    date_str = target_date.strftime("%Y-%m-%d")

    while True:
        try:
            resp = _fetch_page(commodity, target_date, api_key, offset, session)
        except (requests.RequestException, RetryError) as exc:
            log.warning(
                "Failed to fetch %s for %s (offset=%d): %s",
                commodity, date_str, offset, exc,
            )
            break

        records = resp.get("records", [])
        if not records:
            break

        # Persist raw response before any parsing
        _save_raw_response(commodity, date_str, {"offset": offset, "response": resp})

        parsed = _parse_records(records)
        fetched += len(parsed)

        resolved_rows: list[dict] = []
        for rec in parsed:
            # Resolve district field first; fall back to mandi name
            lgd_code = resolve_lgd_code(
                raw_name=rec["district_raw"],
                lgd_lookup=lgd_lookup,
                alias_lookup=alias_lookup,
                threshold=85,
                source="agmarknet",
                context=f"{commodity}/{date_str}",
            )
            if lgd_code is None:
                lgd_code = resolve_lgd_code(
                    raw_name=rec["mandi_name"],
                    lgd_lookup=lgd_lookup,
                    alias_lookup=alias_lookup,
                    threshold=80,
                    source="agmarknet_mandi_fallback",
                    context=f"{commodity}/{date_str}",
                )

            if lgd_code is not None:
                resolved_rows.append({
                    "lgd_code": lgd_code,
                    "commodity": rec["commodity"],
                    "mandi_name": rec["mandi_name"],
                    "reported_date": rec["reported_date"],
                    "min_price": rec["min_price"],
                    "max_price": rec["max_price"],
                    "modal_price": rec["modal_price"],
                })
                matched += 1
            else:
                unmatched += 1

        _upsert_rows(conn, resolved_rows)

        total_returned = resp.get("total", len(records))
        offset += API_PAGE_LIMIT
        if offset >= total_returned:
            break

        time.sleep(API_SLEEP_SECONDS)

    return fetched, matched, unmatched


# ---------------------------------------------------------------------------
# Celery task
# ---------------------------------------------------------------------------

@app.task(bind=True, max_retries=3, name="ingestion.tasks.agri_prices.fetch_agmarknet_prices")
def fetch_agmarknet_prices(self, target_date_str: Optional[str] = None) -> dict:
    """Daily Celery task: fetch Agmarknet mandi prices for yesterday.

    Parameters
    ----------
    target_date_str : str, optional
        Date in YYYY-MM-DD format. Defaults to yesterday (the most recent
        complete trading day; today's data is typically not yet published).

    Returns
    -------
    dict
        Summary with keys: date, total_fetched, total_matched, total_unmatched,
        commodities_with_data.
    """
    if target_date_str:
        target_date = datetime.strptime(target_date_str, "%Y-%m-%d").date()
    else:
        # Yesterday — Agmarknet data from the previous day is typically
        # available by 06:00 IST (when this task fires).
        target_date = date.today() - timedelta(days=1)

    api_key = os.environ.get("DATA_GOV_API_KEY")
    if not api_key:
        log.error(
            "DATA_GOV_API_KEY not set. Task cannot fetch Agmarknet data."
        )
        # Retry — the key may be missing due to environment provisioning lag.
        raise self.retry(
            exc=EnvironmentError("DATA_GOV_API_KEY not set"),
            countdown=60,
        )

    log.info("fetch_agmarknet_prices: target_date=%s", target_date)

    total_fetched = 0
    total_matched = 0
    total_unmatched = 0
    commodities_with_data: list[str] = []

    pool = get_pool(min_size=1, max_size=3)

    try:
        with pool:
            with pool.connection() as conn:
                lgd_lookup = load_lgd_lookup(conn)
                alias_lookup = load_alias_lookup(conn)
                log.info(
                    "Loaded %d LGD districts, %d aliases",
                    len(lgd_lookup), len(alias_lookup),
                )

                session = requests.Session()

                for commodity in COMMODITIES:
                    try:
                        fetched, matched, unmatched = _fetch_commodity_for_date(
                            commodity=commodity,
                            target_date=target_date,
                            api_key=api_key,
                            conn=conn,
                            lgd_lookup=lgd_lookup,
                            alias_lookup=alias_lookup,
                            session=session,
                        )
                        total_fetched += fetched
                        total_matched += matched
                        total_unmatched += unmatched
                        if fetched > 0:
                            commodities_with_data.append(commodity)
                    except Exception as exc:
                        log.warning("Error fetching %s: %s", commodity, exc)
                        # Continue with next commodity — don't abort entire task
                        continue

    except Exception as exc:
        log.error("Task failed: %s", exc, exc_info=True)
        # Celery retry with exponential backoff
        raise self.retry(exc=exc, countdown=min(60 * (2 ** self.request.retries), 3600))

    summary = {
        "date": target_date.isoformat(),
        "total_fetched": total_fetched,
        "total_matched": total_matched,
        "total_unmatched": total_unmatched,
        "commodities_with_data": commodities_with_data,
    }

    match_pct = (total_matched / total_fetched * 100) if total_fetched else 0
    log.info(
        "fetch_agmarknet_prices complete: date=%s fetched=%d matched=%d "
        "(%.1f%%) unmatched=%d commodities=%d",
        target_date,
        total_fetched,
        total_matched,
        match_pct,
        total_unmatched,
        len(commodities_with_data),
    )

    return summary
