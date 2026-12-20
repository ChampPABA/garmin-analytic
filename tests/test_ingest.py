from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

from garmin_analytic.config import Settings
from garmin_analytic.errors import GarminHttpError
from garmin_analytic.ingest import IngestionPipeline, iter_date_chunks
from garmin_analytic.storage import GarminRepository
from tests.conftest import FakeGarminClient


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        project_root=tmp_path,
        db_path=tmp_path / "data" / "garmin.db",
        fit_dir=tmp_path / "data" / "fit",
        reports_dir=tmp_path / "reports",
        request_delay_sec=0.0,
        chunk_days=28,
        recent_refresh_days=7,
    )


def test_iter_date_chunks_boundaries_and_empty() -> None:
    start = date(2024, 1, 1)  # leap year
    end = date(2024, 3, 15)
    chunks = iter_date_chunks(start, end, chunk_days=28)

    assert chunks[0][0] == start
    assert chunks[-1][1] == end
    for idx, (c_start, c_end) in enumerate(chunks):
        span = (c_end - c_start).days + 1
        assert 1 <= span <= 28
        if idx > 0:
            assert c_start == chunks[idx - 1][1] + timedelta(days=1)

    d = date(2026, 6, 1)
    assert iter_date_chunks(d, d, chunk_days=28) == [(d, d)]
    assert iter_date_chunks(d, d - timedelta(days=1), chunk_days=28) == []


def test_health_chunk_resume_recent_and_force(tmp_path: Path) -> None:
    cfg = _settings(tmp_path)
    calls: list[tuple[str | date, str | date]] = []

    def _steps(s: str | date, e: str | date) -> list[dict[str, Any]]:
        calls.append((s, e))
        return [
            {"calendarDate": str(s), "totalSteps": 1000, "stepGoal": 8000, "totalDistance": 700}
        ]

    client = FakeGarminClient(daily_steps_fn=_steps)
    end = date(2026, 12, 20)
    start = end - timedelta(days=59)  # 3 chunks: ends 11-18, 12-16, 12-20

    with GarminRepository(cfg.db_path) as repo:
        repo.init_schema()
        pipeline = IngestionPipeline(client, repo, cfg)

        pipeline.sync_health(start, end, endpoints=("daily_steps",))
        assert len(calls) == 3

        # Resuming skips chunk 1 (ends 2026-11-18) and refreshes chunks 2 & 3 (overlap last 7d)
        calls.clear()
        pipeline.sync_health(start, end, endpoints=("daily_steps",))
        assert len(calls) == 2

        # force=True re-fetches all 3 chunks
        calls.clear()
        pipeline.sync_health(start, end, force=True, endpoints=("daily_steps",))
        assert len(calls) == 3


def test_health_http_4xx_skips_chunk_and_continues(tmp_path: Path) -> None:
    cfg = _settings(tmp_path)
    codes = iter([400, 403, 404])

    def _steps(s: str | date, e: str | date) -> list[dict[str, Any]]:
        code = next(codes, None)
        if code is not None:
            raise GarminHttpError(status_code=code, method="GET", url="https://example.test/steps")
        return [
            {"calendarDate": str(s), "totalSteps": 4200, "stepGoal": 8000, "totalDistance": 3000}
        ]

    client = FakeGarminClient(daily_steps_fn=_steps)
    start = date(2026, 1, 1)
    end = start + timedelta(days=28 * 4 - 1)  # 4 chunks

    with GarminRepository(cfg.db_path) as repo:
        repo.init_schema()
        pipeline = IngestionPipeline(client, repo, cfg)
        totals = pipeline.sync_health(start, end, endpoints=("daily_steps",))
        assert totals["daily_steps"] == 1
        statuses = repo.get_db_status()["chunks"]["daily_steps"]
        assert statuses == {
            "done": 1,
            "skipped_http_400": 1,
            "skipped_http_403": 1,
            "skipped_http_404": 1,
        }


