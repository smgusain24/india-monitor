"""Integration test for the full India Pulse ingestion pipeline.

Tests the end-to-end flow against a real PostgreSQL database using small,
controlled fixture datasets where ALL district names are pre-seeded, guaranteeing
zero unmatched rows by construction.

Design
------
- Creates a temporary PostgreSQL schema (test_india_pulse_{uuid}) for isolation.
- Runs migrations against the test schema.
- Seeds LGD districts and aliases from fixture CSV.
- Patches download functions on all four ingestion scripts so they return fixture
  data instead of hitting external URLs.
- Runs all four ingestion functions.
- Asserts:
    1. unmatched_districts.log is empty (or does not exist).
    2. Each data table has > 0 rows.
    3. All inserted rows have non-NULL lgd_code.
- Tears down the test schema on exit.

Running
-------
    # As pytest (recommended):
    python -m pytest ingestion/tests/test_integration.py -v

    # As standalone script:
    python ingestion/tests/test_integration.py

Environment
-----------
    DATABASE_URL — PostgreSQL connection string (same server as production,
                   but the test creates its own schema for isolation).
"""

from __future__ import annotations

import csv
import io
import os
import sys
import uuid
from pathlib import Path
from typing import Optional

import pandas as pd
import psycopg
import pytest

# ---------------------------------------------------------------------------
# Path helpers — allow running from any directory
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES_DIR = Path(__file__).parent / "fixtures"
MIGRATIONS_DIR = REPO_ROOT / "ingestion" / "migrations"

# Log file path (matches unmatched_log.py convention — always repo root)
UNMATCHED_LOG_PATH = REPO_ROOT / "unmatched_districts.log"

# ---------------------------------------------------------------------------
# Fixture CSV paths
# ---------------------------------------------------------------------------

LGD_FIXTURE = FIXTURES_DIR / "lgd_sample.csv"
ELECTIONS_FIXTURE = FIXTURES_DIR / "elections_sample.csv"
DEMOGRAPHICS_FIXTURE = FIXTURES_DIR / "demographics_sample.csv"
CRIME_FIXTURE = FIXTURES_DIR / "crime_sample.csv"
AGRI_FIXTURE = FIXTURES_DIR / "agri_sample.csv"

# ---------------------------------------------------------------------------
# LGD aliases for the fixture districts
# These map alternative names to the LGD codes in lgd_sample.csv.
# ---------------------------------------------------------------------------

FIXTURE_ALIASES = [
    # alias (lowercase), lgd_code, source
    ("bangalore", 572, "manual"),
    ("bombay", 519, "manual"),
    ("calcutta", 341, "manual"),
    ("madras", 603, "manual"),
    ("poona", 521, "manual"),
    # Lower-cased canonical names so exact alias lookup always wins
    ("bengaluru urban", 572, "lgd"),
    ("mumbai", 519, "lgd"),
    ("chennai", 603, "lgd"),
    ("kolkata", 341, "lgd"),
    ("new delhi", 74, "lgd"),
    ("lucknow", 163, "lgd"),
    ("jaipur", 120, "lgd"),
    ("pune", 521, "lgd"),
    ("hyderabad", 536, "lgd"),
    ("ahmedabad", 474, "lgd"),
]


# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------


