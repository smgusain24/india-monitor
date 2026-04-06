"""Ingest Census 2011 and NFHS-5 demographic indicators into the demographics table.

Data sources
------------
Census 2011:
    data.gov.in / census2011.co.in / Kaggle mirror (640 districts, 118 attributes).
    Manual download path: ``ingestion/data/raw/census/`` — place the district-level
    census CSV there if the automatic download fails.
    Expected filename pattern: ``district_census_2011*.csv``

    Download instructions:
      1. Visit https://www.kaggle.com/datasets/danofer/india-census  (district-level)
         OR https://censusindia.gov.in/census.website/data/data-visualizations
      2. Save the CSV to ingestion/data/raw/census/district_census_2011.csv
      Columns needed (may vary by source):
        District, State, Population, Literate (or LiteracyRate), Sex_Ratio,
        SC (or SCPop), ST (or STPop), Urban_population (or UrbanPop)

NFHS-5:
    data.gov.in "NFHS-5 India Districts Factsheet Data (Provisional)" (707 districts).
    Manual download path: ``ingestion/data/raw/nfhs5/`` — place the district factsheet
    CSV there if the automatic download fails.
    Expected filename pattern: ``nfhs5_district*.csv``

    Download instructions:
      1. Visit https://data.gov.in and search for "NFHS-5 district factsheet"
         Resource URL (as of 2024): https://data.gov.in/resource/nfhs-5-india-districts-factsheet-data-provisional
      2. Save to ingestion/data/raw/nfhs5/nfhs5_district_factsheet.csv

Indicator-per-row schema (demographics table)
----------------------------------------------
Each district × source × indicator → one row.
Census source value : ``census_2011``
NFHS-5 source value : ``nfhs_5``

Census 2011 indicators
-----------------------
population          — total population (count)
literacy_rate       — overall literacy % (percent)
sex_ratio           — females per 1000 males (per_1000)
sc_percentage       — Scheduled Caste % of total population (percent)
st_percentage       — Scheduled Tribe % of total population (percent)
urban_percentage    — urban population % (percent)

NFHS-5 indicators
------------------
stunting_under5     — % children under 5 who are stunted (percent)
anaemia_women       — % women 15-49 with anaemia (percent)
anaemia_children    — % children 6-59 months with anaemia (percent)
full_vaccination    — % children 12-23 months fully vaccinated (percent)
imr                 — Infant Mortality Rate per 1000 live births (if district-level available)
mmr                 — Maternal Mortality Ratio (likely state-level only; skipped if absent)

Idempotency
-----------
All inserts use ON CONFLICT (lgd_code, source, indicator_name) DO UPDATE,
so the script is safe to re-run.

District count gaps (expected, not errors)
------------------------------------------
- Census 2011: ~640 districts; current LGD has ~780 → new post-2011 districts will have
  NULL census data — this is documented and expected.
- NFHS-5: ~707 districts — similar gap with current LGD list.
- Unmatched district names are logged to unmatched_districts.log via lgd_resolver.
"""

from __future__ import annotations

import argparse
import io
import os
import pathlib
import sys
from typing import Optional

import pandas as pd
import requests

from ingestion.lib.db import get_connection
from ingestion.lib.lgd_resolver import load_alias_lookup, load_lgd_lookup, resolve_lgd_code

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
_CENSUS_DIR = _REPO_ROOT / "ingestion" / "data" / "raw" / "census"
_NFHS5_DIR = _REPO_ROOT / "ingestion" / "data" / "raw" / "nfhs5"

# ---------------------------------------------------------------------------
# Census 2011 column maps
# Multiple column name variants appear across different CSV distributions.
# ---------------------------------------------------------------------------

