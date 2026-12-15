"""Automatic generation every few days (app/schedule.py)."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app import jobs, schedule
from app.config import settings

SGT = ZoneInfo("Asia/Singapore")


def sgt(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=SGT).astimezone(timezone.utc)


def due(now, last, every=3, hour=3):
    return schedule.is_due(now, last, every_days=every, hour=hour, tz=SGT)


def test_first_run_waits_for_the_hour():
    assert not due(sgt(1, 2, 59), None)
    assert due(sgt(1, 3, 0), None)
    assert due(sgt(1, 15), None)  # deployed mid-day: runs that day


def test_runs_every_three_days_at_the_same_hour():
    last = sgt(1, 3, 9)  # last run started a few minutes late
    assert not due(sgt(2, 3), last)
    assert not due(sgt(3, 23), last)
    assert not due(sgt(4, 2, 50), last)  # right day, before the hour
    assert due(sgt(4, 3), last)


def test_server_down_at_the_hour_catches_up_later():
    assert due(sgt(5, 18), sgt(1, 3))


def test_disabled():
    assert not due(sgt(9, 12), None, every=0)
    assert schedule.next_run(sgt(9, 12), None, every_days=0, hour=3, tz=SGT) is None


def test_next_run_for_display():
    nxt = schedule.next_run(sgt(2, 10), sgt(1, 3), every_days=3, hour=3, tz=SGT)
    assert nxt == sgt(4, 3)
    assert schedule.next_run(sgt(4, 9), sgt(1, 3), every_days=3, hour=3, tz=SGT) == sgt(4, 9)  # due now


@pytest.fixture
def manager(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "echovault_data_dir", str(tmp_path))
    monkeypatch.setattr(settings, "auto_generate_timezone", "Asia/Singapore")
    monkeypatch.setattr(settings, "auto_generate_every_days", 3)
    monkeypatch.setattr(settings, "auto_generate_hour", 3)
    mgr = jobs.JobManager(tmp_path / "jobs.json")
    mgr.start = lambda: None  # submit only; no worker
    monkeypatch.setattr(jobs, "manager", mgr)
    monkeypatch.setattr(jobs, "get_manager", lambda: mgr)
    return mgr


def test_maybe_run_submits_once_and_remembers(manager):
    job_id = schedule.maybe_run(sgt(1, 3, 5))
    assert job_id
    job = manager.jobs[job_id]
    assert job.source == "schedule" and job.params["all_pending"] is True
    assert job.params["limit"] == settings.auto_generate_limit
    assert job.params["min_idle_minutes"] == settings.auto_generate_min_idle_minutes

    # survives a restart (state on disk), and doesn't run again until 3 days later
    assert schedule.last_run() == sgt(1, 3, 5)
    assert schedule.maybe_run(sgt(1, 3, 15)) is None
    assert schedule.maybe_run(sgt(3, 12)) is None
    assert schedule.maybe_run(sgt(4, 3, 2)) is not None
    assert len(manager.jobs) == 2


def test_status_reports_next_run(manager):
    schedule.maybe_run(datetime.now(timezone.utc).astimezone(SGT).replace(hour=4).astimezone(timezone.utc))
    s = schedule.status()
    assert s["every_days"] == 3 and s["timezone"] == "Asia/Singapore"
    nxt = datetime.fromisoformat(s["next_run"])
    assert nxt.astimezone(SGT).hour == 3
    assert timedelta(days=2) < nxt - datetime.fromisoformat(s["last_run"]) <= timedelta(days=3)
