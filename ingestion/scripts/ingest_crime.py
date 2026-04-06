"""NCRB district-level crime data ingestion (2015-2023).

Data sources:
    Primary:  data.gov.in catalog — "district-wise IPC crimes" CSVs
    Fallback: ncrb.gov.in "Crime in India" annual PDF reports via tabula-py /
              camelot-py (lattice → stream mode cascade).  If extracted text is
              empty the year is flagged as data_quality='partial' (possible
              scanned image PDF) and an OCR warning is emitted — the full OCR
              pipeline (pytesseract + pdf2image) is NOT implemented here.

Per-capita normalisation:
    rate_per_100k = (crime_count / population) * 100_000
    Population is queried from the ``demographics`` table for each lgd_code
    using Census 2011 figures (source='census_2011', indicator_name='population').
    If population is NULL (district added after 2011) rate_per_100k is NULL and
    data_quality is downgraded to 'partial'.

Data quality metadata (CRIM-02):
    'complete'  — district has data for this year and category
    'missing'   — district appears in lgd_districts but NOT in NCRB data for
                  this year (zero-submission flag — never silently omitted)
    'partial'   — data present but per-capita rate could not be computed
    'disputed'  — known reporting quality issue for this district/year

Zero-submission districts:
    After processing each year, every lgd_code in lgd_districts that is absent
    from the parsed NCRB data is inserted with crime_count=0 and
    data_quality='missing'.

Usage:
    python -m ingestion.scripts.ingest_crime [--years 2015 2016 2017]
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import tempfile
from pathlib import Path
from typing import Optional

import pandas as pd
import requests
from tqdm import tqdm

from ingestion.lib.db import get_connection
from ingestion.lib.lgd_resolver import (
    batch_resolve,
    load_alias_lookup,
    load_lgd_lookup,
    resolve_lgd_code,
)
from ingestion.lib.unmatched_log import log_unmatched

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

YEARS = list(range(2015, 2024))  # 2015 … 2023 inclusive

# data.gov.in resource IDs for district-wise IPC crime CSVs.
# These are the known resource IDs — update if data.gov.in refreshes them.
# If a year is absent from this dict the script falls back to PDF extraction.
DATA_GOV_IN_CSV_URLS: dict[int, str] = {
    # Example: "https://data.gov.in/resource/<uuid>/download"
    # Populated with known catalog URLs; years not listed → PDF fallback.
    # (Actual UUIDs must be validated against the live data.gov.in catalog.)
    2015: "https://data.gov.in/resource/district-wise-crimes-ipc-2015/download",
    2016: "https://data.gov.in/resource/district-wise-crimes-ipc-2016/download",
    2017: "https://data.gov.in/resource/district-wise-crimes-ipc-2017/download",
    2018: "https://data.gov.in/resource/district-wise-crimes-ipc-2018/download",
    2019: "https://data.gov.in/resource/district-wise-crimes-ipc-2019/download",
    2020: "https://data.gov.in/resource/district-wise-crimes-ipc-2020/download",
    2021: "https://data.gov.in/resource/district-wise-crimes-ipc-2021/download",
    2022: "https://data.gov.in/resource/district-wise-crimes-ipc-2022/download",
    2023: "https://data.gov.in/resource/district-wise-crimes-ipc-2023/download",
}

# ncrb.gov.in PDF URLs for fallback
NCRB_PDF_URLS: dict[int, str] = {
    2015: "https://ncrb.gov.in/sites/default/files/crime_in_india_table_additional_table_chapter_contents/CII-2015-Tables.pdf",
    2016: "https://ncrb.gov.in/sites/default/files/crime_in_india_table_additional_table_chapter_contents/CII-2016-Tables.pdf",
    2017: "https://ncrb.gov.in/sites/default/files/crime_in_india_table_additional_table_chapter_contents/CII-2017-Tables.pdf",
    2018: "https://ncrb.gov.in/sites/default/files/crime_in_india_table_additional_table_chapter_contents/Crime-in-India-2018.pdf",
    2019: "https://ncrb.gov.in/sites/default/files/crime_in_india_table_additional_table_chapter_contents/CII-2019-Full-Report.pdf",
    2020: "https://ncrb.gov.in/sites/default/files/crime_in_india_table_additional_table_chapter_contents/CII-2020.pdf",
    2021: "https://ncrb.gov.in/sites/default/files/crime_in_india_table_additional_table_chapter_contents/CII-2021.pdf",
    2022: "https://ncrb.gov.in/sites/default/files/crime_in_india_table_additional_table_chapter_contents/CII-2022.pdf",
    2023: "https://ncrb.gov.in/sites/default/files/crime_in_india_table_additional_table_chapter_contents/CII-2023.pdf",
}

# Local raw data directory (checked before download)
RAW_DIR = Path("ingestion/data/raw/ncrb")

# ---------------------------------------------------------------------------
# Year-specific column mappings
# NCRB changes column names across annual reports.
# Each entry maps the year's column name → standard field name.
# ---------------------------------------------------------------------------

# Standard crime categories we track
CRIME_CATEGORIES = [
    "murder",
    "robbery",
    "theft",
    "kidnapping_abduction",
    "riots",
    "dowry_deaths",
    "crimes_against_women",
    "cybercrimes",  # available from 2017 onwards
]

# Per-year column name mappings: {year: {raw_col_name: standard_name}}
# Keys are lowercase strip()ped versions of the column names as they appear
# in the source data.  Standard names must be in CRIME_CATEGORIES or be
# one of the special keys: 'district', 'state'.
YEAR_MAPPINGS: dict[int, dict[str, str]] = {
    2015: {
        "district": "district",
        "state": "state",
        "murder": "murder",
        "robbery": "robbery",
        "theft": "theft",
        "kidnapping & abduction": "kidnapping_abduction",
        "kidnapping and abduction": "kidnapping_abduction",
        "riots": "riots",
        "dowry deaths": "dowry_deaths",
        "total crimes against women": "crimes_against_women",
        "crime against women": "crimes_against_women",
    },
    2016: {
        "district": "district",
        "dist name": "district",
        "state": "state",
        "murder": "murder",
        "robbery": "robbery",
        "theft": "theft",
        "kidnapping & abduction": "kidnapping_abduction",
        "kidnapping and abduction": "kidnapping_abduction",
        "riots": "riots",
        "dowry deaths": "dowry_deaths",
        "total crimes against women": "crimes_against_women",
        "crime against women": "crimes_against_women",
    },
    2017: {
        "district": "district",
        "district name": "district",
        "dist name": "district",
        "state": "state",
        "state name": "state",
        "murder": "murder",
        "robbery": "robbery",
        "theft": "theft",
        "kidnapping & abduction": "kidnapping_abduction",
        "kidnapping and abduction": "kidnapping_abduction",
        "riots": "riots",
        "dowry deaths": "dowry_deaths",
        "total crimes against women": "crimes_against_women",
        "crime against women": "crimes_against_women",
        "cyber crimes": "cybercrimes",
        "cybercrime": "cybercrimes",
        "total cyber crimes": "cybercrimes",
    },
    2018: {
        "district": "district",
        "district name": "district",
        "dist name": "district",
        "state": "state",
        "state name": "state",
        "murder": "murder",
        "robbery": "robbery",
        "theft": "theft",
        "kidnapping & abduction": "kidnapping_abduction",
        "kidnapping and abduction": "kidnapping_abduction",
        "riots": "riots",
        "dowry deaths": "dowry_deaths",
        "total crimes against women": "crimes_against_women",
        "cyber crimes": "cybercrimes",
        "cybercrime": "cybercrimes",
        "total cyber crimes": "cybercrimes",
    },
    2019: {
        "district": "district",
        "district name": "district",
        "dist name": "district",
        "state": "state",
        "state name": "state",
        "murder": "murder",
        "robbery": "robbery",
        "theft": "theft",
        "kidnapping & abduction": "kidnapping_abduction",
        "kidnapping and abduction": "kidnapping_abduction",
        "riots": "riots",
        "dowry deaths": "dowry_deaths",
        "total crimes against women": "crimes_against_women",
        "cyber crimes": "cybercrimes",
        "cybercrime": "cybercrimes",
        "total cyber crimes": "cybercrimes",
    },
    2020: {
        "district": "district",
        "district name": "district",
        "dist name": "district",
        "state": "state",
        "state name": "state",
        "murder": "murder",
        "robbery": "robbery",
        "theft": "theft",
        "kidnapping & abduction": "kidnapping_abduction",
        "kidnapping and abduction": "kidnapping_abduction",
        "riots": "riots",
        "dowry deaths": "dowry_deaths",
        "total crimes against women": "crimes_against_women",
        "cyber crimes": "cybercrimes",
        "cybercrime": "cybercrimes",
        "total cyber crimes": "cybercrimes",
    },
    2021: {
        "district": "district",
        "district name": "district",
        "dist name": "district",
        "state": "state",
        "state name": "state",
        "murder": "murder",
        "robbery": "robbery",
        "theft": "theft",
        "kidnapping & abduction": "kidnapping_abduction",
        "kidnapping and abduction": "kidnapping_abduction",
        "riots": "riots",
        "dowry deaths": "dowry_deaths",
        "total crimes against women": "crimes_against_women",
        "cyber crimes": "cybercrimes",
        "cybercrime": "cybercrimes",
        "total cyber crimes": "cybercrimes",
    },
    2022: {
        "district": "district",
        "district name": "district",
        "dist name": "district",
        "state": "state",
        "state name": "state",
        "murder": "murder",
        "robbery": "robbery",
        "theft": "theft",
        "kidnapping & abduction": "kidnapping_abduction",
        "kidnapping and abduction": "kidnapping_abduction",
        "riots": "riots",
        "dowry deaths": "dowry_deaths",
        "total crimes against women": "crimes_against_women",
        "cyber crimes": "cybercrimes",
        "cybercrime": "cybercrimes",
        "total cyber crimes": "cybercrimes",
    },
    2023: {
        "district": "district",
        "district name": "district",
        "dist name": "district",
        "state": "state",
        "state name": "state",
        "murder": "murder",
        "robbery": "robbery",
        "theft": "theft",
        "kidnapping & abduction": "kidnapping_abduction",
        "kidnapping and abduction": "kidnapping_abduction",
        "riots": "riots",
        "dowry deaths": "dowry_deaths",
        "total crimes against women": "crimes_against_women",
        "cyber crimes": "cybercrimes",
        "cybercrime": "cybercrimes",
        "total cyber crimes": "cybercrimes",
    },
}

# Districts known to have documented data quality issues
# {lgd_code: reason}  — add entries as issues are discovered
DISPUTED_DISTRICTS: dict[int, str] = {
    # Example: 123: "UP chronic underreporting documented in NCRB 2017 report"
}

# ---------------------------------------------------------------------------
# CSV helpers
# ---------------------------------------------------------------------------


def _download_csv(url: str, year: int) -> Optional[pd.DataFrame]:
    """Download a CSV from the given URL, returning a DataFrame or None."""
    try:
        log.info("Downloading CSV for %d from %s", year, url)
        resp = requests.get(url, timeout=60)
        resp.raise_for_status()
        # Handle Windows-1252 encoding common in older NCRB exports
        encoding = resp.encoding or "utf-8"
        try:
            df = pd.read_csv(
                pd.io.common.StringIO(resp.content.decode(encoding, errors="replace")),
                low_memory=False,
            )
        except UnicodeDecodeError:
            df = pd.read_csv(
                pd.io.common.StringIO(
                    resp.content.decode("windows-1252", errors="replace")
                ),
                low_memory=False,
            )
        if df.empty:
            log.warning("CSV for year %d is empty after download", year)
            return None
        return df
    except requests.RequestException as exc:
        log.warning("Failed to download CSV for year %d: %s", year, exc)
        return None


def _load_local_csv(year: int) -> Optional[pd.DataFrame]:
    """Check for a pre-downloaded CSV in RAW_DIR."""
    candidates = list(RAW_DIR.glob(f"*{year}*.csv")) + list(
        RAW_DIR.glob(f"ncrb_{year}*.csv")
    )
    if not candidates:
        return None
    path = candidates[0]
    log.info("Loading local CSV for %d from %s", year, path)
    for enc in ("utf-8", "windows-1252", "latin-1"):
        try:
            df = pd.read_csv(path, encoding=enc, low_memory=False)
            if not df.empty:
                return df
        except (UnicodeDecodeError, pd.errors.ParserError):
            continue
    log.warning("Could not read local CSV for %d with any known encoding", year)
    return None


# ---------------------------------------------------------------------------
# PDF helpers
# ---------------------------------------------------------------------------


def _extract_pdf_tables(pdf_path: str) -> Optional[pd.DataFrame]:
    """Extract tables from an NCRB PDF using tabula-py (lattice → stream cascade).

    Per RESEARCH.md Pitfall 1: if extraction returns empty DataFrames, the PDF
    may be a scanned image.  Caller is responsible for flagging that case.
    """
    try:
        import tabula  # type: ignore
    except ImportError:
        log.error("tabula-py not installed — cannot extract PDF tables")
        return None

    try:
        dfs = tabula.read_pdf(
            pdf_path, pages="all", lattice=True, multiple_tables=True, silent=True
        )
        non_empty = [df for df in dfs if not df.empty]
        if non_empty:
            return pd.concat(non_empty, ignore_index=True)

        log.info("Lattice mode returned empty tables, trying stream mode")
        dfs = tabula.read_pdf(
            pdf_path, pages="all", stream=True, multiple_tables=True, silent=True
        )
        non_empty = [df for df in dfs if not df.empty]
        if non_empty:
            return pd.concat(non_empty, ignore_index=True)
    except Exception as exc:  # tabula raises generic Exception on parse failure
        log.warning("tabula-py extraction failed: %s", exc)

    return None


def _try_camelot_extraction(pdf_path: str) -> Optional[pd.DataFrame]:
    """Try camelot-py as secondary PDF extraction method."""
    try:
        import camelot  # type: ignore
    except ImportError:
        log.warning("camelot-py not installed — skipping camelot fallback")
        return None

    try:
        tables = camelot.read_pdf(pdf_path, pages="all", flavor="lattice")
        if tables.n == 0:
            tables = camelot.read_pdf(pdf_path, pages="all", flavor="stream")
        if tables.n > 0:
            return pd.concat([t.df for t in tables], ignore_index=True)
    except Exception as exc:
        log.warning("camelot extraction failed: %s", exc)

    return None


def _download_pdf(url: str, year: int) -> Optional[str]:
    """Download NCRB PDF to a temp file, returning the path or None."""
    try:
        log.info("Downloading PDF for %d from %s", year, url)
        resp = requests.get(url, timeout=120, stream=True)
        resp.raise_for_status()
        suffix = ".pdf"
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
        for chunk in resp.iter_content(chunk_size=65536):
            tmp.write(chunk)
        tmp.close()
        return tmp.name
    except requests.RequestException as exc:
        log.warning("Failed to download PDF for year %d: %s", year, exc)
        return None


def _load_year_data(year: int) -> tuple[Optional[pd.DataFrame], str]:
    """Return (DataFrame, source) where source is 'csv' or 'pdf' or 'ocr_needed'.

    Returns (None, 'unavailable') if all attempts fail.
    """
    # 1. Check local raw directory first
    df = _load_local_csv(year)
    if df is not None:
        return df, "csv"

    # 2. Try data.gov.in CSV download
    if year in DATA_GOV_IN_CSV_URLS:
        df = _download_csv(DATA_GOV_IN_CSV_URLS[year], year)
        if df is not None and not df.empty:
            return df, "csv"

    # 3. PDF fallback
    pdf_url = NCRB_PDF_URLS.get(year)
    if not pdf_url:
        log.warning("No PDF URL configured for year %d", year)
        return None, "unavailable"

    # Check for local PDF
    local_pdfs = list(RAW_DIR.glob(f"*{year}*.pdf"))
    pdf_path = str(local_pdfs[0]) if local_pdfs else None

    if pdf_path is None:
        pdf_path = _download_pdf(pdf_url, year)
    if pdf_path is None:
        return None, "unavailable"

    df = _extract_pdf_tables(pdf_path)
    if df is None or df.empty:
        df = _try_camelot_extraction(pdf_path)

    if df is None or df.empty:
        # RESEARCH.md Pitfall 1: likely scanned image PDF
        log.warning(
            "Year %d PDF returned empty tables — possible scanned image. "
            "OCR pipeline (pytesseract + pdf2image) not implemented. "
            "Mark as data_quality='partial'.",
            year,
        )
        return None, "ocr_needed"

    return df, "pdf"


# ---------------------------------------------------------------------------
# Column normalisation
# ---------------------------------------------------------------------------


def _normalise_columns(df: pd.DataFrame, year: int) -> pd.DataFrame:
    """Apply year-specific column mapping.

    Returns a DataFrame with standardised column names.  Columns that don't
    appear in the mapping are dropped.
    """
    mapping = YEAR_MAPPINGS.get(year, {})
    # Build reverse map: raw (lowercase) → standard
    rename = {}
    for col in df.columns:
        lower = str(col).strip().lower()
        if lower in mapping:
            rename[col] = mapping[lower]

    df = df.rename(columns=rename)

    # Handle multi-header rows (NCRB often has merged/repeated headers)
    # Drop rows where the district column contains the header text
    if "district" in df.columns:
        df = df[~df["district"].astype(str).str.lower().str.contains(
            r"district|sl\.?\s*no|s\.?\s*no", na=False
        )]

    # Keep only columns we care about
    keep = {"district", "state"} | set(CRIME_CATEGORIES)
    df = df[[c for c in df.columns if c in keep]]

    return df.reset_index(drop=True)


# ---------------------------------------------------------------------------
# Population lookup
# ---------------------------------------------------------------------------


def _load_population_map(conn) -> dict[int, Optional[float]]:
    """Load Census 2011 population by lgd_code from demographics table.

    Returns {lgd_code: population} — value is None if missing.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT lgd_code, indicator_value
            FROM demographics
            WHERE source = 'census_2011'
              AND indicator_name = 'population'
            """
        )
        return {row[0]: float(row[1]) if row[1] is not None else None
                for row in cur.fetchall()}


# ---------------------------------------------------------------------------
# LGD master list helpers
# ---------------------------------------------------------------------------


def _load_all_lgd_codes(conn) -> set[int]:
    """Return the set of all active lgd_codes in lgd_districts."""
    with conn.cursor() as cur:
        cur.execute("SELECT lgd_code FROM lgd_districts WHERE is_active = TRUE")
        return {row[0] for row in cur.fetchall()}


# ---------------------------------------------------------------------------
# DB upsert
# ---------------------------------------------------------------------------

_UPSERT_SQL = """
INSERT INTO crime_stats (
    lgd_code,
    year,
    crime_category,
    crime_count,
    rate_per_100k,
    data_quality,
    data_source
)
VALUES (
    %(lgd_code)s,
    %(year)s,
    %(crime_category)s,
    %(crime_count)s,
    %(rate_per_100k)s,
    %(data_quality)s,
    %(data_source)s
)
ON CONFLICT (lgd_code, year, crime_category)
DO UPDATE SET
    crime_count   = EXCLUDED.crime_count,
    rate_per_100k = EXCLUDED.rate_per_100k,
    data_quality  = EXCLUDED.data_quality,
    data_source   = EXCLUDED.data_source;
