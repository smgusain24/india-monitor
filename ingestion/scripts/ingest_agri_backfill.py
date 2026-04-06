"""Agmarknet historical price backfill script.

Fetches 2-3 years of historical mandi price data from data.gov.in API
(AGRI-01 requirement) and inserts into the agri_prices table.

Data source:
    Primary: data.gov.in "Current Daily Price of Various Commodities"
             https://data.gov.in/catalog/current-daily-price-various-commodities-various-markets-mandi
             API key via DATA_GOV_API_KEY env var.
    Fallback: Direct Agmarknet portal scraping (ASP.NET WebForms) — only
              used if data.gov.in API returns insufficient historical coverage.

Rate limiting (Pitfall 3):
    Public API keys are limited to 10 commodities/request.
    Registered keys have higher limits but the safe approach is to batch
    in groups of 10 with time.sleep(1) between requests.

Usage:
    python -m ingestion.scripts.ingest_agri_backfill
    python -m ingestion.scripts.ingest_agri_backfill --start-date 2022-01-01 --end-date 2024-12-31
    python -m ingestion.scripts.ingest_agri_backfill --commodity "Onion"
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

import requests
from dotenv import load_dotenv
from tqdm import tqdm

from ingestion.lib.db import get_connection
from ingestion.lib.lgd_resolver import (
    batch_resolve,
    load_alias_lookup,
    load_lgd_lookup,
    resolve_lgd_code,
)

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Commodity list — top 20-30 Indian staple commodities (CONTEXT.md)
# Names match data.gov.in API commodity field values where possible.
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

# Batch size respects public API key limit of 10 commodities per request.
COMMODITY_BATCH_SIZE = 10

# data.gov.in Agmarknet API endpoint
DATA_GOV_API_URL = "https://api.data.gov.in/resource/9ef84268-d588-465a-a308-a864a43d0070"

# Local filesystem path for raw API responses (S3 migration note below).
# Per RESEARCH.md Open Question 5: default to local filesystem during Phase 1.
# When Phase 6 infrastructure is finalised, migrate to S3/R2:
#   bucket = "india-pulse-raw"
#   key    = f"agmarknet/{date_str}/{commodity}.json"
RAW_DATA_DIR = Path(__file__).parent.parent / "data" / "raw" / "agmarknet"

# API rate limit sleep between batches (seconds)
API_SLEEP_SECONDS = 1


# ---------------------------------------------------------------------------
# API helpers
# ---------------------------------------------------------------------------

def _build_api_params(
    commodity: str,
    from_date: date,
    to_date: date,
    api_key: str,
    offset: int = 0,
    limit: int = 500,
) -> dict:
    """Build query parameters for the data.gov.in Agmarknet API."""
    return {
        "api-key": api_key,
        "format": "json",
        "filters[commodity]": commodity,
        "filters[arrival_date][from]": from_date.strftime("%d/%m/%Y"),
        "filters[arrival_date][to]": to_date.strftime("%d/%m/%Y"),
        "offset": offset,
        "limit": limit,
    }


def _fetch_commodity_page(
    commodity: str,
    from_date: date,
    to_date: date,
    api_key: str,
    offset: int = 0,
    limit: int = 500,
    session: Optional[requests.Session] = None,
) -> dict:
    """Fetch one page of results from data.gov.in Agmarknet API.

    Returns the parsed JSON response dict.
    Raises requests.HTTPError on non-2xx responses.
    """
    params = _build_api_params(commodity, from_date, to_date, api_key, offset, limit)
    http = session or requests
    resp = http.get(DATA_GOV_API_URL, params=params, timeout=30)
    resp.raise_for_status()
    return resp.json()


def _save_raw_response(commodity: str, date_str: str, data: dict) -> None:
    """Persist raw API JSON response to local filesystem.

    Files are saved as:
        ingestion/data/raw/agmarknet/{YYYY-MM-DD}/{commodity}.json

    Per RESEARCH.md Open Question 5: local filesystem for Phase 1.
    Add S3 migration path here when object storage is provisioned.
    """
    day_dir = RAW_DATA_DIR / date_str
    day_dir.mkdir(parents=True, exist_ok=True)
    # Sanitise commodity name for use as filename
    safe_name = commodity.replace("/", "_").replace(" ", "_").replace("(", "").replace(")", "")
    out_path = day_dir / f"{safe_name}.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def _parse_records(api_records: list[dict]) -> list[dict]:
    """Normalise raw API records into a list of row dicts.

    Expected API fields (field names vary slightly by dataset version):
        state, district, market (mandi), commodity,
        variety, grade, min_price, max_price, modal_price, arrival_date.

    Returns a list of dicts with keys:
        mandi_name, district_raw, state_name, commodity,
        reported_date, min_price, max_price, modal_price
    """
    parsed: list[dict] = []
    for rec in api_records:
        try:
            reported_date = _parse_date(rec.get("arrival_date") or rec.get("Arrival_Date", ""))
            if reported_date is None:
                continue
            parsed.append({
                "mandi_name": (rec.get("market") or rec.get("Market", "")).strip(),
                "district_raw": (rec.get("district") or rec.get("District", "")).strip(),
                "state_name": (rec.get("state") or rec.get("State", "")).strip(),
                "commodity": (rec.get("commodity") or rec.get("Commodity", "")).strip(),
                "reported_date": reported_date,
                "min_price": _to_numeric(rec.get("min_price") or rec.get("Min_x0020_Price")),
                "max_price": _to_numeric(rec.get("max_price") or rec.get("Max_x0020_Price")),
                "modal_price": _to_numeric(rec.get("modal_price") or rec.get("Modal_x0020_Price")),
            })
        except Exception as exc:
            log.debug("Skipping malformed record %s: %s", rec, exc)
    return parsed


def _parse_date(raw: str) -> Optional[date]:
    """Parse date strings from data.gov.in — typically DD/MM/YYYY."""
    if not raw:
        return None
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(raw.strip(), fmt).date()
        except ValueError:
            continue
    log.debug("Cannot parse date: %r", raw)
    return None


def _to_numeric(value) -> Optional[float]:
    """Convert price string/number to float, returning None on failure."""
    if value is None or value == "":
        return None
    try:
        return float(str(value).replace(",", "").strip())
    except (ValueError, TypeError):
        return None


# ---------------------------------------------------------------------------
# Database upsert — Pattern 2 from RESEARCH.md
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


def _upsert_rows(conn, rows: list[dict]) -> int:
    """Upsert a list of parsed+resolved rows into agri_prices.

    Returns the number of rows processed.
    """
    if not rows:
        return 0
    with conn.cursor() as cur:
        for row in rows:
            cur.execute(_UPSERT_SQL, row)
    conn.commit()
    return len(rows)


# ---------------------------------------------------------------------------
# Core backfill logic
# ---------------------------------------------------------------------------

def backfill_commodity(
    commodity: str,
    from_date: date,
    to_date: date,
    api_key: str,
    conn,
    lgd_lookup: dict,
    alias_lookup: dict,
    session: requests.Session,
) -> tuple[int, int, int]:
    """Fetch and upsert all records for one commodity in the date range.

    Returns (total_fetched, total_matched, total_unmatched).
    """
    total_fetched = 0
    total_matched = 0
    total_unmatched = 0
    offset = 0
    limit = 500
    date_str = from_date.strftime("%Y-%m-%d")

    while True:
        try:
            resp = _fetch_commodity_page(
                commodity, from_date, to_date, api_key,
                offset=offset, limit=limit, session=session,
            )
        except requests.HTTPError as exc:
            log.warning("HTTP error fetching %s (offset=%d): %s", commodity, offset, exc)
            break
        except requests.RequestException as exc:
            log.warning("Request failed for %s (offset=%d): %s", commodity, offset, exc)
            break

        records = resp.get("records", [])
        if not records:
            break

        # Save raw response to local filesystem
        page_data = {"commodity": commodity, "offset": offset, "response": resp}
        _save_raw_response(commodity, date_str, page_data)

        parsed = _parse_records(records)
        total_fetched += len(parsed)

        # Resolve mandi district names to LGD codes
        resolved_rows: list[dict] = []
        for rec in parsed:
            # Mandis are named by their location (city/town); the district
            # field is the closest administrative unit — resolve that first.
            lgd_code = resolve_lgd_code(
                raw_name=rec["district_raw"],
                lgd_lookup=lgd_lookup,
                alias_lookup=alias_lookup,
                threshold=85,
                source="agmarknet",
                context=f"{commodity}/{rec['reported_date']}",
            )
            if lgd_code is None:
                # Fallback: try mandi_name as district indicator
                lgd_code = resolve_lgd_code(
                    raw_name=rec["mandi_name"],
                    lgd_lookup=lgd_lookup,
                    alias_lookup=alias_lookup,
                    threshold=80,
                    source="agmarknet_mandi_fallback",
                    context=f"{commodity}/{rec['reported_date']}",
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
                total_matched += 1
            else:
                total_unmatched += 1

        _upsert_rows(conn, resolved_rows)

        total_returned = resp.get("total", len(records))
        offset += limit
        if offset >= total_returned:
            break

        # Rate limiting — respect API limits
        time.sleep(API_SLEEP_SECONDS)

    return total_fetched, total_matched, total_unmatched


def run_backfill(
    from_date: date,
    to_date: date,
    api_key: str,
    commodities: Optional[list[str]] = None,
) -> None:
    """Run the full historical Agmarknet backfill.

    Iterates over all commodities in batches of COMMODITY_BATCH_SIZE,
    sleeping between batches to respect API rate limits.
    """
    commodities = commodities or COMMODITIES
    log.info(
        "Starting Agmarknet backfill: %s → %s, %d commodities",
        from_date, to_date, len(commodities),
    )

    total_fetched = 0
    total_matched = 0
    total_unmatched = 0
    commodities_covered: set[str] = set()

    with get_connection() as conn:
        lgd_lookup = load_lgd_lookup(conn)
        alias_lookup = load_alias_lookup(conn)
        log.info("Loaded %d LGD districts, %d aliases", len(lgd_lookup), len(alias_lookup))

        session = requests.Session()

        # Process commodities in batches to respect API rate limits
        batches = [
            commodities[i:i + COMMODITY_BATCH_SIZE]
            for i in range(0, len(commodities), COMMODITY_BATCH_SIZE)
        ]

        for batch_idx, batch in enumerate(batches):
            log.info(
                "Processing batch %d/%d: %s",
                batch_idx + 1, len(batches), ", ".join(batch),
            )

            for commodity in tqdm(batch, desc=f"Batch {batch_idx + 1}", unit="commodity"):
                fetched, matched, unmatched = backfill_commodity(
                    commodity=commodity,
                    from_date=from_date,
                    to_date=to_date,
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
                    commodities_covered.add(commodity)

            # Sleep between batches — not within the last batch
            if batch_idx < len(batches) - 1:
                log.debug("Sleeping %ds between batches", API_SLEEP_SECONDS)
                time.sleep(API_SLEEP_SECONDS)

    # Summary
    match_pct = (total_matched / total_fetched * 100) if total_fetched else 0
    print("\n" + "=" * 60)
    print("Agmarknet Backfill Summary")
    print("=" * 60)
    print(f"Date range:         {from_date} → {to_date}")
    print(f"Total records:      {total_fetched:,}")
    print(f"LGD-matched:        {total_matched:,} ({match_pct:.1f}%)")
    print(f"Unmatched (logged): {total_unmatched:,}")
    print(f"Commodities with data: {len(commodities_covered)}/{len(commodities)}")
    print(f"  Covered: {', '.join(sorted(commodities_covered))}")
    print("=" * 60)


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Agmarknet historical price backfill via data.gov.in API",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    default_end = date.today()
    default_start = date(default_end.year - 2, default_end.month, default_end.day)
    parser.add_argument(
        "--start-date",
        default=default_start.strftime("%Y-%m-%d"),
        help=f"Start date in YYYY-MM-DD format (default: {default_start})",
    )
    parser.add_argument(
        "--end-date",
        default=default_end.strftime("%Y-%m-%d"),
        help=f"End date in YYYY-MM-DD format (default: {default_end})",
    )
    parser.add_argument(
        "--commodity",
        nargs="+",
        metavar="NAME",
        help="Restrict backfill to specific commodities (default: all in COMMODITIES list)",
    )
    return parser.parse_args()


def main() -> None:
    args = _parse_args()

    api_key = os.environ.get("DATA_GOV_API_KEY")
    if not api_key:
        log.error(
            "DATA_GOV_API_KEY environment variable is not set.\n"
            "Register at https://data.gov.in/user/register to get an API key."
        )
        sys.exit(1)

    try:
        from_date = datetime.strptime(args.start_date, "%Y-%m-%d").date()
        to_date = datetime.strptime(args.end_date, "%Y-%m-%d").date()
    except ValueError as exc:
        log.error("Invalid date format: %s", exc)
        sys.exit(1)

    if from_date >= to_date:
        log.error("--start-date must be before --end-date")
        sys.exit(1)

    commodities = args.commodity if args.commodity else None
    run_backfill(from_date=from_date, to_date=to_date, api_key=api_key, commodities=commodities)


if __name__ == "__main__":
    main()