def _get_database_url() -> str:
    """Return DATABASE_URL from environment or raise."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError(
            "DATABASE_URL environment variable is not set.\n"
            "Set it to a PostgreSQL connection string, e.g.:\n"
            "  export DATABASE_URL=postgresql://user:password@localhost:5432/india_pulse"
        )
    return url


def _create_test_schema(conn, schema: str) -> None:
    """Create an isolated schema for the test run."""
    with conn.cursor() as cur:
        cur.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
        cur.execute(f"SET search_path TO {schema}, public")
    conn.commit()


def _set_search_path(conn, schema: str) -> None:
    """Point the connection at the test schema."""
    with conn.cursor() as cur:
        cur.execute(f"SET search_path TO {schema}, public")
    conn.commit()


def _drop_test_schema(conn, schema: str) -> None:
    """Drop the test schema and all its objects."""
    with conn.cursor() as cur:
        cur.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
    conn.commit()


# ---------------------------------------------------------------------------
# Migration runner (adapted from ingestion/run_migrations.py)
# ---------------------------------------------------------------------------


def _run_migrations(conn, schema: str) -> None:
    """Apply all SQL migration files against the test schema.

    The standard run_migrations.py uses a global search_path set on the
    connection, so we set search_path here and then execute each SQL file.
    schema_migrations is created inside the test schema for full isolation.
    """
    _set_search_path(conn, schema)

    with conn.cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS schema_migrations (
                filename    TEXT PRIMARY KEY,
                applied_at  TIMESTAMPTZ DEFAULT NOW()
            )
        """)
    conn.commit()

    sql_files = sorted(
        f for f in MIGRATIONS_DIR.iterdir()
        if f.suffix == ".sql" and f.is_file()
    )

    for sql_file in sql_files:
        sql_content = sql_file.read_text(encoding="utf-8")
        with conn.cursor() as cur:
            cur.execute(sql_content)
            cur.execute(
                "INSERT INTO schema_migrations (filename) VALUES (%s) ON CONFLICT DO NOTHING",
                (sql_file.name,)
            )
        conn.commit()


# ---------------------------------------------------------------------------
# LGD seeding
# ---------------------------------------------------------------------------


