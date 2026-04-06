"""Simple append-only logger for district names that could not be resolved.

Writes to ``unmatched_districts.log`` in the project root directory.
Each line is tab-separated:

    {ISO-8601 timestamp}\t{source}\t{raw_name}\t{context}

This file is intentionally simple — no dependencies, no DB writes.
It acts as a review queue: after an ingestion run, inspect the log to
find name variants worth adding to the district_aliases table.

Usage
-----
>>> from ingestion.lib.unmatched_log import log_unmatched
>>> log_unmatched("Baroda City", source="agmarknet", context="row 42")
"""

from __future__ import annotations

import os
from datetime import datetime, timezone

# Resolve log path relative to the repository root, regardless of where
# the script is invoked from.  __file__ is:
#   <repo_root>/ingestion/lib/unmatched_log.py
# so repo root is two parent directories up.
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_LOG_PATH = os.path.join(_REPO_ROOT, "unmatched_districts.log")


def log_unmatched(raw_name: str, source: str = "", context: str = "") -> None:
    """Append one unmatched district name to the log file.

    Parameters
    ----------
    raw_name : str
        The district name exactly as it appeared in the source dataset.
    source : str
        Short identifier for the dataset (e.g. ``"ncrb"``, ``"agmarknet"``).
    context : str
        Optional extra context: row number, filename, year, etc.
    """
    timestamp = datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    line = f"{timestamp}\t{source}\t{raw_name}\t{context}\n"

    # 'a' mode creates the file if it doesn't exist.
    with open(_LOG_PATH, "a", encoding="utf-8") as fh:
        fh.write(line)