"""


def _upsert_rows(conn, rows: list[dict]) -> int:
    """Batch upsert rows into crime_stats. Returns number of rows processed."""
    if not rows:
        return 0
    with conn.cursor() as cur:
        for row in rows:
            cur.execute(_UPSERT_SQL, row)
    conn.commit()
    return len(rows)


# ---------------------------------------------------------------------------
# Per-year processing
# ---------------------------------------------------------------------------


def _process_year(
    conn,
    year: int,
    lgd_lookup: dict[str, int],
    alias_lookup: dict[str, int],
    population_map: dict[int, Optional[float]],
    all_lgd_codes: set[int],
) -> dict:
    """Process one NCRB year and upsert into crime_stats.

    Returns a summary dict with keys: year, rows_inserted, unmatched, source.
    """
    log.info("=== Processing year %d ===", year)
    df, source = _load_year_data(year)

    if source == "ocr_needed":
        log.warning(
            "Year %d: marking all districts as data_quality='partial' "
            "(scanned PDF, OCR not implemented)",
            year,
        )
        # Insert partial markers for all known districts
        rows = []
        for lgd_code in all_lgd_codes:
            for category in CRIME_CATEGORIES:
                rows.append({
                    "lgd_code": lgd_code,
                    "year": year,
                    "crime_category": category,
                    "crime_count": None,
                    "rate_per_100k": None,
                    "data_quality": "partial",
                    "data_source": "pdf_ocr_required",
                })
        inserted = _upsert_rows(conn, rows)
        return {"year": year, "rows_inserted": inserted, "unmatched": 0, "source": source}

    if df is None or df.empty:
        log.warning("Year %d: no data available — skipping", year)
        return {"year": year, "rows_inserted": 0, "unmatched": 0, "source": "unavailable"}

    df = _normalise_columns(df, year)

    if "district" not in df.columns:
        log.error(
            "Year %d: 'district' column not found after normalisation. "
            "Available columns: %s",
            year,
            df.columns.tolist(),
        )
        return {"year": year, "rows_inserted": 0, "unmatched": 0, "source": source}

    rows: list[dict] = []
    seen_lgd_codes: set[int] = set()
    unmatched_count = 0

    for _, row in df.iterrows():
        raw_district = str(row.get("district", "")).strip()
        raw_state = str(row.get("state", "")).strip()

        if not raw_district or raw_district.lower() in ("nan", "none", ""):
            continue

        lgd_code = resolve_lgd_code(
            raw_district,
            lgd_lookup=lgd_lookup,
            alias_lookup=alias_lookup,
            threshold=75,  # Lower threshold for NCRB abbreviations per RESEARCH.md
            source="ncrb",
            context=f"{year} / {raw_state}",
        )

        if lgd_code is None:
            unmatched_count += 1
            continue

        seen_lgd_codes.add(lgd_code)
        population = population_map.get(lgd_code)
        base_quality = DISPUTED_DISTRICTS.get(lgd_code) and "disputed" or "complete"

        for category in CRIME_CATEGORIES:
            if category not in df.columns:
                continue

            raw_val = row.get(category)
            try:
                crime_count = int(float(raw_val)) if pd.notna(raw_val) else None
            except (ValueError, TypeError):
                crime_count = None

            if crime_count is None:
                quality = "partial"
                rate = None
            elif population is None:
                quality = "partial"
                rate = None
            else:
                quality = base_quality
                rate = (crime_count / population) * 100_000 if population > 0 else None

            rows.append({
                "lgd_code": lgd_code,
                "year": year,
                "crime_category": category,
                "crime_count": crime_count,
                "rate_per_100k": round(rate, 4) if rate is not None else None,
                "data_quality": quality,
                "data_source": source,
            })

    # Zero-submission districts: present in LGD but absent from NCRB data
    missing_lgd_codes = all_lgd_codes - seen_lgd_codes
    for lgd_code in missing_lgd_codes:
        for category in CRIME_CATEGORIES:
            rows.append({
                "lgd_code": lgd_code,
                "year": year,
                "crime_category": category,
                "crime_count": 0,
                "rate_per_100k": 0.0,
                "data_quality": "missing",
                "data_source": source,
            })

    inserted = _upsert_rows(conn, rows)

    summary = {
        "year": year,
        "rows_inserted": inserted,
        "unmatched": unmatched_count,
        "missing_districts": len(missing_lgd_codes),
        "source": source,
    }
    log.info(
        "Year %d summary — rows: %d, unmatched: %d, missing districts: %d, source: %s",
        year,
        inserted,
        unmatched_count,
        len(missing_lgd_codes),
        source,
    )
    return summary


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------


def ingest_crime(years: Optional[list[int]] = None, conn=None) -> list[dict]:
    """Ingest NCRB district-level crime data for the specified years.

    Parameters
    ----------
    years : list[int] | None
        Years to process.  Defaults to YEARS (2015-2023).
    conn : psycopg.Connection | None
        Existing connection.  If None, one is opened via get_connection().

    Returns
    -------
    list[dict]
        Per-year summary dicts.
    """
    if years is None:
        years = YEARS

    RAW_DIR.mkdir(parents=True, exist_ok=True)

    close_conn = conn is None
    if conn is None:
        conn = get_connection()

    try:
        log.info("Loading LGD and alias lookups …")
        lgd_lookup = load_lgd_lookup(conn)
        alias_lookup = load_alias_lookup(conn)
        log.info("Loaded %d LGD names, %d aliases", len(lgd_lookup), len(alias_lookup))

        log.info("Loading Census 2011 population data …")
        population_map = _load_population_map(conn)
        log.info("Population data loaded for %d districts", len(population_map))

        log.info("Loading all active LGD codes …")
        all_lgd_codes = _load_all_lgd_codes(conn)
        log.info("Total active districts: %d", len(all_lgd_codes))

        summaries = []
        for year in tqdm(years, desc="NCRB years", unit="year"):
            summary = _process_year(
                conn=conn,
                year=year,
                lgd_lookup=lgd_lookup,
                alias_lookup=alias_lookup,
                population_map=population_map,
                all_lgd_codes=all_lgd_codes,
            )
            summaries.append(summary)

        # Print final summary table
        print("\n" + "=" * 70)
        print(f"{'Year':>6}  {'Source':>12}  {'Rows':>8}  {'Unmatched':>10}  {'Missing':>8}")
        print("-" * 70)
        for s in summaries:
            print(
                f"{s['year']:>6}  {s['source']:>12}  {s['rows_inserted']:>8}  "
                f"{s.get('unmatched', 0):>10}  {s.get('missing_districts', 0):>8}"
            )
        print("=" * 70)

        return summaries

    finally:
        if close_conn:
            conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Ingest NCRB district-level crime data (2015-2023)"
    )
    parser.add_argument(
        "--years",
        nargs="+",
        type=int,
        default=YEARS,
        metavar="YEAR",
        help="Years to process (default: 2015-2023)",
    )
    args = parser.parse_args()

    summaries = ingest_crime(years=args.years)
    total_rows = sum(s["rows_inserted"] for s in summaries)
    total_unmatched = sum(s.get("unmatched", 0) for s in summaries)
    log.info(
        "Ingestion complete — total rows: %d, total unmatched districts: %d",
        total_rows,
        total_unmatched,
    )


if __name__ == "__main__":
    main()