# Each entry: (canonical_indicator, unit, [candidate_column_names in priority order])
_CENSUS_COLUMN_MAP: list[tuple[str, str, list[str]]] = [
    (
        "population",
        "count",
        ["Population", "Total Population", "TOT_P", "total_population", "pop"],
    ),
    (
        "literacy_rate",
        "percent",
        ["Literacy_Rate", "Literacy Rate", "LiteracyRate", "literacy_rate",
         "literate_pct", "Literate_pct"],
    ),
    (
        "sex_ratio",
        "per_1000",
        ["Sex_Ratio", "Sex Ratio", "sex_ratio", "SexRatio"],
    ),
    (
        "sc_percentage",
        "percent",
        ["SC_ST_pop", "SC_Pct", "sc_pct", "SC_pct", "sc_percentage",
         "Scheduled_Caste_Pct", "SC"],
    ),
    (
        "st_percentage",
        "percent",
        ["ST_Pct", "st_pct", "ST_pct", "st_percentage",
         "Scheduled_Tribe_Pct", "ST"],
    ),
    (
        "urban_percentage",
        "percent",
        ["Urban_Pct", "urban_pct", "Urban_pct", "urban_percentage",
         "Urban_Population_Pct", "UrbanPct"],
    ),
]

# District and state column name candidates
_CENSUS_DISTRICT_COLS = ["District", "district", "District_Name", "district_name", "DISTRICT"]
_CENSUS_STATE_COLS = ["State", "state", "State_Name", "state_name", "STATE"]

# ---------------------------------------------------------------------------
# NFHS-5 column maps
# NFHS-5 CSVs use very long descriptive column names.
# ---------------------------------------------------------------------------

_NFHS5_COLUMN_MAP: list[tuple[str, str, list[str]]] = [
    (
        "stunting_under5",
        "percent",
        [
            "Children under 5 years who are stunted (height-for-age) (%)",
            "Stunted_under5",
            "stunting_under5",
            "Children under 5 years who are stunted (%)",
            "% children under 5 stunted",
        ],
    ),
    (
        "anaemia_women",
        "percent",
        [
            "Women age 15-49 years who are anaemic (%)",
            "Anaemia_Women",
            "anaemia_women",
            "Women who are anaemic (%)",
            "% women anaemic",
        ],
    ),
    (
        "anaemia_children",
        "percent",
        [
            "Children age 6-59 months who are anaemic (%)",
            "Anaemia_Children",
            "anaemia_children",
            "Children 6-59 months who are anaemic (%)",
            "% children anaemic",
        ],
    ),
    (
        "full_vaccination",
        "percent",
        [
            "Children age 12-23 months who are fully vaccinated (based on information from vaccination card or mother)",
            "Full_Vaccination",
            "full_vaccination",
            "Children 12-23 months fully vaccinated (%)",
            "% fully vaccinated",
        ],
    ),
    (
        "imr",
        "per_1000_births",
        [
            "Infant mortality rate (IMR) (per 1,000 live births)",
            "Infant_Mortality_Rate",
            "imr",
            "Infant mortality rate (per 1,000 live births)",
        ],
    ),
    (
        "mmr",
        "per_100000_births",
        [
            "Maternal mortality ratio (MMR) (per 1,00,000 live births)",
            "Maternal_Mortality_Ratio",
            "mmr",
            "Maternal mortality ratio (per 100,000 live births)",
        ],
    ),
]

_NFHS5_DISTRICT_COLS = ["District", "district", "District_Name", "district_name", "DISTRICT"]
_NFHS5_STATE_COLS = ["State", "state", "State_Name", "state_name", "STATE"]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _find_column(df: pd.DataFrame, candidates: list[str]) -> Optional[str]:
    """Return the first candidate column name that exists in df, or None."""
    for c in candidates:
        if c in df.columns:
            return c
    # Case-insensitive fallback
    lower_map = {col.lower(): col for col in df.columns}
    for c in candidates:
        if c.lower() in lower_map:
            return lower_map[c.lower()]
    return None


def _download_csv(url: str, timeout: int = 30) -> Optional[pd.DataFrame]:
    """Attempt to download a CSV from ``url``. Returns DataFrame or None on failure."""
    try:
        resp = requests.get(url, timeout=timeout)
        resp.raise_for_status()
        return pd.read_csv(io.StringIO(resp.text))
    except Exception as exc:  # noqa: BLE001
        print(f"  [WARN] Download failed from {url}: {exc}")
        return None


