"""Crop production data ingestion script (AGRI-03).

Ingests state-level annual crop production data into the crop_production table.

Data source:
    data.gov.in crop production datasets at state level.
    Typical download: CSV/Excel covering multiple years.
    Place downloaded files in: ingestion/data/raw/crop_production/

    Example datasets on data.gov.in:
    - "Crop Production Statistics Information System (CPSIS)"
    - "Area, Production and Yield of Principal Crops in India"

    Expected CSV columns (names vary by source — handled via column mapping):
        State_Name, Crop, Season, Year, Area, Production

No district-level resolution needed — this is state-level data per CONTEXT.md.
State names are mapped to state_lgd_codes via the lgd_districts table.

Usage:
    python -m ingestion.scripts.ingest_crop_production
    python -m ingestion.scripts.ingest_crop_production --file data/raw/crop_production/cpsis.csv
    python -m ingestion.scripts.ingest_crop_production --download
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path
from typing import Optional

import pandas as pd
from dotenv import load_dotenv

from ingestion.lib.db import get_connection

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# File paths
# ---------------------------------------------------------------------------

RAW_DATA_DIR = Path(__file__).parent.parent / "data" / "raw" / "crop_production"

# Common column name variants across data.gov.in crop datasets.
# The parser tries each candidate and uses the first match found.
COLUMN_ALIASES: dict[str, list[str]] = {
    "state_name":   ["State_Name", "state_name", "State", "state", "STATE"],
    "crop":         ["Crop", "crop", "Crop_Name", "crop_name", "CROP"],
    "season":       ["Season", "season", "Crop_Season", "SEASON"],
    "year":         ["Year", "year", "Crop_Year", "crop_year", "YEAR"],
    "area":         ["Area", "area", "Area_In_Hectare", "AREA (000 Ha)", "AREA"],
    "production":   ["Production", "production", "Production_In_Tonnes",
                     "PRODUCTION (000 Tonnes)", "PRODUCTION"],
}


# ---------------------------------------------------------------------------
# State name → state_lgd_code mapping
# ---------------------------------------------------------------------------

def load_state_lgd_lookup(conn) -> dict[str, int]:
    """Load distinct state_lgd_code values from lgd_districts.

    Returns a dict keyed by lowercase state_name for fast lookup.
    """
    with conn.cursor() as cur:
        cur.execute(
            "SELECT DISTINCT state_lgd_code, state_name FROM lgd_districts"
        )
        rows = cur.fetchall()

    lookup: dict[str, int] = {}
    for state_lgd_code, state_name in rows:
        lookup[state_name.strip().lower()] = state_lgd_code
    return lookup


def resolve_state_lgd_code(
    raw_state: str,
    state_lookup: dict[str, int],
) -> Optional[int]:
    """Resolve a raw state name to a state_lgd_code.

    Uses exact (case-insensitive) match against state names loaded from
    lgd_districts.  Handles common known aliases inline.

    Returns None if unresolvable — caller must skip the row.
    """
    if not raw_state or not raw_state.strip():
        return None

    key = raw_state.strip().lower()

    # Direct match
    if key in state_lookup:
        return state_lookup[key]

    # Common historical / alternate names
    STATE_NAME_ALIASES: dict[str, str] = {
        "orissa":                "odisha",
        "uttaranchal":           "uttarakhand",
        "pondicherry":           "puducherry",
        "jammu & kashmir":       "jammu and kashmir",
        "jammu and kashmir":     "jammu and kashmir",
        "j&k":                   "jammu and kashmir",
        "a & n islands":         "andaman and nicobar islands",
        "andaman & nicobar":     "andaman and nicobar islands",
        "d & n haveli":          "dadra and nagar haveli and daman and diu",
        "daman & diu":           "dadra and nagar haveli and daman and diu",
        "dadra & nagar haveli":  "dadra and nagar haveli and daman and diu",
        "chhatisgarh":           "chhattisgarh",
        "telangana":             "telangana",
    }

    normalised = STATE_NAME_ALIASES.get(key, key)
    if normalised in state_lookup:
        return state_lookup[normalised]

    # Partial match — state name appears as prefix/suffix of lookup key
    for lookup_key, lgd_code in state_lookup.items():
        if normalised in lookup_key or lookup_key in normalised:
            return lgd_code

    log.warning("Cannot resolve state name to LGD: %r", raw_state)
    return None


# ---------------------------------------------------------------------------
# Column normalisation
# ---------------------------------------------------------------------------

def _normalise_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Rename columns to canonical names using COLUMN_ALIASES."""
    rename_map: dict[str, str] = {}
    existing = set(df.columns.tolist())
    for canonical, candidates in COLUMN_ALIASES.items():
        for candidate in candidates:
            if candidate in existing:
                rename_map[candidate] = canonical
                break
    return df.rename(columns=rename_map)


