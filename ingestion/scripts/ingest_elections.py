"""Ingest Lok Sabha and Vidhan Sabha election results into the elections table.

Data source strategy
--------------------
Primary:  Lok Dhaba (TCPD, Ashoka University) — pre-cleaned CSVs from 1962 onwards
          covering both Lok Sabha and Vidhan Sabha.  Available at:
          https://tcpd.ashoka.edu.in/lok-dhaba/
          The website requires an account / browser interaction to download.
          **Manual download required:** save the CSV files to:
            ingestion/data/raw/elections/lok_dhaba_ls.csv   (Lok Sabha)
            ingestion/data/raw/elections/lok_dhaba_vs.csv   (Vidhan Sabha)
          Then run this script with --source local.

Fallback:  If a 2024 Lok Sabha CSV is present at
           ingestion/data/raw/elections/eci_2024_ls.csv it is merged in after
           Lok Dhaba loading (ECI released structured CSVs for 2024 at
           elections24.eci.gov.in).

Constituency-to-district mapping (CRITICAL — see RESEARCH.md Pitfall 4)
------------------------------------------------------------------------
Lok Sabha constituency boundaries do NOT align 1-to-1 with administrative
districts.  A constituency may span multiple districts; a district may contain
multiple constituencies.

Resolution approach (in order):
  1. Lok Dhaba includes a ``Constituency_Key`` / ``District`` column in some
     dataset versions — use it directly when present.
  2. Fuzzy-match the constituency name against district names via lgd_resolver.
     This is an approximation documented in schema comments.
  3. Strip common suffixes (`` (SC)``, `` (ST)``, `` (GEN)``) before matching.

This approximation means some election rows will be associated with the
"closest-named" district rather than the exact administrative boundary.
Where Lok Dhaba provides an explicit district column this is used instead.

Usage
-----
    python -m ingestion.scripts.ingest_elections [--source local] [--year-from 1977] [--year-to 2024] [--dry-run]

Environment
-----------
    DATABASE_URL — loaded from .env or environment (see ingestion/lib/db.py)
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Optional

import pandas as pd

# ---------------------------------------------------------------------------
# Local import resolution — allow running as a module from repo root
# ---------------------------------------------------------------------------
try:
    from ingestion.lib.db import get_connection
    from ingestion.lib.lgd_resolver import (
        batch_resolve,
        load_alias_lookup,
        load_lgd_lookup,
        resolve_lgd_code,
    )
    from ingestion.lib.unmatched_log import log_unmatched
except ModuleNotFoundError:
    # Fallback: add repo root to path (useful during ad-hoc testing)
    repo_root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(repo_root))
    from ingestion.lib.db import get_connection
    from ingestion.lib.lgd_resolver import (
        batch_resolve,
        load_alias_lookup,
        load_lgd_lookup,
        resolve_lgd_code,
    )
    from ingestion.lib.unmatched_log import log_unmatched

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

RAW_DIR = Path(__file__).resolve().parents[2] / "ingestion" / "data" / "raw" / "elections"

# Lok Dhaba column names vary between dataset versions.
# Map all known variants to our internal canonical names.
# Each value is a list of possible source column names (tried in order).
LOK_DHABA_COLUMN_MAP: dict[str, list[str]] = {
    "constituency_name": ["Constituency_Name", "constituency_name", "CONSTITUENCY"],
    "candidate_name": ["Candidate", "candidate_name", "CANDIDATE", "cand_name"],
    "party": ["Party", "party", "PARTY", "party_abbreviation"],
    "votes": ["Votes", "votes", "VOTES", "Total_Votes", "total_votes"],
    "vote_share": ["Vote_Share_Percentage", "vote_share", "VOTE_SHARE", "voteShare"],
    "margin": ["Margin", "margin", "MARGIN"],
    "position": ["Position", "position", "POSITION", "Cand_Type"],
    "turnout": ["Turnout_Percentage", "turnout", "TURNOUT", "Electors_Turnout_Percentage"],
    "state_name": ["State_Name", "state_name", "STATE", "State"],
    "year": ["Year", "year", "YEAR", "Election_Year"],
    "district": ["District_Name", "district_name", "DISTRICT", "District", "district"],
    "total_votes_polled": ["Total_Votes_Polled", "total_valid_votes", "Total_Valid_Votes"],
    "total_electors": ["Total_Electors", "total_electors", "Electors"],
}

# ECI 2024 column name mapping (ECI CSV format differs from Lok Dhaba)
ECI_2024_COLUMN_MAP: dict[str, list[str]] = {
    "constituency_name": ["Constituency Name", "constituency_name", "CONSTITUENCY"],
    "candidate_name": ["Candidate Name", "Candidate", "candidate_name"],
    "party": ["Party", "party", "Party Abbreviation"],
    "votes": ["Total Votes", "Votes", "votes"],
    "vote_share": ["% of Votes", "Vote Share", "vote_share"],
    "position": ["Position", "position"],
    "state_name": ["State", "state_name", "State Name"],
    "district": ["District", "district_name", "District Name"],
    "total_votes_polled": ["Total Votes Polled", "Total Valid Votes"],
    "total_electors": ["Total Electors", "Electors"],
}

# Constituency suffix patterns to strip before name matching
# e.g. "BANGALORE NORTH (GEN)" → "BANGALORE NORTH"
CONSTITUENCY_SUFFIX_RE = re.compile(
    r"\s*\((SC|ST|GEN|OBC|GENERAL|SCHEDULE[D]?\s*CASTE|SCHEDULE[D]?\s*TRIBE)\)\s*$",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Column resolution helpers
# ---------------------------------------------------------------------------


def _find_column(df: pd.DataFrame, candidates: list[str]) -> Optional[str]:
    """Return the first column name from *candidates* present in *df*, or None."""
    for name in candidates:
        if name in df.columns:
            return name
    return None


def _resolve_column(df: pd.DataFrame, canonical: str, candidates: list[str]) -> pd.Series:
    """Extract a column from df using the first matching candidate name.

    Returns an empty Series of NaN if no candidate matches.
    """
    col = _find_column(df, candidates)
    if col:
        return df[col]
    # Return a NaN column so downstream code can handle gracefully
    return pd.Series([pd.NA] * len(df), index=df.index, name=canonical)


# ---------------------------------------------------------------------------
# CSV loading
# ---------------------------------------------------------------------------


def load_lok_dhaba_csv(path: Path, election_type: str) -> pd.DataFrame:
    """Load a Lok Dhaba CSV and normalise column names.

    Parameters
    ----------
    path : Path
        Local CSV file path.
    election_type : str
        'LS' or 'VS' — written into the returned DataFrame as ``election_type``.

    Returns
    -------
    pd.DataFrame with canonical column names.
    """
    print(f"  Loading {election_type} data from {path} ...", flush=True)
    try:
        df = pd.read_csv(path, encoding="utf-8", low_memory=False)
    except UnicodeDecodeError:
        # Some older Lok Dhaba exports use Windows-1252
        df = pd.read_csv(path, encoding="cp1252", low_memory=False)

    print(f"    Raw shape: {df.shape[0]} rows × {df.shape[1]} columns")

    col_map = LOK_DHABA_COLUMN_MAP
    normalised = pd.DataFrame()
    for canonical, candidates in col_map.items():
        normalised[canonical] = _resolve_column(df, canonical, candidates)

    normalised["election_type"] = election_type
    return normalised


def load_eci_2024_csv(path: Path) -> pd.DataFrame:
    """Load ECI 2024 Lok Sabha CSV and normalise column names.

    ECI released structured CSVs for the 2024 general election at
    elections24.eci.gov.in — column names differ from Lok Dhaba format.
    """
    print(f"  Loading ECI 2024 data from {path} ...", flush=True)
    try:
        df = pd.read_csv(path, encoding="utf-8", low_memory=False)
    except UnicodeDecodeError:
        df = pd.read_csv(path, encoding="cp1252", low_memory=False)

    print(f"    Raw shape: {df.shape[0]} rows × {df.shape[1]} columns")

    normalised = pd.DataFrame()
    for canonical, candidates in ECI_2024_COLUMN_MAP.items():
        normalised[canonical] = _resolve_column(df, canonical, candidates)

    normalised["election_type"] = "LS"
    normalised["year"] = 2024
    # margin is not directly in ECI CSV — we compute it later
    normalised["margin"] = pd.NA
    normalised["vote_share"] = _resolve_column(df, "vote_share", ECI_2024_COLUMN_MAP["vote_share"])
    return normalised


# ---------------------------------------------------------------------------
# Data cleaning and normalisation
# ---------------------------------------------------------------------------


def clean_dataframe(df: pd.DataFrame, year_from: int, year_to: int) -> pd.DataFrame:
    """Apply cleaning steps common to both LS and VS data.

    Steps
    -----
    1. Convert year, votes, vote_share, turnout to numeric — coerce errors to NaN.
    2. Filter to [year_from, year_to].
    3. Compute is_winner from position column (if available).
    4. Compute margin per (constituency, year) if not already present.
    5. Normalise turnout: if values > 1.0 treat as percentages; if ≤ 1.0 multiply by 100.
    6. Drop rows with missing constituency_name or candidate_name.
    7. Compute turnout from total_votes_polled / total_electors if turnout column is absent.
    """
    # --- numeric coercion ---
    for col in ["year", "votes", "vote_share", "turnout", "margin",
                "total_votes_polled", "total_electors"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    # --- year filter ---
    df = df.dropna(subset=["year"]).copy()
    df["year"] = df["year"].astype(int)
    df = df[(df["year"] >= year_from) & (df["year"] <= year_to)].copy()

    if df.empty:
        return df

    # --- is_winner from position (1 = winner in Lok Dhaba convention) ---
    if "position" in df.columns:
        df["is_winner"] = df["position"].apply(
            lambda p: True if str(p).strip() in ("1", "1.0", "winner", "WINNER") else False
        )
    else:
        # Derive is_winner: highest-votes row in each (constituency, year, election_type)
        df["is_winner"] = False
        group_cols = ["constituency_name", "year", "election_type"]
        group_cols = [c for c in group_cols if c in df.columns]
        if group_cols:
            idx_max = df.groupby(group_cols)["votes"].idxmax()
            df.loc[idx_max.dropna(), "is_winner"] = True

    # --- compute margin if absent or all-NaN ---
    if "margin" not in df.columns or df["margin"].isna().all():
        # margin = winner_votes - runner_up_votes per (constituency, year, election_type)
        group_cols = ["constituency_name", "year", "election_type"]
        group_cols = [c for c in group_cols if c in df.columns]
        if group_cols:
            def compute_margin(grp: pd.DataFrame) -> pd.Series:
                """Return series with margin filled for winner row; NaN elsewhere."""
                votes_sorted = grp["votes"].sort_values(ascending=False).dropna()
                if len(votes_sorted) >= 2:
                    margin_val = int(votes_sorted.iloc[0] - votes_sorted.iloc[1])
                elif len(votes_sorted) == 1:
                    margin_val = 0
                else:
                    margin_val = pd.NA
                # Set margin only on the winner row; others get NaN (not stored)
                result = pd.Series(pd.NA, index=grp.index)
                winner_idx = grp["is_winner"] & grp["votes"].notna()
                result[winner_idx] = margin_val
                return result

            df["margin"] = df.groupby(group_cols, group_keys=False).apply(compute_margin)

    # --- turnout normalisation ---
    if "turnout" in df.columns:
        # If values exceed 1.0 they are already percentages; if all ≤ 1.0 scale up
        valid_turnout = df["turnout"].dropna()
        if len(valid_turnout) > 0 and valid_turnout.max() <= 1.0:
            df["turnout"] = df["turnout"] * 100.0
        # Clamp to [0, 100]
        df["turnout"] = df["turnout"].clip(lower=0, upper=100)
    elif "total_votes_polled" in df.columns and "total_electors" in df.columns:
        # Derive turnout from raw counts
        df["turnout"] = (
            df["total_votes_polled"] / df["total_electors"] * 100.0
        ).clip(lower=0, upper=100)
    else:
        df["turnout"] = pd.NA

    # --- drop rows without mandatory identity fields ---
    before = len(df)
    df = df.dropna(subset=["constituency_name", "candidate_name"]).copy()
    dropped = before - len(df)
    if dropped:
        print(f"    Dropped {dropped} rows missing constituency/candidate name", file=sys.stderr)

    # --- clean text fields ---
    for col in ["constituency_name", "candidate_name", "party", "state_name", "district"]:
        if col in df.columns:
            df[col] = df[col].astype(str).str.strip()
            df[col] = df[col].replace({"nan": pd.NA, "None": pd.NA, "": pd.NA})

    return df


# ---------------------------------------------------------------------------
# Constituency → district name extraction
# ---------------------------------------------------------------------------


def extract_district_name(row: pd.Series) -> Optional[str]:
    """Return the best district name string for LGD resolution.

    Priority:
    1. Explicit ``district`` column (from Lok Dhaba or ECI)
    2. ``state_name`` — too coarse, skip
    3. Stripped constituency name (remove reservation suffix)
    """
    district_val = row.get("district", pd.NA)
    if pd.notna(district_val) and str(district_val).strip() not in ("", "nan", "None"):
        return str(district_val).strip()

    # Fall back to constituency name with suffix stripped
    cname = row.get("constituency_name", pd.NA)
    if pd.isna(cname):
        return None
    cname = str(cname).strip()
    cname = CONSTITUENCY_SUFFIX_RE.sub("", cname).strip()
    return cname if cname else None


# ---------------------------------------------------------------------------
# LGD resolution
# ---------------------------------------------------------------------------


def resolve_lgd_codes(
    df: pd.DataFrame,
    lgd_lookup: dict[str, int],
    alias_lookup: dict[str, int],
    election_type: str,
) -> tuple[pd.DataFrame, int, int]:
    """Add lgd_code column to df; return (df_with_lgd, resolved_count, skipped_count).

    For each row the district name is extracted via :func:`extract_district_name`,
    then passed through the two-stage resolver.  Rows with None lgd_code are kept
    in the returned DataFrame with lgd_code = pd.NA — the INSERT step will skip them.

    Constituency-to-district mapping approximation:
        Lok Sabha and Vidhan Sabha constituencies do not align 1-to-1 with
        administrative districts (see RESEARCH.md Pitfall 4).  Where Lok Dhaba
        provides an explicit ``District`` column, that is used.  Otherwise the
        constituency name is fuzzy-matched against district names — this maps to
        the closest-named district, which may not be geographically accurate for
        multi-district constituencies.
    """
    try:
        from tqdm import tqdm  # type: ignore[import]
        iterator = tqdm(df.iterrows(), total=len(df), desc=f"  Resolving {election_type} LGD codes")
    except ImportError:
        iterator = df.iterrows()

    lgd_codes: list[Optional[int]] = []
    resolved = 0
    skipped = 0

    for _, row in iterator:
        raw_name = extract_district_name(row)
        if not raw_name:
            lgd_codes.append(None)
            skipped += 1
            continue

        code = resolve_lgd_code(
            raw_name,
            lgd_lookup=lgd_lookup,
            alias_lookup=alias_lookup,
            threshold=85,
            source="elections",
            context=f"{election_type} {row.get('year', '?')} constituency={row.get('constituency_name', '?')}",
        )
        lgd_codes.append(code)
        if code is not None:
            resolved += 1
        else:
            skipped += 1

    df = df.copy()
    df["lgd_code"] = lgd_codes
    return df, resolved, skipped


# ---------------------------------------------------------------------------
# Database insertion
# ---------------------------------------------------------------------------

UPSERT_SQL = """
INSERT INTO elections
    (lgd_code, election_type, year, constituency_name, candidate_name,
     party, votes, vote_share, margin, is_winner, turnout, state_name)
