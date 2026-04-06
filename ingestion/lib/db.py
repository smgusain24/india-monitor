"""Database connection utilities using psycopg3.

Provides a simple get_connection() for single-connection scripts and
get_pool() for concurrent use (Celery tasks).

DATABASE_URL is loaded from the environment (with .env fallback via
python-dotenv).  Expected format:
    postgresql://user:password@host:port/dbname
"""

import os
from dotenv import load_dotenv

# Load .env from the repository root (two levels up from this file).
# load_dotenv() is a no-op if the file doesn't exist, so this is safe
# to call unconditionally.
load_dotenv()


def _database_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise EnvironmentError(
            "DATABASE_URL is not set.  "
            "Add it to your .env file or export it before running scripts."
        )
    return url


def get_connection():
    """Return a new psycopg3 connection.

    Caller is responsible for closing the connection (or using it as a
    context manager).  Suitable for one-shot ingestion scripts.

    Returns
    -------
    psycopg.Connection
    """
    import psycopg  # noqa: PLC0415 — deferred to avoid import cost when unused

    return psycopg.connect(_database_url())


def get_pool(min_size: int = 2, max_size: int = 10):
    """Return a psycopg3 ConnectionPool.

    Intended for use in Celery tasks or other concurrent contexts.
    The pool is NOT opened automatically — call pool.open() or use it
    as a context manager.

    Parameters
    ----------
    min_size : int
        Minimum number of connections kept alive.
    max_size : int
        Maximum number of connections allowed.

    Returns
    -------
    psycopg_pool.ConnectionPool
    """
    from psycopg_pool import ConnectionPool  # noqa: PLC0415

    return ConnectionPool(
        conninfo=_database_url(),
        min_size=min_size,
        max_size=max_size,
        open=False,  # caller decides when to open
    )
