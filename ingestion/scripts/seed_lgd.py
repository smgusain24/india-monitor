"""Seed the lgd_districts and district_aliases tables from the LGD master list.

Data source priority
--------------------
1. data.gov.in OGD API (resource ID for LGD district list, JSON format).
2. lgdirectory.gov.in CSV download (direct URL — may require manual download
   once if the portal gates it behind a captcha).
3. Local fallback: ``ingestion/data/raw/lgd_districts.csv`` — place the
   manually downloaded CSV here and re-run this script.

The official LGD district list URL (as of 2024):
    https://lgdirectory.gov.in/downloadDirectoryEntries.do
    (downloads a CSV of all districts; no authentication required in practice)

data.gov.in API resource (PUBLIC key, no auth for small reads):
    https://api.data.gov.in/resource/7aba7a6b-ad7e-4bb5-8d18-ab8c69d85bdc
    Format: JSON, offset/limit pagination

Usage
-----
    python -m ingestion.scripts.seed_lgd [--local]

    --local   Skip download attempts and read from
              ingestion/data/raw/lgd_districts.csv

The script is idempotent — it uses ON CONFLICT (lgd_code) DO UPDATE, so
re-running on an already-seeded database is safe.

Expected outcome
----------------
    SELECT COUNT(*) FROM lgd_districts   →  >= 700
    SELECT COUNT(*) FROM district_aliases WHERE source = 'lgd'  →  >= 700
"""

from __future__ import annotations

import argparse
import io
import os
import sys
import time

# ---------------------------------------------------------------------------
# Resolve repository root so we can locate the data/raw directory regardless
# of the working directory from which this script is invoked.
# ---------------------------------------------------------------------------
_REPO_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
sys.path.insert(0, _REPO_ROOT)

import pandas as pd
import requests
from dotenv import load_dotenv

from ingestion.lib.db import get_connection

load_dotenv()

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
_LOCAL_CSV = os.path.join(_REPO_ROOT, "ingestion", "data", "raw", "lgd_districts.csv")

# data.gov.in API — LGD District Directory resource
_DATAGOV_API_URL = (
    "https://api.data.gov.in/resource/7aba7a6b-ad7e-4bb5-8d18-ab8c69d85bdc"
)
_DATAGOV_PARAMS_BASE = {
    "api-key": "579b464db66ec23bdd0000011fad62f6e32440e8e3c6e19c95e8add5",  # public demo key
    "format": "json",
    "limit": 1000,
}

# LGD portal direct CSV download
_LGD_PORTAL_URL = (
    "https://lgdirectory.gov.in/downloadDirectoryEntries.do"
)
_LGD_PORTAL_PARAMS = {
    "REC_TYPE": "2",  # 2 = districts
    "HIER_LVL": "2",
}

# Headers that LGD portal CSV typically uses (may vary by download date)
# Fallback column mapping applied if the download uses different names
_LGD_COL_MAP = {
    "District Version Id": "lgd_code",
    "District LGD Code": "lgd_code",
    "District Code": "lgd_code",
    "lgdCode": "lgd_code",
    "lgd_code": "lgd_code",
    "District Name (In English)": "district_name",
    "districtName": "district_name",
    "district_name": "district_name",
    "State LGD Code": "state_lgd_code",
    "stateLGDCode": "state_lgd_code",
    "state_lgd_code": "state_lgd_code",
    "State Name (In English)": "state_name",
    "stateName": "state_name",
    "state_name": "state_name",
    "Status": "is_active",
    "status": "is_active",
    "is_active": "is_active",
}


# ---------------------------------------------------------------------------
# Data acquisition helpers
# ---------------------------------------------------------------------------

