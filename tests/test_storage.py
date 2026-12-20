from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest

from garmin_analytic.storage import (
    CURRENT_SCHEMA_VERSION,
    NORMALIZERS,
    GarminRepository,
    normalize_and_upsert,
    rebuild_all_normalized,
)
from garmin_analytic.storage.schema import SCHEMA_V1_SQL


def test_schema_migration_idempotent_on_existing_db(tmp_path: Path) -> None:
    db_path = tmp_path / "garmin.db"
    # Create a pre-existing v0 database shaped like main
    raw_conn = sqlite3.connect(db_path)
    raw_conn.executescript(SCHEMA_V1_SQL)
    raw_conn.execute(
        "INSERT INTO daily_steps (calendar_date, total_steps, raw_json, updated_at) "
        "VALUES ('2026-12-01', 8888, '{}', '2026-12-01T00:00:00+00:00')"
    )
    raw_conn.execute("PRAGMA user_version = 0")
    raw_conn.commit()
    raw_conn.close()

    with GarminRepository(db_path) as repo:
        assert repo.init_schema() == CURRENT_SCHEMA_VERSION
        assert repo.init_schema() == CURRENT_SCHEMA_VERSION
        assert repo.schema_version() == 1
        df = repo.read_table_df("daily_steps")
        assert len(df) == 1
        assert int(df.iloc[0]["total_steps"]) == 8888


def test_disallowed_table_and_column_rejected(tmp_path: Path) -> None:
    with GarminRepository(tmp_path / "garmin.db") as repo:
        repo.init_schema()
        with pytest.raises(ValueError, match="Disallowed table"):
            repo.upsert_rows("sqlite_master", "name", [{"name": "x"}])

        with pytest.raises(ValueError, match="Disallowed column"):
            repo.upsert_rows(
                "daily_steps",
                "calendar_date",
                [{"calendar_date": "2026-12-01", "injected; DROP TABLE daily_steps": 1}],
            )

        with pytest.raises(ValueError, match="Disallowed table"):
            repo.read_table_df("sync_meta; DROP TABLE activities")


def test_activity_upsert_preserves_fit_metadata(
    tmp_path: Path,
    sample_payloads: dict[str, Any],
) -> None:
    with GarminRepository(tmp_path / "garmin.db") as repo:
        repo.init_schema()
        for ep, data in sample_payloads.items():
            assert normalize_and_upsert(repo, ep, data) == 1

        repo.update_activity_fit_status(555001, "downloaded", fit_path="/tmp/555001.fit")
        repo.commit()

        # Re-upsert activity; FIT metadata must remain untouched
        normalize_and_upsert(repo, "activities", sample_payloads["activities"])
        repo.commit()

        df = repo.read_table_df("activities")
        assert df.iloc[0]["fit_status"] == "downloaded"
        assert df.iloc[0]["fit_path"] == "/tmp/555001.fit"
        assert pd_notna(df.iloc[0]["fit_downloaded_at"])

        bb = repo.read_table_df("daily_body_battery")
        assert (
            int(bb.iloc[0]["highest"]),
            int(bb.iloc[0]["lowest"]),
            int(bb.iloc[0]["start_level"]),
            int(bb.iloc[0]["end_level"]),
        ) == (92, 24, 35, 40)


def pd_notna(val: object) -> bool:
    return val is not None and val == val


def test_normalizers_handle_empty_and_none_payloads() -> None:
    for ep, (_table, _pk, fn, _preserve) in NORMALIZERS.items():
        assert fn(None) == [], f"{ep} should return [] for None"
        assert fn([]) == [], f"{ep} should return [] for []"
        assert fn({}) == [], f"{ep} should return [] for {{}}"
        assert fn({"bad": "shape"}) == [], f"{ep} should return [] for malformed dict"
        assert fn(["not-a-dict"]) == [], f"{ep} should return [] for malformed list"


def test_rebuild_reconstructs_normalized_tables(
    tmp_path: Path,
    sample_payloads: dict[str, Any],
) -> None:
    with GarminRepository(tmp_path / "garmin.db") as repo:
        repo.init_schema()
        repo.save_raw_response(
            "daily_steps",
            "2026-12-01",
            "2026-12-01",
            sample_payloads["daily_steps"],
        )
        repo.commit()
        assert len(repo.read_table_df("daily_steps")) == 0

        counts = rebuild_all_normalized(repo)
        assert counts["daily_steps"] == 1
        df = repo.read_table_df("daily_steps")
        assert int(df.iloc[0]["total_steps"]) == 9500


def test_storage_edge_cases_and_future_schema_version(tmp_path: Path) -> None:
    from garmin_analytic.errors import StorageError
    from garmin_analytic.storage.normalizers import normalize_daily_sleep

    # Single-day dict wrapper for dailySleepDTO is preserved
    sleep_rows = normalize_daily_sleep(
        {"dailySleepDTO": {"calendarDate": "2026-12-01", "sleepTimeSeconds": 25000}}
    )
    assert len(sleep_rows) == 1
    assert sleep_rows[0]["sleep_seconds"] == 25000

    # Future schema version fails closed with StorageError
    future_db = tmp_path / "future.db"
    raw_conn = sqlite3.connect(future_db)
    raw_conn.execute("PRAGMA user_version = 99")
    raw_conn.commit()
    raw_conn.close()
    with GarminRepository(future_db) as repo, pytest.raises(StorageError, match="newer"):
        repo.init_schema()

    # Heterogeneous rows preserve union of columns; pk-only preserve_cols uses DO NOTHING
    with GarminRepository(tmp_path / "edge.db") as repo:
        repo.init_schema()
        repo.upsert_rows(
            "daily_steps",
            "calendar_date",
            [
                {"calendar_date": "2026-12-01", "total_steps": 1000, "raw_json": "{}"},
                {
                    "calendar_date": "2026-12-02",
                    "total_steps": 2000,
                    "step_goal": 9000,
                    "raw_json": "{}",
                },
            ],
        )
        repo.upsert_rows(
            "daily_steps",
            "calendar_date",
            [{"calendar_date": "2026-12-01", "raw_json": "{}"}],
            preserve_cols=("raw_json", "updated_at"),
        )
        repo.commit()
        df = repo.read_table_df("daily_steps")
        assert int(df.loc[df["calendar_date"] == "2026-12-02", "step_goal"].iloc[0]) == 9000

        with pytest.raises(ValueError, match="limit"):
            repo.get_activities_for_fit(limit=-1)

        with pytest.raises(ValueError, match="Missing primary key"):
            repo.upsert_rows("daily_steps", "calendar_date", [{"total_steps": 100}])

    corrupt_db = tmp_path / "corrupt.db"
    corrupt_db.write_bytes(b"not a sqlite database")
    with pytest.raises(StorageError):
        GarminRepository(corrupt_db)