def _seed_lgd_data(conn) -> None:
    """Insert fixture LGD districts and aliases into the test schema tables."""
    with open(LGD_FIXTURE, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        districts = list(reader)

    with conn.cursor() as cur:
        for row in districts:
            cur.execute(
                """
                INSERT INTO lgd_districts
                    (lgd_code, district_name, state_lgd_code, state_name, is_active)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (lgd_code) DO NOTHING
                """,
                (
                    int(row["lgd_code"]),
                    row["district_name"],
                    int(row["state_lgd_code"]),
                    row["state_name"],
                    row["is_active"].lower() in ("true", "t", "1", "yes"),
                ),
            )

        for alias, lgd_code, source in FIXTURE_ALIASES:
            cur.execute(
                """
                INSERT INTO district_aliases (alias, lgd_code, source)
                VALUES (%s, %s, %s)
                ON CONFLICT (alias) DO NOTHING
                """,
                (alias, lgd_code, source),
            )

    conn.commit()


# ---------------------------------------------------------------------------
# Unmatched log helpers
# ---------------------------------------------------------------------------


def _clear_unmatched_log() -> None:
    """Truncate or remove unmatched_districts.log before the test run."""
    if UNMATCHED_LOG_PATH.exists():
        UNMATCHED_LOG_PATH.write_text("", encoding="utf-8")


def _read_unmatched_log_lines() -> list[str]:
    """Return non-empty lines from unmatched_districts.log."""
    if not UNMATCHED_LOG_PATH.exists():
        return []
    lines = UNMATCHED_LOG_PATH.read_text(encoding="utf-8").splitlines()
    return [ln for ln in lines if ln.strip()]


# ---------------------------------------------------------------------------
# Monkeypatching helpers
# ---------------------------------------------------------------------------


def _make_df_loader(fixture_path: Path):
    """Return a function that loads a fixture CSV as a DataFrame."""
    def _loader() -> pd.DataFrame:
        return pd.read_csv(fixture_path, low_memory=False)
    return _loader


# ---------------------------------------------------------------------------
# Election ingestion (patched)
# ---------------------------------------------------------------------------


def _run_elections_ingestion(conn) -> int:
    """Run election ingestion using fixture data.

    The normal ingest() function looks for Lok Dhaba CSVs in RAW_DIR and exits
    if they are missing.  Here we directly call the internal functions using
    fixture data, bypassing the file path checks.
    """
    import ingestion.scripts.ingest_elections as ie

    # Load and normalise fixture CSV using the existing helpers
    df = pd.read_csv(ELECTIONS_FIXTURE, low_memory=False)

    # Apply column normalisation (LOK_DHABA_COLUMN_MAP has Constituency_Name etc.)
    col_map = ie.LOK_DHABA_COLUMN_MAP
    normalised = pd.DataFrame()
    for canonical, candidates in col_map.items():
        normalised[canonical] = ie._resolve_column(df, canonical, candidates)
    normalised["election_type"] = "LS"

    # Clean and filter — use year range that matches fixture (2019)
    cleaned = ie.clean_dataframe(normalised, year_from=2019, year_to=2019)
    if cleaned.empty:
        return 0

    # Load LGD lookups (from test schema — search_path already set)
    lgd_lookup = ie.load_lgd_lookup(conn)
    alias_lookup = ie.load_alias_lookup(conn)

    # Resolve LGD codes
    resolved_df, resolved, skipped = ie.resolve_lgd_codes(
        cleaned, lgd_lookup, alias_lookup, "LS"
    )

    # Insert rows with lgd_code
    insertable = resolved_df[resolved_df["lgd_code"].notna()].copy()
    rows = []
    for _, row in insertable.iterrows():
        rows.append({
            "lgd_code": int(row["lgd_code"]),
            "election_type": str(row["election_type"]),
            "year": int(row["year"]),
            "constituency_name": ie._to_none(row.get("constituency_name")),
            "candidate_name": ie._to_none(row.get("candidate_name")),
            "party": ie._to_none(row.get("party")),
            "votes": ie._to_none(row.get("votes")),
            "vote_share": ie._to_none(row.get("vote_share")),
            "margin": ie._to_none(row.get("margin")),
            "is_winner": bool(row.get("is_winner", False)),
            "turnout": ie._to_none(row.get("turnout")),
            "state_name": ie._to_none(row.get("state_name")),
        })

    inserted = ie.insert_batch(conn, rows, dry_run=False)
    return inserted


# ---------------------------------------------------------------------------
# Demographics ingestion (patched)
# ---------------------------------------------------------------------------


def _run_demographics_ingestion(conn) -> int:
    """Run Census 2011 demographics ingestion using fixture data.

    Patches _load_census_df to return the fixture DataFrame, then calls
    ingest_census_2011 normally.
    """
    import ingestion.scripts.ingest_demographics as idemo
    import unittest.mock as mock

    fixture_df = pd.read_csv(DEMOGRAPHICS_FIXTURE, low_memory=False)

    with mock.patch.object(idemo, "_load_census_df", return_value=fixture_df), \
         mock.patch.object(idemo, "_load_nfhs5_df", return_value=None):
        summary = idemo.ingest_census_2011(conn)

    return summary.get("indicators_inserted", 0)


# ---------------------------------------------------------------------------
# Crime ingestion (patched)
# ---------------------------------------------------------------------------


def _run_crime_ingestion(conn) -> int:
    """Run NCRB crime ingestion for a single year using fixture data.

    The fixture crime CSV uses 2022 column format.  We patch _load_year_data
    to return the fixture DataFrame directly, bypassing all CSV/PDF downloads.
    """
    import ingestion.scripts.ingest_crime as ic
    import unittest.mock as mock

    fixture_df = pd.read_csv(CRIME_FIXTURE, low_memory=False)

    # Simulate what _load_year_data returns: (dataframe, 'csv')
    with mock.patch.object(ic, "_load_year_data", return_value=(fixture_df, "csv")):
        summaries = ic.ingest_crime(years=[2022], conn=conn)

    total_inserted = sum(s.get("rows_inserted", 0) for s in summaries)
    return total_inserted


# ---------------------------------------------------------------------------
# Agri ingestion (patched)
# ---------------------------------------------------------------------------


def _run_agri_ingestion(conn) -> int:
    """Run Agmarknet ingestion using fixture data.

    The backfill script calls the data.gov.in API.  We bypass this by directly
    calling the internal resolution and upsert functions with parsed fixture rows.
    """
    import ingestion.scripts.ingest_agri_backfill as iagri
    from datetime import date as date_type

    fixture_df = pd.read_csv(AGRI_FIXTURE, low_memory=False)

    # Parse fixture rows into the format _parse_records produces
    parsed_rows = []
    for _, row in fixture_df.iterrows():
        date_val = None
        raw_date = str(row.get("arrival_date", "")).strip()
        for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
            try:
                from datetime import datetime
                date_val = datetime.strptime(raw_date, fmt).date()
                break
            except ValueError:
                continue

        if date_val is None:
            continue

        parsed_rows.append({
            "mandi_name": str(row.get("market", "")).strip(),
            "district_raw": str(row.get("district", "")).strip(),
            "state_name": str(row.get("state", "")).strip(),
            "commodity": str(row.get("commodity", "")).strip(),
            "reported_date": date_val,
            "min_price": iagri._to_numeric(row.get("min_price")),
            "max_price": iagri._to_numeric(row.get("max_price")),
            "modal_price": iagri._to_numeric(row.get("modal_price")),
        })

    # Load LGD lookups from test schema
    lgd_lookup = iagri.load_lgd_lookup(conn)
    alias_lookup = iagri.load_alias_lookup(conn)

    # Resolve each row to an lgd_code
    resolved_rows = []
    for rec in parsed_rows:
        lgd_code = iagri.resolve_lgd_code(
            raw_name=rec["district_raw"],
            lgd_lookup=lgd_lookup,
            alias_lookup=alias_lookup,
            threshold=85,
            source="agmarknet_test",
            context=f"{rec['commodity']}/{rec['reported_date']}",
        )
        if lgd_code is None:
            # Fallback: try mandi name
            lgd_code = iagri.resolve_lgd_code(
                raw_name=rec["mandi_name"],
                lgd_lookup=lgd_lookup,
                alias_lookup=alias_lookup,
                threshold=80,
                source="agmarknet_mandi_test",
                context=f"{rec['commodity']}/{rec['reported_date']}",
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

    inserted = iagri._upsert_rows(conn, resolved_rows)
    return inserted


# ---------------------------------------------------------------------------
# Assertion helpers
# ---------------------------------------------------------------------------


def _assert_table_has_rows(conn, table: str) -> int:
    """Assert that a table has at least one row and return the count."""
    with conn.cursor() as cur:
        cur.execute(f"SELECT COUNT(*) FROM {table}")
        count = cur.fetchone()[0]
    assert count > 0, f"Table '{table}' has 0 rows after ingestion"
    return count


def _assert_no_null_lgd_codes(conn, table: str) -> None:
    """Assert that all rows in a table have a non-NULL lgd_code."""
    with conn.cursor() as cur:
        cur.execute(f"SELECT COUNT(*) FROM {table} WHERE lgd_code IS NULL")
        null_count = cur.fetchone()[0]
    assert null_count == 0, (
        f"Table '{table}' has {null_count} rows with NULL lgd_code"
    )


# ---------------------------------------------------------------------------
# Main integration test function
# ---------------------------------------------------------------------------


def run_integration_test(database_url: Optional[str] = None) -> None:
    """Execute the full integration test.

    Creates a temporary test schema, runs migrations, seeds LGD data,
    exercises all four ingestion scripts with fixture data, and asserts
    zero unmatched districts.

    Parameters
    ----------
    database_url : str | None
        PostgreSQL connection string.  Defaults to DATABASE_URL env var.
    """
    if database_url is None:
        database_url = _get_database_url()

    schema = f"test_india_pulse_{uuid.uuid4().hex[:12]}"
    print(f"\n[Integration Test] Using schema: {schema}")

    conn = psycopg.connect(database_url)

    try:
        # ------------------------------------------------------------------ #
        # 1. Create test schema and run migrations
        # ------------------------------------------------------------------ #
        print("[1] Creating test schema and running migrations ...")
        _create_test_schema(conn, schema)
        _run_migrations(conn, schema)
        print(f"    Schema '{schema}' created and migrations applied.")

        # ------------------------------------------------------------------ #
        # 2. Seed LGD districts and aliases from fixture
        # ------------------------------------------------------------------ #
        print("[2] Seeding LGD fixture data ...")
        _seed_lgd_data(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM lgd_districts")
            district_count = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM district_aliases")
            alias_count = cur.fetchone()[0]
        print(f"    Seeded {district_count} districts, {alias_count} aliases.")
        assert district_count == 10, f"Expected 10 fixture districts, got {district_count}"

        # ------------------------------------------------------------------ #
        # 3. Clear unmatched log before ingestions
        # ------------------------------------------------------------------ #
        print("[3] Clearing unmatched_districts.log ...")
        _clear_unmatched_log()

        # ------------------------------------------------------------------ #
        # 4. Run each ingestion with fixture data
        # ------------------------------------------------------------------ #
        print("[4a] Running elections ingestion ...")
        elec_inserted = _run_elections_ingestion(conn)
        print(f"     Inserted {elec_inserted} election rows.")

        print("[4b] Running demographics ingestion ...")
        demo_inserted = _run_demographics_ingestion(conn)
        print(f"     Inserted {demo_inserted} demographic indicator rows.")

        print("[4c] Running crime ingestion ...")
        crime_inserted = _run_crime_ingestion(conn)
        print(f"     Inserted {crime_inserted} crime_stats rows.")

        print("[4d] Running agri (Agmarknet) ingestion ...")
        agri_inserted = _run_agri_ingestion(conn)
        print(f"     Inserted {agri_inserted} agri_prices rows.")

        # ------------------------------------------------------------------ #
        # 5. Assert zero unmatched districts in log
        # ------------------------------------------------------------------ #
        print("[5] Checking unmatched_districts.log ...")
        unmatched_lines = _read_unmatched_log_lines()
        assert len(unmatched_lines) == 0, (
            f"Expected zero unmatched district lines but found {len(unmatched_lines)}:\n"
            + "\n".join(unmatched_lines[:10])
        )
        print(f"    unmatched_districts.log is empty (or does not exist). PASS")

        # ------------------------------------------------------------------ #
        # 6. Assert each table has rows with non-NULL lgd_code
        # ------------------------------------------------------------------ #
        print("[6] Asserting data tables have rows with valid lgd_codes ...")

        elec_count = _assert_table_has_rows(conn, "elections")
        _assert_no_null_lgd_codes(conn, "elections")
        print(f"    elections: {elec_count} rows, all lgd_code non-NULL. PASS")

        demo_count = _assert_table_has_rows(conn, "demographics")
        _assert_no_null_lgd_codes(conn, "demographics")
        print(f"    demographics: {demo_count} rows, all lgd_code non-NULL. PASS")

        crime_count = _assert_table_has_rows(conn, "crime_stats")
        # crime_stats includes zero-submission rows seeded for ALL lgd codes;
        # all rows should have non-NULL lgd_code (it is the PK part of the composite key)
        _assert_no_null_lgd_codes(conn, "crime_stats")
        print(f"    crime_stats: {crime_count} rows, all lgd_code non-NULL. PASS")

        agri_count = _assert_table_has_rows(conn, "agri_prices")
        _assert_no_null_lgd_codes(conn, "agri_prices")
        print(f"    agri_prices: {agri_count} rows, all lgd_code non-NULL. PASS")

        print("\n[Integration Test] ALL ASSERTIONS PASSED.")

    finally:
        # ------------------------------------------------------------------ #
        # 7. Teardown — drop test schema
        # ------------------------------------------------------------------ #
        print(f"[7] Dropping test schema '{schema}' ...")
        try:
            _drop_test_schema(conn, schema)
            print("    Schema dropped. Cleanup complete.")
        except Exception as exc:  # noqa: BLE001
            print(f"    [WARN] Schema cleanup failed: {exc}")
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# Pytest entry point
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def database_url():
    """Provide DATABASE_URL for pytest; skip module if not set."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL not set — skipping integration tests")
    return url


def test_full_ingestion_pipeline(database_url):
    """End-to-end integration test: migrations → seed → ingest → assert zero unmatched.

    Requires a live PostgreSQL instance pointed to by DATABASE_URL.
    Creates a temporary schema for full isolation; tears it down on exit.
    """
    run_integration_test(database_url=database_url)


# ---------------------------------------------------------------------------
# Standalone __main__ entry point
# ---------------------------------------------------------------------------


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Run the india-pulse ingestion integration test against a PostgreSQL database."
    )
    parser.add_argument(
        "--database-url",
        default=None,
        help="PostgreSQL connection string (default: DATABASE_URL env var)",
    )
    args = parser.parse_args()

    try:
        run_integration_test(database_url=args.database_url)
        sys.exit(0)
    except AssertionError as exc:
        print(f"\n[FAIL] Assertion failed: {exc}", file=sys.stderr)
        sys.exit(1)
    except RuntimeError as exc:
        print(f"\n[ERROR] {exc}", file=sys.stderr)
        sys.exit(2)
    except KeyboardInterrupt:
        print("\nAborted by user.", file=sys.stderr)
        sys.exit(130)
    except Exception as exc:  # noqa: BLE001
        print(f"\n[FATAL] {type(exc).__name__}: {exc}", file=sys.stderr)
        import traceback
        traceback.print_exc()
        sys.exit(1)
