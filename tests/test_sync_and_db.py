from __future__ import annotations

import io
import zipfile
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import MagicMock

from garmin_personal_api.errors import HttpError

from garmin_analytic.db import connect_db, init_db
from garmin_analytic.normalize import normalize_and_upsert, rebuild_all_normalized
from garmin_analytic.sync import sync_fit_files, sync_health


def _zip_fit(payload: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w") as zf:
        zf.writestr("activity.fit", payload)
    return buf.getvalue()


def _sample_payloads() -> dict[str, object]:
    return {
        "daily_summaries": {
            "data": [
                {
                    "calendarDate": "2026-12-01",
                    "movement": {
                        "steps": {"value": 9500, "distanceInMeters": 7200.5},
                        "floorsAscended": {"value": 10},
                        "floorsDescended": {"value": 9},
                    },
                    "calories": {"burnedTotal": 2200, "burnedActive": 500, "burnedResting": 1700},
                    "heartRate": {"minValue": 48, "maxValue": 165, "restingValue": 52},
                    "stress": {"avgLevel": 28, "maxLevel": 82},
                    "bodyBattery": {
                        "maxValue": 90,
                        "minValue": 20,
                        "chargedValue": 65,
                        "drainedValue": 60,
                    },
                    "intensityMinutes": {"moderate": 30, "vigorous": 15},
                    "pulseOx": {"avgValue": 97, "minValue": 93},
                    "respiration": {"avgValue": 14},
                }
            ]
        },
        "daily_steps": [
            {
                "calendarDate": "2026-12-01",
                "totalSteps": 9500,
                "stepGoal": 8000,
                "totalDistance": 7200,
            }
        ],
        "daily_stress": [
            {
                "calendarDate": "2026-12-01",
                "values": {
                    "overallStressLevel": 28,
                    "restStressDuration": 50000,
                    "lowStressDuration": 12000,
                    "mediumStressDuration": 6000,
                    "highStressDuration": 1500,
                },
            }
        ],
        "daily_sleep": [
            {
                "calendarDate": "2026-12-01",
                "sleepTimeSeconds": 27000,
                "deepSleepSeconds": 5000,
                "lightSleepSeconds": 15000,
                "remSleepSeconds": 7000,
                "awakeSleepSeconds": 600,
                "sleepScores": {"overall": {"value": 84}},
                "averageSpO2Value": 96.5,
                "averageRespirationValue": 13.5,
                "sleepStartTimestampGMT": 1764522000000,
                "sleepEndTimestampGMT": 1764549600000,
            }
        ],
        "daily_hrv": {
            "userProfilePk": 1,
            "hrvSummaries": [
                {
                    "calendarDate": "2026-12-01",
                    "weeklyAvg": 55,
                    "lastNightAvg": 58,
                    "lastNight5MinHigh": 82,
                    "status": "BALANCED",
                    "baseline": {"lowUpper": 45, "balancedLow": 50, "balancedUpper": 65},
                }
            ],
        },
        "daily_body_battery": [
            {
                "date": "2026-12-01",
                "charged": 65,
                "drained": 60,
                "bodyBatteryValueDescriptorDTOList": [
                    {
                        "bodyBatteryValueDescriptorIndex": 0,
                        "bodyBatteryValueDescriptorKey": "timestamp",
                    },
                    {
                        "bodyBatteryValueDescriptorIndex": 1,
                        "bodyBatteryValueDescriptorKey": "bodyBatteryLevel",
                    },
                ],
                "bodyBatteryValuesArray": [[1, 35], [2, 92], [3, 24], [4, 40]],
            }
        ],
        "daily_vo2_max": [
            {
                "generic": {
                    "calendarDate": "2026-12-01",
                    "vo2MaxPreciseValue": 51.4,
                    "vo2MaxValue": 51.0,
                },
                "cycling": None,
            }
        ],
        "daily_hydration": [
            {"calendarDate": "2026-12-01", "valueInML": 2100.0, "goalInML": 2500.0}
        ],
        "weight_measurements": {
            "dailyWeightSummaries": [
                {
                    "allWeightMetrics": [
                        {
                            "samplePk": 1001,
                            "calendarDate": "2026-12-01",
                            "timestampGMT": 1764550000000,
                            "weight": 68500.0,
                            "bmi": 22.1,
                            "bodyFat": 15.2,
                            "bodyWater": 60.1,
                            "boneMass": 2900.0,
                            "muscleMass": 31000.0,
                            "sourceType": "INDEX_SCALE",
                        }
                    ]
                }
            ]
        },
        "activities": [
            {
                "activityId": 555001,
                "activityName": "Morning Run",
                "activityType": {"typeKey": "running"},
                "startTimeLocal": "2026-12-01 06:30:00",
                "startTimeGMT": "2026-11-30 23:30:00",
                "duration": 1800.0,
                "movingDuration": 1790.0,
                "distance": 5000.0,
                "calories": 380.0,
                "averageHR": 148.0,
                "maxHR": 168.0,
            }
        ],
    }


def test_normalize_and_preserve_fit_metadata(tmp_path: Path) -> None:
    conn = connect_db(tmp_path / "garmin.db")
    init_db(conn)

    payloads = _sample_payloads()
    for ep, data in payloads.items():
        assert normalize_and_upsert(conn, ep, data) == 1

    # Simulate already-downloaded FIT metadata
    conn.execute(
        "UPDATE activities SET fit_status = 'downloaded', fit_path = '/tmp/555001.fit', "
        "fit_downloaded_at = '2026-12-02T00:00:00+00:00' WHERE activity_id = 555001"
    )
    conn.commit()

    # Re-upsert activity; FIT columns must remain intact
    normalize_and_upsert(conn, "activities", payloads["activities"])
    conn.commit()

    act = conn.execute(
        "SELECT fit_status, fit_path FROM activities WHERE activity_id = 555001"
    ).fetchone()
    assert act["fit_status"] == "downloaded"
    assert act["fit_path"] == "/tmp/555001.fit"

    bb = conn.execute(
        "SELECT highest, lowest, start_level, end_level FROM daily_body_battery"
    ).fetchone()
    assert (bb["highest"], bb["lowest"], bb["start_level"], bb["end_level"]) == (92, 24, 35, 40)

    hrv = conn.execute("SELECT status, last_night_avg FROM daily_hrv").fetchone()
    assert (hrv["status"], hrv["last_night_avg"]) == ("BALANCED", 58.0)

    vo2 = conn.execute("SELECT vo2_max_generic FROM daily_vo2_max").fetchone()
    assert vo2["vo2_max_generic"] == 51.4

    w = conn.execute("SELECT weight_g FROM weight_measurements").fetchone()
    assert w["weight_g"] == 68500.0
    conn.close()


def test_sync_health_skips_completed_old_chunks_and_refreshes_recent(tmp_path: Path) -> None:
    conn = connect_db(tmp_path / "garmin.db")
    init_db(conn)

    client = MagicMock()
    client.get_daily_steps.return_value = [
        {"calendarDate": "2026-10-01", "totalSteps": 1000, "stepGoal": 8000, "totalDistance": 700}
    ]

    end = date(2026, 12, 20)
    start = end - timedelta(days=59)  # 3 chunks (28, 28, 4)

    sync_health(
        client,
        conn,
        start,
        end,
        chunk_days=28,
        recent_refresh_days=7,
        endpoints=["daily_steps"],
    )
    assert client.get_daily_steps.call_count == 3

    # Second run skips chunk 1 (ends 2026-11-18) and refreshes chunks 2 & 3 (overlap last 7 days)
    client.get_daily_steps.reset_mock()
    sync_health(
        client,
        conn,
        start,
        end,
        chunk_days=28,
        recent_refresh_days=7,
        endpoints=["daily_steps"],
    )
    assert client.get_daily_steps.call_count == 2

    # With recent_refresh_days=2, only the final 4-day chunk (2026-12-17..2026-12-20) refreshes
    client.get_daily_steps.reset_mock()
    sync_health(
        client,
        conn,
        start,
        end,
        chunk_days=28,
        recent_refresh_days=2,
        endpoints=["daily_steps"],
    )
    assert client.get_daily_steps.call_count == 1
    conn.close()


def test_sync_fit_files_handles_existing_404_and_zip(tmp_path: Path) -> None:
    conn = connect_db(tmp_path / "garmin.db")
    init_db(conn)
    fit_dir = tmp_path / "fit"
    fit_dir.mkdir()

    # Existing on disk should be reused without calling API
    (fit_dir / "1.fit").write_bytes(b"already-here")
    conn.executemany(
        "INSERT INTO activities (activity_id, raw_json, updated_at) VALUES (?, '{}', 'now')",
        [(1,), (2,), (3,)],
    )
    conn.commit()

    client = MagicMock()

    def _download(aid: int) -> bytes:
        if aid == 2:
            raise HttpError(status_code=404, method="GET", url="u", response_text="not found")
        if aid == 3:
            return _zip_fit(b"\x0e\x10\x00\x00\x00\x00\x00\x00.FITzip")
        raise AssertionError(f"Unexpected download call for {aid}")

    client.download_activity.side_effect = _download

    res = sync_fit_files(client, conn, fit_dir)
    assert res.reused_existing == 1
    assert res.unavailable == 1
    assert res.downloaded == 1
    assert res.failed == 0

    statuses = dict(
        conn.execute(
            "SELECT activity_id, fit_status FROM activities ORDER BY activity_id"
        ).fetchall()
    )
    assert statuses == {1: "downloaded", 2: "unavailable", 3: "downloaded"}
    assert (fit_dir / "3.fit").exists()
    conn.close()


def test_rebuild_all_normalized_from_raw_responses(tmp_path: Path) -> None:
    conn = connect_db(tmp_path / "garmin.db")
    init_db(conn)
    client = MagicMock()
    client.get_daily_steps.return_value = [
        {
            "calendarDate": "2026-12-05",
            "totalSteps": 12345,
            "stepGoal": 10000,
            "totalDistance": 9000,
        }
    ]

    sync_health(
        client,
        conn,
        date(2026, 12, 5),
        date(2026, 12, 5),
        endpoints=["daily_steps"],
    )
    conn.execute("DELETE FROM daily_steps")
    conn.commit()
    assert conn.execute("SELECT COUNT(*) FROM daily_steps").fetchone()[0] == 0

    counts = rebuild_all_normalized(conn)
    assert counts["daily_steps"] == 1
    row = conn.execute(
        "SELECT total_steps FROM daily_steps WHERE calendar_date = '2026-12-05'"
    ).fetchone()
    assert row["total_steps"] == 12345
    conn.close()