def _parse_year(raw_year) -> Optional[int]:
    """Parse year from strings like '2020-21', '2020', 2020."""
    if raw_year is None or pd.isna(raw_year):
        return None
    year_str = str(raw_year).strip()
    # Handle "2020-21" → 2020
    if "-" in year_str:
        try:
            return int(year_str.split("-")[0])
        except ValueError:
            pass
    try:
        return int(float(year_str))
    except (ValueError, TypeError):
        return None


def _to_float(value) -> Optional[float]:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    try:
        return float(str(value).replace(",", "").strip())
    except (ValueError, TypeError):
        return None


# ---------------------------------------------------------------------------
# Database upsert
# ---------------------------------------------------------------------------

_UPSERT_SQL = """
INSERT INTO crop_production
    (state_lgd_code, crop, season, year,
     area_hectares, production_tonnes, yield_per_hectare)
VALUES
    (%(state_lgd_code)s, %(crop)s, %(season)s, %(year)s,
     %(area_hectares)s, %(production_tonnes)s, %(yield_per_hectare)s)
ON CONFLICT (state_lgd_code, crop, season, year)
DO UPDATE SET
    area_hectares     = EXCLUDED.area_hectares,
    production_tonnes = EXCLUDED.production_tonnes,
    yield_per_hectare = EXCLUDED.yield_per_hectare
"""


def _upsert_batch(conn, rows: list[dict]) -> int:
    """Upsert a list of resolved rows. Returns number of rows processed."""
    if not rows:
        return 0
    with conn.cursor() as cur:
        for row in rows:
            cur.execute(_UPSERT_SQL, row)
    conn.commit()
    return len(rows)


# ---------------------------------------------------------------------------
# Core ingestion logic
# ---------------------------------------------------------------------------