def _fetch_datagov_api() -> pd.DataFrame | None:
    """Try to fetch district list via data.gov.in API.

    Returns a normalised DataFrame or None if the call fails.
    """
    print("Attempting data.gov.in API download …")
    records = []
    offset = 0
    while True:
        params = {**_DATAGOV_PARAMS_BASE, "offset": offset}
        try:
            resp = requests.get(_DATAGOV_API_URL, params=params, timeout=30)
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:
            print(f"  data.gov.in API error at offset {offset}: {exc}")
            return None

        batch = data.get("records", [])
        if not batch:
            break
        records.extend(batch)
        total = int(data.get("total", 0))
        offset += len(batch)
        print(f"  fetched {offset}/{total} records …")
        if offset >= total:
            break
        time.sleep(0.5)  # be polite

    if not records:
        print("  data.gov.in API returned 0 records.")
        return None

    df = pd.DataFrame(records)
    return _normalise_columns(df)


def _fetch_lgd_portal() -> pd.DataFrame | None:
    """Try to download district CSV directly from lgdirectory.gov.in.

    NOTE: The portal occasionally requires a browser session.  If this
    returns None, use the --local fallback or download manually.

    Returns a normalised DataFrame or None if the call fails.
    """
    print("Attempting lgdirectory.gov.in direct download …")
    try:
        resp = requests.get(
            _LGD_PORTAL_URL,
            params=_LGD_PORTAL_PARAMS,
            timeout=60,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (compatible; india-pulse-seeder/1.0; "
                    "+https://github.com/india-pulse)"
                )
            },
        )
        resp.raise_for_status()
        if "text/csv" not in resp.headers.get("Content-Type", ""):
            # Portal may return HTML (login page, captcha, etc.)
            print("  lgdirectory.gov.in did not return a CSV (likely HTML/captcha).")
            return None
        df = pd.read_csv(io.StringIO(resp.text))
        return _normalise_columns(df)
    except Exception as exc:
        print(f"  lgdirectory.gov.in download error: {exc}")
        return None


def _read_local_csv() -> pd.DataFrame:
    """Read the locally saved CSV from ingestion/data/raw/lgd_districts.csv."""
    if not os.path.exists(_LOCAL_CSV):
        raise FileNotFoundError(
            f"Local LGD CSV not found at {_LOCAL_CSV}\n"
            "Download it manually from:\n"
            "  https://lgdirectory.gov.in/downloadDirectoryEntries.do?REC_TYPE=2&HIER_LVL=2\n"
            "or from data.gov.in catalog:\n"
            "  https://data.gov.in/catalog/local-government-directory-lgd\n"
            "Then save it to the path above and re-run this script."
        )
    print(f"Reading local CSV: {_LOCAL_CSV}")
    df = pd.read_csv(_LOCAL_CSV)
    return _normalise_columns(df)


def _normalise_columns(df: pd.DataFrame) -> pd.DataFrame | None:
    """Rename columns to the canonical names expected by this script."""
    df = df.rename(columns=_LGD_COL_MAP)

    required = {"lgd_code", "district_name", "state_lgd_code", "state_name"}
    if not required.issubset(df.columns):
        missing = required - set(df.columns)
        print(f"  WARNING: DataFrame missing expected columns: {missing}")
        print(f"  Available columns: {list(df.columns)}")
        return None

    # Normalise is_active: treat missing as True (most rows are active)
    if "is_active" not in df.columns:
        df["is_active"] = True
    else:
        df["is_active"] = df["is_active"].apply(
            lambda v: str(v).strip().upper() not in {"INACTIVE", "FALSE", "0", "NO"}
        )

    # Coerce numeric types
    df["lgd_code"] = pd.to_numeric(df["lgd_code"], errors="coerce")
    df["state_lgd_code"] = pd.to_numeric(df["state_lgd_code"], errors="coerce")

    # Drop rows with null lgd_code (header duplicates, summary rows, etc.)
    before = len(df)
    df = df.dropna(subset=["lgd_code", "district_name"])
    dropped = before - len(df)
    if dropped:
        print(f"  Dropped {dropped} rows with null lgd_code or district_name.")

    df["lgd_code"] = df["lgd_code"].astype(int)
    df["state_lgd_code"] = df["state_lgd_code"].fillna(0).astype(int)
    df["district_name"] = df["district_name"].str.strip()
    df["state_name"] = df["state_name"].str.strip()

    return df


