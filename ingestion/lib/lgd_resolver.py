"""Two-stage LGD district name resolver.

Stage 1 — Exact alias lookup:
    Raw name is lowercased and stripped, then looked up in the
    ``district_aliases`` table.  Handles known renames (Bangalore →
    Bengaluru) and abbreviations added by ingestion scripts.

Stage 2 — Fuzzy match:
    If Stage 1 misses, rapidfuzz.process.extractOne is called against
    the canonical district names from ``lgd_districts``.  If the best
    match score is >= ``threshold`` the corresponding lgd_code is
    returned.

Stage 3 — Unmatched log:
    If neither stage resolves the name, it is logged via
    ``unmatched_log.log_unmatched`` and ``None`` is returned.  This
    never blocks ingestion — callers must handle ``None``.

Recommended threshold: 85 (empirical; tune per dataset).
NCRB data may need a lower threshold (~75) due to abbreviations.
"""

from __future__ import annotations

from typing import Optional

from rapidfuzz import fuzz, process

from ingestion.lib.unmatched_log import log_unmatched


def load_alias_lookup(conn) -> dict[str, int]:
    """Load all rows from district_aliases into a lowercase-keyed dict.

    Parameters
    ----------
    conn : psycopg.Connection

    Returns
    -------
    dict[str, int]
        ``{lowercase_alias: lgd_code}``
    """
    with conn.cursor() as cur:
        cur.execute("SELECT alias, lgd_code FROM district_aliases")
        return {row[0]: row[1] for row in cur.fetchall()}


def load_lgd_lookup(conn) -> dict[str, int]:
    """Load all rows from lgd_districts into a name-keyed dict.

    Parameters
    ----------
    conn : psycopg.Connection

    Returns
    -------
    dict[str, int]
        ``{district_name: lgd_code}`` — original casing preserved so
        rapidfuzz can apply token_sort_ratio across Unicode names.
    """
    with conn.cursor() as cur:
        cur.execute("SELECT district_name, lgd_code FROM lgd_districts")
        return {row[0]: row[1] for row in cur.fetchall()}


def resolve_lgd_code(
    raw_name: str,
    lgd_lookup: dict[str, int],
    alias_lookup: dict[str, int],
    threshold: int = 85,
    source: str = "",
    context: str = "",
) -> Optional[int]:
    """Resolve a raw district name string to an LGD code.

    Parameters
    ----------
    raw_name : str
        The district name exactly as it appears in the source dataset.
    lgd_lookup : dict[str, int]
        Canonical name → lgd_code mapping (from :func:`load_lgd_lookup`).
    alias_lookup : dict[str, int]
        Lowercase alias → lgd_code mapping (from :func:`load_alias_lookup`).
    threshold : int
        Minimum rapidfuzz token_sort_ratio score to accept a fuzzy match.
        Default 85; lower to ~75 for NCRB data.
    source : str
        Dataset identifier forwarded to the unmatched log (e.g. "ncrb").
    context : str
        Extra context forwarded to the unmatched log (row number, file, etc.).

    Returns
    -------
    int or None
        Resolved lgd_code, or ``None`` if unmatched (caller must handle).
    """
    if not raw_name or not raw_name.strip():
        return None

    key = raw_name.strip().lower()

    # Stage 1: exact alias match (case-insensitive)
    if key in alias_lookup:
        return alias_lookup[key]

    # Stage 2: fuzzy match against canonical district names
    result = process.extractOne(
        raw_name,
        lgd_lookup.keys(),
        scorer=fuzz.token_sort_ratio,
    )
    if result is not None:
        best_match, score, _ = result
        if score >= threshold:
            return lgd_lookup[best_match]

    # Stage 3: log unmatched and return None — never blocks ingestion
    log_unmatched(raw_name=raw_name, source=source, context=context)
    return None


def batch_resolve(
    names: list[str],
    conn,
    threshold: int = 85,
    source: str = "",
) -> dict[str, Optional[int]]:
    """Resolve a list of raw district names in one pass.

    Lookups are loaded once from the database, making this efficient for
    large batches.

    Parameters
    ----------
    names : list[str]
        Raw district names to resolve.
    conn : psycopg.Connection
    threshold : int
        Passed through to :func:`resolve_lgd_code`.
    source : str
        Dataset identifier forwarded to the unmatched log.

    Returns
    -------
    dict[str, int | None]
        ``{raw_name: lgd_code_or_None}`` for every name in *names*.
    """
    lgd_lookup = load_lgd_lookup(conn)
    alias_lookup = load_alias_lookup(conn)

    return {
        name: resolve_lgd_code(
            name,
            lgd_lookup=lgd_lookup,
            alias_lookup=alias_lookup,
            threshold=threshold,
            source=source,
            context=f"batch index {i}",
        )
        for i, name in enumerate(names)
    }