def test_activities_incremental_vs_full_pagination(tmp_path: Path) -> None:
    cfg = _settings(tmp_path)
    pages: dict[int, list[dict[str, Any]]] = {
        0: [
            {"activityId": 102, "startTimeLocal": "2026-12-02 07:00:00"},
            {"activityId": 101, "startTimeLocal": "2026-12-01 07:00:00"},
        ],
        2: [
            {"activityId": 100, "startTimeLocal": "2026-11-30 07:00:00"},
        ],
    }
    offsets_seen: list[int] = []

    def _search(start: int, limit: int) -> list[dict[str, Any]]:
        offsets_seen.append(start)
        return pages.get(start, [])

    client = FakeGarminClient(search_activities_fn=_search)
    with GarminRepository(cfg.db_path) as repo:
        repo.init_schema()
        # Seed page 0 activity IDs as already present
        repo.upsert_rows(
            "activities",
            "activity_id",
            [
                {"activity_id": 102, "raw_json": "{}"},
                {"activity_id": 101, "raw_json": "{}"},
            ],
        )
        repo.commit()

        pipeline = IngestionPipeline(client, repo, cfg)

        # Incremental stops after page 0 when all IDs already exist
        res_inc = pipeline.sync_activities(full=False, page_size=2)
        assert offsets_seen == [0]
        assert res_inc.newly_inserted == 0

        # Full run continues to page 2 and inserts activity 100
        offsets_seen.clear()
        res_full = pipeline.sync_activities(full=True, page_size=2)
        assert offsets_seen == [0, 2]
        assert res_full.newly_inserted == 1

        # Empty response terminates cleanly
        client.search_activities_fn = lambda _s, _l: []
        res_empty = pipeline.sync_activities(full=True, page_size=2)
        assert res_empty.fetched == 0


def test_keyboard_interrupt_preserves_committed_chunks(tmp_path: Path) -> None:
    cfg = _settings(tmp_path)
    call_count = 0

    def _steps(s: str | date, e: str | date) -> list[dict[str, Any]]:
        nonlocal call_count
        call_count += 1
        if call_count == 2:
            raise KeyboardInterrupt
        return [
            {"calendarDate": str(s), "totalSteps": 7777, "stepGoal": 8000, "totalDistance": 5000}
        ]

    client = FakeGarminClient(daily_steps_fn=_steps)
    start = date(2026, 1, 1)
    end = start + timedelta(days=55)  # 2 chunks

    with GarminRepository(cfg.db_path) as repo:
        repo.init_schema()
        pipeline = IngestionPipeline(client, repo, cfg)
        with pytest.raises(KeyboardInterrupt):
            pipeline.sync_health(start, end, endpoints=("daily_steps",))

        assert len(repo.get_completed_chunks("daily_steps")) == 1
        df = repo.read_table_df("daily_steps")
        assert len(df) == 1
        assert int(df.iloc[0]["total_steps"]) == 7777


def test_empty_endpoints_profile_discover_and_network_error(tmp_path: Path) -> None:
    from garmin_analytic.errors import GarminNetworkError
    from garmin_analytic.ingest import SyncOptions

    cfg = _settings(tmp_path)

    def _net_fail(_s: str | date, _e: str | date) -> Any:
        raise GarminNetworkError("Garmin API network error (ConnectionError).")

    def _summary(s: str | date, _e: str | date) -> dict[str, Any]:
        return {
            "data": [
                {"calendarDate": str(s), "movement": {"steps": {"value": 5000}}},
            ]
        }

    with pytest.raises(ValueError, match="limit_fit"):
        SyncOptions(limit_fit=-1)
    with pytest.raises(ValueError, match="recent_days"):
        SyncOptions(recent_days=0)

    client = FakeGarminClient(daily_steps_fn=_net_fail, daily_summaries_fn=_summary)
    with GarminRepository(cfg.db_path) as repo:
        repo.init_schema()
        pipeline = IngestionPipeline(client, repo, cfg)

        # Explicit empty tuple syncs zero endpoints
        assert pipeline.sync_health(date(2026, 12, 1), date(2026, 12, 2), endpoints=()) == {}
        pipeline.sync_profile()

        # GarminNetworkError records chunk error instead of aborting
        pipeline.sync_health(
            date(2026, 12, 1),
            date(2026, 12, 1),
            endpoints=("daily_steps",),
        )
        assert repo.get_db_status()["chunks"]["daily_steps"] == {"error": 1}

        # Aborted earliest-date probe must NOT cache fallback earliest_date
        aborted_client = FakeGarminClient(daily_summaries_fn=_net_fail)
        aborted_pipeline = IngestionPipeline(aborted_client, repo, cfg)
        aborted_pipeline.discover_earliest_date(start_from=date(2026, 12, 10))
        assert repo.get_meta("earliest_date") is None

        # Successful discover_earliest_date finds and caches date
        earliest = pipeline.discover_earliest_date(start_from=date(2026, 12, 10))
        assert earliest <= date(2026, 12, 10)
        assert repo.get_meta("earliest_date") == earliest.isoformat()