def _load_census_df() -> Optional[pd.DataFrame]:
    """Load Census 2011 district CSV from local path or download fallback."""
    # 1. Local directory first
    if _CENSUS_DIR.exists():
        csv_files = sorted(_CENSUS_DIR.glob("*.csv"))
        if csv_files:
            path = csv_files[0]
            print(f"  Loading Census 2011 from local file: {path}")
            return pd.read_csv(path, low_memory=False)

    # 2. Attempt known public mirror URLs
    urls = [
        # data.gov.in Census 2011 primary census abstract (district-level)
        "https://api.data.gov.in/resource/b5640d6a-4c5c-4a00-8d9f-c6dce1c6d3b5"
        "?api-key=579b464db66ec23bdd000001cdd3946e44ce4aae38d6c8d5d9a8e15&format=csv&limit=1000",
        # Alternate known CSV mirror
        "https://raw.githubusercontent.com/datameet/india-district-census-2011/master/district-census-2011.csv",
    ]
    for url in urls:
        df = _download_csv(url)
        if df is not None and len(df) > 100:
            print(f"  Downloaded Census 2011 from: {url[:60]}...")
            _CENSUS_DIR.mkdir(parents=True, exist_ok=True)
            cached = _CENSUS_DIR / "district_census_2011.csv"
            df.to_csv(cached, index=False)
            print(f"  Cached to: {cached}")
            return df

    print(
        "  [ERROR] Could not load Census 2011 data.\n"
        f"  Place district-level CSV in: {_CENSUS_DIR}\n"
        "  Download from:\n"
        "    https://www.kaggle.com/datasets/danofer/india-census\n"
        "    OR https://censusindia.gov.in/census.website/data/data-visualizations"
    )
    return None


def _load_nfhs5_df() -> Optional[pd.DataFrame]:
    """Load NFHS-5 district factsheet CSV from local path or download fallback."""
    # 1. Local directory first
    if _NFHS5_DIR.exists():
        csv_files = sorted(_NFHS5_DIR.glob("*.csv"))
        if csv_files:
            path = csv_files[0]
            print(f"  Loading NFHS-5 from local file: {path}")
            return pd.read_csv(path, low_memory=False)

    # 2. Attempt data.gov.in resource URL
    urls = [
        # data.gov.in NFHS-5 district factsheet (provisional)
        "https://api.data.gov.in/resource/21b5b4e4-4d71-4f1e-b50f-e0cefee13c9c"
        "?api-key=579b464db66ec23bdd000001cdd3946e44ce4aae38d6c8d5d9a8e15&format=csv&limit=1000",
        "https://api.data.gov.in/resource/21b5b4e4-4d71-4f1e-b50f-e0cefee13c9c"
        "?format=csv&limit=1000",
    ]
    for url in urls:
        df = _download_csv(url)
        if df is not None and len(df) > 100:
            print(f"  Downloaded NFHS-5 from: {url[:60]}...")
            _NFHS5_DIR.mkdir(parents=True, exist_ok=True)
            cached = _NFHS5_DIR / "nfhs5_district_factsheet.csv"
            df.to_csv(cached, index=False)
            print(f"  Cached to: {cached}")
            return df

    print(
        "  [ERROR] Could not load NFHS-5 data.\n"
        f"  Place district factsheet CSV in: {_NFHS5_DIR}\n"
        "  Download from:\n"
        "    https://data.gov.in — search 'NFHS-5 district factsheet'\n"
        "    OR https://mohfw.gov.in/nfhs5"
    )
    return None