VALUES
    (%(lgd_code)s, %(election_type)s, %(year)s, %(constituency_name)s, %(candidate_name)s,
     %(party)s, %(votes)s, %(vote_share)s, %(margin)s, %(is_winner)s, %(turnout)s, %(state_name)s)
ON CONFLICT (lgd_code, election_type, year, constituency_name, candidate_name)
DO UPDATE SET
    party       = EXCLUDED.party,
    votes       = EXCLUDED.votes,
    vote_share  = EXCLUDED.vote_share,
    margin      = EXCLUDED.margin,
    is_winner   = EXCLUDED.is_winner,
    turnout     = EXCLUDED.turnout,
    state_name  = EXCLUDED.state_name
"""

# Upsert for rows without lgd_code (lgd_code is nullable in schema)
# These are kept for reference — the lgd_code FK is nullable per migrations/004.
# Rows without lgd_code do NOT satisfy the unique constraint, so they are
# inserted without ON CONFLICT deduplication (may create duplicates on re-run).
# To avoid duplicates we SKIP rows with no lgd_code per project flag-and-skip policy.


def _to_none(val) -> Optional[float | int | str | bool]:
    """Convert pandas NA / float nan to Python None for psycopg3."""
    if val is None:
        return None
    try:
        if pd.isna(val):
            return None
    except (TypeError, ValueError):
        pass
    return val


def insert_batch(conn, rows: list[dict], dry_run: bool = False) -> int:
    """Execute upsert for a batch of row dicts. Returns number of rows processed."""
    if not rows:
        return 0
    if dry_run:
        print(f"    [dry-run] Would INSERT/UPDATE {len(rows)} rows")
        return len(rows)

    with conn.cursor() as cur:
        cur.executemany(UPSERT_SQL, rows)
    conn.commit()
    return len(rows)


# ---------------------------------------------------------------------------
# Summary printing
# ---------------------------------------------------------------------------


def print_summary(
    total_raw: int,
    total_filtered: int,
    total_resolved: int,
    total_skipped: int,
    total_inserted: int,
    breakdown: list[tuple[str, int, int, int]],
) -> None:
    """Print ingestion summary to stdout."""
    print("\n" + "=" * 60)
    print("ELECTION INGESTION SUMMARY")
    print("=" * 60)
    print(f"  Raw rows loaded:     {total_raw:>8,}")
    print(f"  After year filter:   {total_filtered:>8,}")
    print(f"  LGD resolved:        {total_resolved:>8,}")
    print(f"  LGD unmatched/skip:  {total_skipped:>8,}")
    print(f"  Rows inserted/upd:   {total_inserted:>8,}")
    print()
    print(f"  {'Type':<5} {'Year':>4}  {'Resolved':>9}  {'Skipped':>8}  {'Inserted':>9}")
    print(f"  {'-'*5} {'-'*4}  {'-'*9}  {'-'*8}  {'-'*9}")
    for election_type, year, resolved, inserted in sorted(breakdown):
        print(f"  {election_type:<5} {year:>4}  {resolved:>9,}  {(resolved - inserted):>8,}  {inserted:>9,}")
    print("=" * 60)


# ---------------------------------------------------------------------------
# Main ingestion flow
# ---------------------------------------------------------------------------


def ingest(
    year_from: int = 1977,
    year_to: int = 2024,
    dry_run: bool = False,
    batch_size: int = 500,
) -> None:
    """Run the full election data ingestion pipeline.

    Parameters
    ----------
    year_from : int
        Earliest election year to ingest (inclusive). Default 1977.
    year_to : int
        Latest election year to ingest (inclusive). Default 2024.
    dry_run : bool
        If True, load and resolve data but do not write to the database.
    batch_size : int
        Number of rows per executemany call.
    """
    print(f"\nElection ingestion starting (years {year_from}–{year_to}, dry_run={dry_run})")

    # --- locate CSV files ---
    ls_path = RAW_DIR / "lok_dhaba_ls.csv"
    vs_path = RAW_DIR / "lok_dhaba_vs.csv"
    eci_2024_path = RAW_DIR / "eci_2024_ls.csv"

    # Report missing files with clear instructions
    missing = []
    for p in [ls_path, vs_path]:
        if not p.exists():
            missing.append(p)

    if missing:
        print("\n[ERROR] Required Lok Dhaba CSV files are missing:", file=sys.stderr)
        for p in missing:
            print(f"  {p}", file=sys.stderr)
        print("\nManual download required:", file=sys.stderr)
        print("  1. Go to https://tcpd.ashoka.edu.in/lok-dhaba/", file=sys.stderr)
        print("  2. Log in (free registration required)", file=sys.stderr)
        print("  3. Download Lok Sabha CSV  → save as ingestion/data/raw/elections/lok_dhaba_ls.csv", file=sys.stderr)
        print("  4. Download Vidhan Sabha CSV → save as ingestion/data/raw/elections/lok_dhaba_vs.csv", file=sys.stderr)
        print("\nFor 2024 ECI data (if not yet in Lok Dhaba):", file=sys.stderr)
        print("  5. Download from https://elections24.eci.gov.in → save as ingestion/data/raw/elections/eci_2024_ls.csv", file=sys.stderr)
        sys.exit(1)

    # --- load CSV data ---
    frames: list[pd.DataFrame] = []
    total_raw = 0

    ls_df = load_lok_dhaba_csv(ls_path, election_type="LS")
    total_raw += len(ls_df)
    frames.append(ls_df)

    vs_df = load_lok_dhaba_csv(vs_path, election_type="VS")
    total_raw += len(vs_df)
    frames.append(vs_df)

    # Optional ECI 2024 supplement (only if file present AND year_to >= 2024)
    if eci_2024_path.exists() and year_to >= 2024:
        eci_df = load_eci_2024_csv(eci_2024_path)
        # Filter out rows already in Lok Dhaba (year 2024 LS rows) to avoid duplicates
        ls_2024_exists = (ls_df["year"] == 2024).any() if "year" in ls_df.columns else False
        if not ls_2024_exists:
            total_raw += len(eci_df)
            frames.append(eci_df)
            print("  ECI 2024 supplement loaded (Lok Dhaba 2024 not detected)")
        else:
            print("  ECI 2024 supplement skipped — Lok Dhaba already has 2024 LS data")

    combined = pd.concat(frames, ignore_index=True)
    print(f"\nCombined raw rows: {total_raw:,}")

    # --- clean and filter ---
    print(f"\nCleaning data (year filter: {year_from}–{year_to}) ...")
    combined = clean_dataframe(combined, year_from=year_from, year_to=year_to)
    total_filtered = len(combined)
    print(f"  After cleaning and year filter: {total_filtered:,} rows")

    if combined.empty:
        print("  No data to ingest after filtering.", file=sys.stderr)
        return

    # --- open DB connection and load LGD lookups ---
    print("\nConnecting to database and loading LGD lookups ...")
    conn = get_connection()
    try:
        lgd_lookup = load_lgd_lookup(conn)
        alias_lookup = load_alias_lookup(conn)
        print(f"  LGD districts loaded: {len(lgd_lookup):,}")
        print(f"  Alias entries loaded: {len(alias_lookup):,}")

        # --- resolve LGD codes per election_type ---
        total_resolved = 0
        total_skipped = 0
        total_inserted = 0
        breakdown: list[tuple[str, int, int, int]] = []

        for election_type in combined["election_type"].unique():
            type_df = combined[combined["election_type"] == election_type].copy()
            print(f"\n[{election_type}] Resolving LGD codes for {len(type_df):,} rows ...")
            type_df, resolved, skipped = resolve_lgd_codes(
                type_df, lgd_lookup, alias_lookup, election_type
            )
            total_resolved += resolved
            total_skipped += skipped

            # Filter to rows with lgd_code (flag-and-skip policy)
            insertable = type_df[type_df["lgd_code"].notna()].copy()

            # Insert in batches, grouped by year for progress clarity
            for year in sorted(insertable["year"].unique()):
                year_df = insertable[insertable["year"] == year]
                rows = []
                for _, row in year_df.iterrows():
                    rows.append({
                        "lgd_code": int(row["lgd_code"]),
                        "election_type": str(row["election_type"]),
                        "year": int(row["year"]),
                        "constituency_name": _to_none(row.get("constituency_name")),
                        "candidate_name": _to_none(row.get("candidate_name")),
                        "party": _to_none(row.get("party")),
                        "votes": _to_none(row.get("votes")),
                        "vote_share": _to_none(row.get("vote_share")),
                        "margin": _to_none(row.get("margin")),
                        "is_winner": bool(row.get("is_winner", False)),
                        "turnout": _to_none(row.get("turnout")),
                        "state_name": _to_none(row.get("state_name")),
                    })

                year_resolved = len(rows)
                inserted = 0
                for i in range(0, len(rows), batch_size):
                    batch = rows[i : i + batch_size]
                    inserted += insert_batch(conn, batch, dry_run=dry_run)

                total_inserted += inserted
                breakdown.append((election_type, int(year), year_resolved, inserted))
                print(f"    {election_type} {year}: {len(rows):,} rows → {inserted:,} inserted/updated")

    finally:
        conn.close()

    # --- print summary ---
    print_summary(
        total_raw=total_raw,
        total_filtered=total_filtered,
        total_resolved=total_resolved,
        total_skipped=total_skipped,
        total_inserted=total_inserted,
        breakdown=breakdown,
    )
    if total_skipped:
        print(f"\n  Unmatched rows logged to unmatched_districts.log ({total_skipped:,} rows).")
        print("  Review the log and add new aliases via ingestion/scripts/seed_aliases.py.")


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Ingest Lok Sabha and Vidhan Sabha election results from Lok Dhaba CSVs."
    )
    parser.add_argument(
        "--year-from",
        type=int,
        default=1977,
        metavar="YEAR",
        help="Earliest election year to ingest (default: 1977)",
    )
    parser.add_argument(
        "--year-to",
        type=int,
        default=2024,
        metavar="YEAR",
        help="Latest election year to ingest (default: 2024)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Load and resolve data but do not write to the database",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=500,
        metavar="N",
        help="Rows per executemany batch (default: 500)",
    )
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = _parse_args()
    try:
        ingest(
            year_from=args.year_from,
            year_to=args.year_to,
            dry_run=args.dry_run,
            batch_size=args.batch_size,
        )
    except KeyboardInterrupt:
        print("\nAborted by user.", file=sys.stderr)
        sys.exit(130)
    except Exception as exc:  # noqa: BLE001
        print(f"\n[FATAL] {type(exc).__name__}: {exc}", file=sys.stderr)
        import traceback
        traceback.print_exc()
        sys.exit(1)