# ---------------------------------------------------------------------------
# Database seed helpers
# ---------------------------------------------------------------------------

def _seed_lgd_districts(conn, df: pd.DataFrame) -> int:
    """Insert/update rows in lgd_districts. Returns number of rows upserted."""
    sql = """
        INSERT INTO lgd_districts
            (lgd_code, district_name, state_lgd_code, state_name, is_active)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (lgd_code) DO UPDATE SET
            district_name  = EXCLUDED.district_name,
            state_lgd_code = EXCLUDED.state_lgd_code,
            state_name     = EXCLUDED.state_name,
            is_active      = EXCLUDED.is_active
    """
    rows = [
        (row.lgd_code, row.district_name, row.state_lgd_code, row.state_name, row.is_active)
        for row in df.itertuples(index=False)
    ]
    with conn.cursor() as cur:
        cur.executemany(sql, rows)
    conn.commit()
    return len(rows)


def _seed_lgd_aliases(conn, df: pd.DataFrame) -> int:
    """Insert canonical district names (lowercased) into district_aliases.

    source='lgd' marks these as machine-generated from the master list.
    They provide an exact-match shortcut for canonical names before
    rapidfuzz fuzzy matching runs.
    """
    sql = """
        INSERT INTO district_aliases (alias, lgd_code, source)
        VALUES (%s, %s, 'lgd')
        ON CONFLICT (alias) DO NOTHING
    """
    rows = [
        (row.district_name.strip().lower(), row.lgd_code)
        for row in df.itertuples(index=False)
    ]
    with conn.cursor() as cur:
        cur.executemany(sql, rows)
    conn.commit()
    return len(rows)


def _print_state_summary(df: pd.DataFrame) -> None:
    """Print a breakdown of districts per state."""
    summary = df.groupby("state_name")["lgd_code"].count().sort_values(ascending=False)
    print("\nDistricts per state:")
    for state, count in summary.items():
        print(f"  {state:<40} {count:>4}")
    print(f"\nTotal districts: {len(df)}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Seed lgd_districts table from the official LGD master list."
    )
    parser.add_argument(
        "--local",
        action="store_true",
        help="Skip network downloads; read from ingestion/data/raw/lgd_districts.csv",
    )
    args = parser.parse_args()

    # --- acquire data ---
    df: pd.DataFrame | None = None

    if args.local:
        df = _read_local_csv()
    else:
        df = _fetch_datagov_api()
        if df is None:
            df = _fetch_lgd_portal()
        if df is None:
            print("\nBoth network sources failed — falling back to local CSV.")
            df = _read_local_csv()  # raises if missing

    if df is None or df.empty:
        print("ERROR: No LGD data acquired.  Exiting.")
        sys.exit(1)

    print(f"\nAcquired {len(df)} district rows.")
    _print_state_summary(df)

    # --- seed database ---
    print("\nConnecting to PostgreSQL …")
    conn = get_connection()

    try:
        upserted = _seed_lgd_districts(conn, df)
        print(f"lgd_districts: {upserted} rows inserted/updated.")

        alias_count = _seed_lgd_aliases(conn, df)
        print(f"district_aliases (source=lgd): {alias_count} rows attempted.")

        # Final count verification
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM lgd_districts")
            total = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM district_aliases WHERE source = 'lgd'")
            alias_total = cur.fetchone()[0]

        print(f"\nFinal counts:")
        print(f"  lgd_districts:   {total} rows")
        print(f"  district_aliases (lgd): {alias_total} rows")

        if total < 700:
            print(
                f"WARNING: Only {total} districts seeded (expected >= 700).  "
                "Check the source data — the LGD list may have been incomplete."
            )
        else:
            print("Seeding complete.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