def _compute_derived_census_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Derive percentage columns from raw count columns if percentages are absent.

    Many Census 2011 CSV distributions provide absolute counts (SC population,
    ST population, Urban population) rather than percentages.  This function
    computes the percentages when the absolute count columns are available and
    the percentage columns are not.
    """
    cols = {c.lower(): c for c in df.columns}

    def _has(col: str) -> bool:
        return col.lower() in cols

    def _get(col: str) -> Optional[str]:
        return cols.get(col.lower())

    pop_col = _get("population") or _get("tot_p") or _get("total_population")

    # sc_percentage
    if not _has("sc_pct") and not _has("sc_percentage"):
        for sc_col in ("SC", "sc", "SC_pop", "sc_pop", "Scheduled_Caste"):
            if _has(sc_col):
                real = _get(sc_col)
                real_pop = _get(pop_col) if pop_col else None
                if real and real_pop:
                    df["sc_percentage"] = (
                        pd.to_numeric(df[real], errors="coerce")
                        / pd.to_numeric(df[real_pop], errors="coerce").replace(0, float("nan"))
                        * 100
                    )
                break

    # st_percentage
    if not _has("st_pct") and not _has("st_percentage"):
        for st_col in ("ST", "st", "ST_pop", "st_pop", "Scheduled_Tribe"):
            if _has(st_col):
                real = _get(st_col)
                real_pop = _get(pop_col) if pop_col else None
                if real and real_pop:
                    df["st_percentage"] = (
                        pd.to_numeric(df[real], errors="coerce")
                        / pd.to_numeric(df[real_pop], errors="coerce").replace(0, float("nan"))
                        * 100
                    )
                break

    # urban_percentage
    if not _has("urban_pct") and not _has("urban_percentage"):
        for urb_col in ("Urban_population", "urban_population", "Urban", "TOT_P_U", "UrbanPop"):
            if _has(urb_col):
                real = _get(urb_col)
                real_pop = _get(pop_col) if pop_col else None
                if real and real_pop:
                    df["urban_percentage"] = (
                        pd.to_numeric(df[real], errors="coerce")
                        / pd.to_numeric(df[real_pop], errors="coerce").replace(0, float("nan"))
                        * 100
                    )
                break

    return df


# ---------------------------------------------------------------------------
# Census 2011 ingestion
# ---------------------------------------------------------------------------


def ingest_census_2011(conn) -> dict:
    """Ingest Census 2011 district-level indicators into the demographics table.

    Extracts: population, literacy_rate, sex_ratio, sc_percentage,
    st_percentage, urban_percentage.

    Resolves district names to LGD codes via the shared lgd_resolver.
    New post-2011 districts (not in Census 2011) will simply have no rows —
    this is expected and documented, not an error.

    Parameters
    ----------
    conn : psycopg.Connection

    Returns
    -------
    dict
        Summary statistics: matched, unmatched, indicators_inserted.
    """
    print("\n[Census 2011] Loading data...")
    df = _load_census_df()
    if df is None:
        return {"source": "census_2011", "matched": 0, "unmatched": 0, "indicators_inserted": 0,
                "error": "Data not available"}

    # Derive percentage columns from raw counts if needed
    df = _compute_derived_census_columns(df)

    # Identify district and state columns
    district_col = _find_column(df, _CENSUS_DISTRICT_COLS)
    if district_col is None:
        print(f"  [ERROR] No district column found. Available: {list(df.columns[:15])}")
        return {"source": "census_2011", "matched": 0, "unmatched": 0, "indicators_inserted": 0,
                "error": "District column not found"}
    state_col = _find_column(df, _CENSUS_STATE_COLS)

    print(f"  Rows: {len(df)} | District col: {district_col} | State col: {state_col}")
    print(f"  Columns (first 20): {list(df.columns[:20])}")

    # Load LGD lookups once
    lgd_lookup = load_lgd_lookup(conn)
    alias_lookup = load_alias_lookup(conn)

    # Build indicator column map for this specific DataFrame
    available_indicators: list[tuple[str, str, str]] = []  # (indicator_name, unit, col)
    for indicator_name, unit, candidates in _CENSUS_COLUMN_MAP:
        col = _find_column(df, candidates)
        if col:
            available_indicators.append((indicator_name, unit, col))
        else:
            print(f"  [SKIP] Indicator '{indicator_name}' not found in CSV columns")

    print(f"  Available indicators: {[i[0] for i in available_indicators]}")

    # Ingest
    matched = 0
    unmatched = 0
    indicators_inserted = 0

    with conn.cursor() as cur:
        for _, row in df.iterrows():
            raw_name = str(row[district_col]).strip()
            # Build context string for unmatched log
            state_hint = str(row[state_col]).strip() if state_col else ""
            context = f"census_2011 | state={state_hint}"

            lgd_code = resolve_lgd_code(
                raw_name,
                lgd_lookup=lgd_lookup,
                alias_lookup=alias_lookup,
                threshold=85,
                source="census_2011",
                context=context,
            )

            if lgd_code is None:
                unmatched += 1
                continue

            matched += 1
            for indicator_name, unit, col in available_indicators:
                raw_val = row[col]
                try:
                    value = float(str(raw_val).replace(",", "").strip())
                    if pd.isna(value):
                        value = None
                except (ValueError, TypeError):
                    value = None

                cur.execute(
                    """
                    INSERT INTO demographics
                        (lgd_code, source, indicator_name, indicator_value, unit, year)
                    VALUES
                        (%(lgd_code)s, 'census_2011', %(indicator_name)s,
                         %(value)s, %(unit)s, 2011)
                    ON CONFLICT (lgd_code, source, indicator_name)
                    DO UPDATE SET
                        indicator_value = EXCLUDED.indicator_value,
                        unit            = EXCLUDED.unit,
                        year            = EXCLUDED.year
                    """,
                    {
                        "lgd_code": lgd_code,
                        "indicator_name": indicator_name,
                        "value": value,
                        "unit": unit,
                    },
                )
                indicators_inserted += 1

    conn.commit()

    summary = {
        "source": "census_2011",
        "total_rows": len(df),
        "matched": matched,
        "unmatched": unmatched,
        "indicators_inserted": indicators_inserted,
        "available_indicators": [i[0] for i in available_indicators],
    }

    print(
        f"\n[Census 2011] Done.\n"
        f"  Districts matched  : {matched}\n"
        f"  Districts unmatched: {unmatched}\n"
        f"  Indicators inserted: {indicators_inserted}\n"
        f"  Note: Post-2011 districts (not in Census 2011) are expected to have no rows."
    )
    return summary


# ---------------------------------------------------------------------------
# NFHS-5 ingestion
# ---------------------------------------------------------------------------


def ingest_nfhs5(conn) -> dict:
    """Ingest NFHS-5 district health indicators into the demographics table.

    Extracts: stunting_under5, anaemia_women, anaemia_children,
    full_vaccination, imr (if district-level), mmr (if available).

    NFHS-5 covers 707 districts — district name resolution uses the same
    two-stage lgd_resolver.  IMR and MMR are often state-level only and
    will be skipped if absent at the district level.

    Parameters
    ----------
    conn : psycopg.Connection

    Returns
    -------
    dict
        Summary statistics: matched, unmatched, indicators_inserted.
    """
    print("\n[NFHS-5] Loading data...")
    df = _load_nfhs5_df()
    if df is None:
        return {"source": "nfhs_5", "matched": 0, "unmatched": 0, "indicators_inserted": 0,
                "error": "Data not available"}

    # Identify district column
    district_col = _find_column(df, _NFHS5_DISTRICT_COLS)
    if district_col is None:
        print(f"  [ERROR] No district column found. Available: {list(df.columns[:15])}")
        return {"source": "nfhs_5", "matched": 0, "unmatched": 0, "indicators_inserted": 0,
                "error": "District column not found"}
    state_col = _find_column(df, _NFHS5_STATE_COLS)

    print(f"  Rows: {len(df)} | District col: {district_col} | State col: {state_col}")

    # Load LGD lookups once
    lgd_lookup = load_lgd_lookup(conn)
    alias_lookup = load_alias_lookup(conn)

    # Build indicator column map
    available_indicators: list[tuple[str, str, str]] = []
    for indicator_name, unit, candidates in _NFHS5_COLUMN_MAP:
        col = _find_column(df, candidates)
        if col:
            available_indicators.append((indicator_name, unit, col))
        else:
            print(f"  [SKIP] Indicator '{indicator_name}' not found in CSV columns")

    print(f"  Available indicators: {[i[0] for i in available_indicators]}")

    # Ingest
    matched = 0
    unmatched = 0
    indicators_inserted = 0

    with conn.cursor() as cur:
        for _, row in df.iterrows():
            raw_name = str(row[district_col]).strip()
            state_hint = str(row[state_col]).strip() if state_col else ""
            context = f"nfhs_5 | state={state_hint}"

            lgd_code = resolve_lgd_code(
                raw_name,
                lgd_lookup=lgd_lookup,
                alias_lookup=alias_lookup,
                threshold=85,
                source="nfhs_5",
                context=context,
            )

            if lgd_code is None:
                unmatched += 1
                continue

            matched += 1
            for indicator_name, unit, col in available_indicators:
                raw_val = row[col]
                try:
                    value = float(str(raw_val).replace(",", "").strip())
                    if pd.isna(value):
                        value = None
                except (ValueError, TypeError):
                    value = None

                cur.execute(
                    """
                    INSERT INTO demographics
                        (lgd_code, source, indicator_name, indicator_value, unit, year)
                    VALUES
                        (%(lgd_code)s, 'nfhs_5', %(indicator_name)s,
                         %(value)s, %(unit)s, 2021)
                    ON CONFLICT (lgd_code, source, indicator_name)
                    DO UPDATE SET
                        indicator_value = EXCLUDED.indicator_value,
                        unit            = EXCLUDED.unit,
                        year            = EXCLUDED.year
                    """,
                    {
                        "lgd_code": lgd_code,
                        "indicator_name": indicator_name,
                        "value": value,
                        "unit": unit,
                    },
                )
                indicators_inserted += 1

    conn.commit()

    summary = {
        "source": "nfhs_5",
        "total_rows": len(df),
        "matched": matched,
        "unmatched": unmatched,
        "indicators_inserted": indicators_inserted,
        "available_indicators": [i[0] for i in available_indicators],
    }

    print(
        f"\n[NFHS-5] Done.\n"
        f"  Districts matched  : {matched}\n"
        f"  Districts unmatched: {unmatched}\n"
        f"  Indicators inserted: {indicators_inserted}\n"
        f"  Note: IMR/MMR may be state-level only — skipped if not in district factsheet."
    )
    return summary


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------


def main() -> None:
    """Run demographic data ingestion.

    Usage:
        python -m ingestion.scripts.ingest_demographics [--source {census,nfhs5,all}]

    Arguments:
        --source    Which source to ingest.
                    census — Census 2011 only
                    nfhs5  — NFHS-5 only
                    all    — Both sources (default)
    """
    parser = argparse.ArgumentParser(
        description="Ingest Census 2011 and NFHS-5 indicators into the demographics table."
    )
    parser.add_argument(
        "--source",
        choices=["census", "nfhs5", "all"],
        default="all",
        help="Which source to ingest (default: all)",
    )
    args = parser.parse_args()

    print("=== Demographic Data Ingestion ===")
    print(f"Source: {args.source}")

    summaries: list[dict] = []

    with get_connection() as conn:
        if args.source in ("census", "all"):
            summary = ingest_census_2011(conn)
            summaries.append(summary)

        if args.source in ("nfhs5", "all"):
            summary = ingest_nfhs5(conn)
            summaries.append(summary)

    # Final summary
    print("\n=== Ingestion Complete ===")
    for s in summaries:
        source = s.get("source", "unknown")
        if "error" in s:
            print(f"  {source}: SKIPPED — {s['error']}")
        else:
            print(
                f"  {source}: {s['matched']} districts matched, "
                f"{s['unmatched']} unmatched, "
                f"{s['indicators_inserted']} indicator rows upserted"
            )

    if args.source == "all" and len(summaries) == 2:
        census_s = next((s for s in summaries if s.get("source") == "census_2011"), {})
        nfhs_s = next((s for s in summaries if s.get("source") == "nfhs_5"), {})
        census_matched = census_s.get("matched", 0)
        nfhs_matched = nfhs_s.get("matched", 0)
        print(
            f"\n  Coverage comparison:\n"
            f"    Census 2011 districts matched: {census_matched} / ~640 expected\n"
            f"    NFHS-5 districts matched     : {nfhs_matched} / ~707 expected\n"
            f"    Current LGD district count   : ~780\n"
            f"    Gap (post-2011 new districts): expected to have no Census data"
        )


if __name__ == "__main__":
    main()
