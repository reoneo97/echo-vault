"""Automatic card generation every few days.

Every `auto_generate_every_days` days, at `auto_generate_hour` in `auto_generate_timezone`, the server
starts an `all_pending` generate job, so new cards for recently edited notes are waiting in Triage.
The last run time lives in `<data_dir>/schedule.json`, so restarts neither skip nor repeat a run.
If the server is down at the scheduled hour, the run happens as soon as it is back up that day or later.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .config import settings
from .paths import data_dir

logger = logging.getLogger(__name__)

CHECK_EVERY_SECONDS = 600


def _state_path():
    return data_dir() / "schedule.json"


def last_run() -> datetime | None:
    try:
        raw = json.loads(_state_path().read_text())
        return datetime.fromisoformat(raw["last_run"].replace("Z", "+00:00"))
    except (FileNotFoundError, KeyError, ValueError, json.JSONDecodeError):
        return None


def _record_run(at: datetime, job_id: str) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"last_run": at.isoformat(timespec="seconds"), "job_id": job_id}))
    os.replace(tmp, path)


def _next_slot(last: datetime | None, *, every_days: int, hour: int, tz: ZoneInfo, now: datetime) -> datetime:
    """The scheduled hour on the first local day that is `every_days` after the last run's day
    (today, for the first run). Calendar days, so runs land at the same hour whatever minute they started."""
    day = now.astimezone(tz).date() if last is None else last.astimezone(tz).date() + timedelta(days=every_days)
    return datetime(day.year, day.month, day.day, hour, tzinfo=tz).astimezone(timezone.utc)


def is_due(now: datetime, last: datetime | None, *, every_days: int, hour: int, tz: ZoneInfo) -> bool:
    """`now` and `last` are aware datetimes."""
    if every_days <= 0:
        return False
    return now >= _next_slot(last, every_days=every_days, hour=hour, tz=tz, now=now)


def next_run(now: datetime, last: datetime | None, *, every_days: int, hour: int, tz: ZoneInfo) -> datetime | None:
    """When the next run is expected (for display); None when disabled."""
    if every_days <= 0:
        return None
    return max(now, _next_slot(last, every_days=every_days, hour=hour, tz=tz, now=now))


def status() -> dict:
    tz = ZoneInfo(settings.auto_generate_timezone)
    last = last_run()
    nxt = next_run(datetime.now(timezone.utc), last, every_days=settings.auto_generate_every_days,
                   hour=settings.auto_generate_hour, tz=tz)
    return {
        "every_days": settings.auto_generate_every_days,
        "hour": settings.auto_generate_hour,
        "timezone": settings.auto_generate_timezone,
        "last_run": last.isoformat(timespec="seconds") if last else None,
        "next_run": nxt.isoformat(timespec="seconds") if nxt else None,
    }


def maybe_run(now: datetime | None = None) -> str | None:
    """Start the scheduled job if it is due. Returns the job id, or None."""
    from .jobs import JobRequest, get_manager
    now = now or datetime.now(timezone.utc)
    tz = ZoneInfo(settings.auto_generate_timezone)
    if not is_due(now, last_run(), every_days=settings.auto_generate_every_days,
                  hour=settings.auto_generate_hour, tz=tz):
        return None
    job = get_manager().submit(JobRequest(
        kind="generate", source="schedule", all_pending=True,
        limit=settings.auto_generate_limit, max_cards=settings.auto_generate_max_cards,
        min_idle_minutes=settings.auto_generate_min_idle_minutes,
    ))
    # Recorded at submit time: a failed run waits for the next slot instead of retrying every 10 minutes.
    _record_run(now, job.id)
    logger.info("scheduled generation started: job %s", job.id)
    return job.id


async def schedule_loop() -> None:
    if not settings.echovault_store_path or settings.auto_generate_every_days <= 0:
        return
    while True:
        try:
            maybe_run()
        except Exception:  # noqa: BLE001 — a bad tick must not kill the loop
            logger.exception("scheduled generation check failed")
        await asyncio.sleep(CHECK_EVERY_SECONDS)