def ingest_file(file_path: Path, conn) -> dict:
    """Parse and ingest one CSV/Excel crop production file.

    Returns a summary dict with keys:
        rows_read, rows_inserted, rows_skipped,
        states_covered, crops_covered, year_range.
    """
    log.info("Reading file: %s", file_path)

    if file_path.suffix.lower() in (".xls", ".xlsx"):
        df = pd.read_excel(file_path)
    else:
        # Try UTF-8 first; fall back to latin-1 for older GOI files
        try:
            df = pd.read_csv(file_path, encoding="utf-8")
        except UnicodeDecodeError:
            df = pd.read_csv(file_path, encoding="latin-1")

    log.info("Raw shape: %d rows × %d columns", len(df), len(df.columns))
    df = _normalise_columns(df)

    required = {"state_name", "crop", "year"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(
            f"File {file_path.name} missing required columns after normalisation: {missing}. "
            f"Available columns: {list(df.columns)}"
        )

    state_lookup = load_state_lgd_lookup(conn)
    log.info("Loaded %d states from lgd_districts", len(state_lookup))

    rows_read = len(df)
    rows_inserted = 0
    rows_skipped = 0
    states_seen: set[str] = set()
    crops_seen: set[str] = set()
    years_seen: set[int] = set()

    batch: list[dict] = []
    BATCH_SIZE = 500

    for _, row in df.iterrows():
        raw_state = str(row.get("state_name", "")).strip()
        raw_crop = str(row.get("crop", "")).strip()
        raw_season = str(row.get("season", "whole year")).strip()
        raw_year = row.get("year")

        # Resolve state to LGD code
        state_lgd_code = resolve_state_lgd_code(raw_state, state_lookup)
        if state_lgd_code is None:
            rows_skipped += 1
            continue

        year = _parse_year(raw_year)
        if year is None or not (1950 <= year <= 2030):
            log.debug("Skipping row with invalid year: %r", raw_year)
            rows_skipped += 1
            continue

        area = _to_float(row.get("area"))
        production = _to_float(row.get("production"))

        # Compute yield — area is in hectares, production in tonnes
        yield_per_hectare: Optional[float] = None
        if area and production and area > 0:
            yield_per_hectare = round(production / area, 4)

        batch.append({
            "state_lgd_code": state_lgd_code,
            "crop": raw_crop,
            "season": raw_season.lower(),
            "year": year,
            "area_hectares": area,
            "production_tonnes": production,
            "yield_per_hectare": yield_per_hectare,
        })

        states_seen.add(raw_state)
        crops_seen.add(raw_crop)
        if year:
            years_seen.add(year)

        if len(batch) >= BATCH_SIZE:
            rows_inserted += _upsert_batch(conn, batch)
            batch = []

    if batch:
        rows_inserted += _upsert_batch(conn, batch)

    year_range = (
        f"{min(years_seen)}–{max(years_seen)}" if years_seen else "unknown"
    )

    return {
        "rows_read": rows_read,
        "rows_inserted": rows_inserted,
        "rows_skipped": rows_skipped,
        "states_covered": sorted(states_seen),
        "crops_covered": sorted(crops_seen),
        "year_range": year_range,
    }


def run_ingestion(files: Optional[list[Path]] = None) -> None:
    """Run crop production ingestion for the given files (or all in RAW_DATA_DIR)."""
    if files is None:
        if not RAW_DATA_DIR.exists():
            log.error(
                "Raw data directory does not exist: %s\n"
                "Download crop production CSV files from data.gov.in and place them there,\n"
                "or use --file to specify a file path directly.",
                RAW_DATA_DIR,
            )
            sys.exit(1)
        files = sorted(
            f for f in RAW_DATA_DIR.iterdir()
            if f.suffix.lower() in (".csv", ".xls", ".xlsx")
        )

    if not files:
        log.error("No CSV/Excel files found to ingest.")
        sys.exit(1)

    log.info("Found %d file(s) to ingest", len(files))

    total_inserted = 0
    all_states: set[str] = set()
    all_crops: set[str] = set()
    all_years: set[str] = set()

    with get_connection() as conn:
        for file_path in files:
            try:
                summary = ingest_file(Path(file_path), conn)
                total_inserted += summary["rows_inserted"]
                all_states.update(summary["states_covered"])
                all_crops.update(summary["crops_covered"])
                all_years.add(summary["year_range"])
                log.info(
                    "Ingested %s: %d rows (skipped %d)",
                    file_path.name,
                    summary["rows_inserted"],
                    summary["rows_skipped"],
                )
            except Exception as exc:
                log.error("Failed to ingest %s: %s", file_path, exc, exc_info=True)
                continue

    print("\n" + "=" * 60)
    print("Crop Production Ingestion Summary")
    print("=" * 60)
    print(f"Total rows inserted/updated: {total_inserted:,}")
    print(f"States covered: {len(all_states)}")
    if all_states:
        print(f"  {', '.join(sorted(all_states))}")
    print(f"Crops covered: {len(all_crops)}")
    if all_crops:
        print(f"  {', '.join(sorted(all_crops))}")
    print(f"Year ranges: {', '.join(sorted(all_years))}")
    print("=" * 60)


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Ingest state-level annual crop production data into crop_production table",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--file",
        nargs="+",
        metavar="PATH",
        help=(
            "Path(s) to CSV/Excel file(s). "
            f"Default: all files in {RAW_DATA_DIR}"
        ),
    )
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    files = [Path(f) for f in args.file] if args.file else None

    if files:
        for f in files:
            if not f.exists():
                log.error("File not found: %s", f)
                sys.exit(1)

    run_ingestion(files=files)


if __name__ == "__main__":
    main()
