#!/usr/bin/env python3
"""
run_migrations.py — Plain SQL migration runner for india-pulse.

Applies all .sql files in ingestion/migrations/ in sorted filename order.
Tracks applied migrations in a schema_migrations table to ensure idempotency.

Usage:
    cd ingestion/
    python run_migrations.py

    # Or from project root:
    python ingestion/run_migrations.py

Requires:
    - DATABASE_URL environment variable (or .env file in project root)
    - psycopg[binary] >= 3.1

Environment:
    DATABASE_URL=postgresql://user:password@localhost:5432/india_pulse
"""

import os
import sys
from pathlib import Path

# Load .env from project root if present
try:
    from dotenv import load_dotenv
    # Walk up from this file's location to find .env
    project_root = Path(__file__).parent.parent
    env_path = project_root / ".env"
    if env_path.exists():
        load_dotenv(env_path)
        print(f"Loaded environment from {env_path}")
    else:
        load_dotenv()  # try CWD as fallback
except ImportError:
    pass  # python-dotenv optional; DATABASE_URL must be set in environment directly

try:
    import psycopg
except ImportError:
    print("ERROR: psycopg not installed. Run: pip install 'psycopg[binary]>=3.1'")
    sys.exit(1)

DATABASE_URL = os.environ.get("DATABASE_URL")
if not DATABASE_URL:
    print("ERROR: DATABASE_URL environment variable not set.")
    print("  Set it directly or create a .env file with:")
    print("  DATABASE_URL=postgresql://user:password@localhost:5432/india_pulse")
    sys.exit(1)

# Resolve migrations directory relative to this script
MIGRATIONS_DIR = Path(__file__).parent / "migrations"
if not MIGRATIONS_DIR.exists():
    print(f"ERROR: Migrations directory not found: {MIGRATIONS_DIR}")
    sys.exit(1)


def run_migrations() -> None:
    """Apply all pending SQL migrations in sorted order."""
    print(f"Connecting to database...")

    with psycopg.connect(DATABASE_URL) as conn:
        with conn.cursor() as cur:
            # Create the migration tracking table if it doesn't exist
            cur.execute("""
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    filename    TEXT PRIMARY KEY,
                    applied_at  TIMESTAMPTZ DEFAULT NOW()
                )
            """)
            conn.commit()
            print("schema_migrations table ready.")

            # Get sorted list of .sql files
            sql_files = sorted(
                f for f in MIGRATIONS_DIR.iterdir()
                if f.suffix == ".sql" and f.is_file()
            )

            if not sql_files:
                print("No migration files found.")
                return

            applied_count = 0
            skipped_count = 0

            for sql_file in sql_files:
                filename = sql_file.name

                # Check if already applied
                cur.execute(
                    "SELECT 1 FROM schema_migrations WHERE filename = %s",
                    (filename,)
                )
                if cur.fetchone():
                    print(f"  SKIP  {filename} (already applied)")
                    skipped_count += 1
                    continue

                # Apply the migration
                print(f"  APPLY {filename} ...", end=" ", flush=True)
                try:
                    sql_content = sql_file.read_text(encoding="utf-8")
                    cur.execute(sql_content)
                    cur.execute(
                        "INSERT INTO schema_migrations (filename) VALUES (%s)",
                        (filename,)
                    )
                    conn.commit()
                    print("OK")
                    applied_count += 1
                except Exception as exc:
                    conn.rollback()
                    print(f"FAILED")
                    print(f"  Error in {filename}: {exc}")
                    print("  Rolling back. Fix the migration and re-run.")
                    sys.exit(1)

            print(f"\nDone. Applied: {applied_count}, Skipped: {skipped_count}")


if __name__ == "__main__":
    run_migrations()
