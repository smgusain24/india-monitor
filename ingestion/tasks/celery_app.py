"""Celery application and Beat schedule configuration.

App name: india_pulse
Broker:   REDIS_URL env var (default redis://localhost:6379/0)
Backend:  REDIS_URL env var (default redis://localhost:6379/1)

Beat schedule:
    fetch-agmarknet-daily  — daily at 06:00 IST = 00:30 UTC
    (IST = UTC+5:30 — unusual 30-minute offset; see RESEARCH.md Pitfall 6)

Start workers:
    celery -A ingestion.tasks.celery_app worker --loglevel=info
    celery -A ingestion.tasks.celery_app beat   --loglevel=info

Source: Celery docs — https://docs.celeryq.dev/en/stable/userguide/periodic-tasks
"""

from __future__ import annotations

import os

from celery import Celery
from celery.schedules import crontab

# ---------------------------------------------------------------------------
# Redis URLs
# ---------------------------------------------------------------------------
_REDIS_URL: str = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
_REDIS_BACKEND: str = os.environ.get("REDIS_URL", "redis://localhost:6379/1")

# ---------------------------------------------------------------------------
# Application
# ---------------------------------------------------------------------------
app = Celery(
    "india_pulse",
    broker=_REDIS_URL,
    backend=_REDIS_BACKEND,
)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
app.conf.update(
    # Serialisation — JSON only; avoids pickle security issues
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    # Timezone — all schedules expressed in UTC
    # IST = UTC+5:30; 06:00 IST = 00:30 UTC (see beat_schedule below)
    timezone="UTC",
    enable_utc=True,
    # Visibility
    task_track_started=True,
    # Routing
    task_default_queue="india_pulse",
)

# ---------------------------------------------------------------------------
# Beat schedule — periodic tasks
# ---------------------------------------------------------------------------
app.conf.beat_schedule = {
    "fetch-agmarknet-daily": {
        # Full dotted path so Beat can discover the task without importing
        # the module at configuration time.
        "task": "ingestion.tasks.agri_prices.fetch_agmarknet_prices",
        # 00:30 UTC = 06:00 IST (UTC+5:30)
        "schedule": crontab(hour=0, minute=30),
        # No arguments — task reads date from its own clock
        "args": [],
        "options": {"queue": "india_pulse"},
    },
}
