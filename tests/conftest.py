"""Shared typed test fakes and fixtures."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import pytest

from garmin_analytic.clients.protocol import GarminApiProtocol, JsonValue


@dataclass
class FakeGarminClient:
    """Typed in-memory fake satisfying GarminApiProtocol."""

    profile: JsonValue = field(default_factory=lambda: {"displayName": "Test User"})
    hr_zones: JsonValue = field(default_factory=list)
    activity_types: JsonValue = field(default_factory=list)
    daily_summaries_fn: Callable[[str | date, str | date], JsonValue] | None = None
    daily_steps_fn: Callable[[str | date, str | date], JsonValue] | None = None
    daily_stress_fn: Callable[[str | date, str | date], JsonValue] | None = None
    daily_sleep_fn: Callable[[str | date, str | date], JsonValue] | None = None
    daily_hrv_fn: Callable[[str | date, str | date], JsonValue] | None = None
    daily_body_battery_fn: Callable[[str | date, str | date], JsonValue] | None = None
    daily_vo2_max_fn: Callable[[str | date, str | date], JsonValue] | None = None
    weight_fn: Callable[[str | date, str | date], JsonValue] | None = None
    hydration_fn: Callable[[str | date, str | date], JsonValue] | None = None
    wellness_fn: Callable[[str | date, str | date], JsonValue] | None = None
    search_activities_fn: Callable[[int, int], JsonValue] | None = None
    get_activity_fn: Callable[[int | str], JsonValue] | None = None
    download_activity_fn: Callable[[int | str], bytes] | None = None
    calls: list[tuple[str, tuple[Any, ...]]] = field(default_factory=list)

    def get_user_profile_settings(self) -> JsonValue:
        self.calls.append(("get_user_profile_settings", ()))
        return self.profile

    def get_heart_rate_zones(self) -> JsonValue:
        self.calls.append(("get_heart_rate_zones", ()))
        return self.hr_zones

    def get_activity_types(self) -> JsonValue:
        self.calls.append(("get_activity_types", ()))
        return self.activity_types

    def get_daily_summaries(self, start_date: str | date, end_date: str | date) -> JsonValue:
        self.calls.append(("get_daily_summaries", (start_date, end_date)))
        return (
            self.daily_summaries_fn(start_date, end_date)
            if self.daily_summaries_fn
            else {"data": []}
        )

    def get_daily_steps(self, start_date: str | date, end_date: str | date) -> JsonValue:
        self.calls.append(("get_daily_steps", (start_date, end_date)))
        return self.daily_steps_fn(start_date, end_date) if self.daily_steps_fn else []

    def get_daily_stress(self, start_date: str | date, end_date: str | date) -> JsonValue:
        self.calls.append(("get_daily_stress", (start_date, end_date)))
        return self.daily_stress_fn(start_date, end_date) if self.daily_stress_fn else []

    def get_daily_sleep_summaries(
        self,
        start_date: str | date,
        end_date: str | date,
    ) -> JsonValue:
        self.calls.append(("get_daily_sleep_summaries", (start_date, end_date)))
        return self.daily_sleep_fn(start_date, end_date) if self.daily_sleep_fn else []

    def get_daily_hrv_summaries(self, start_date: str | date, end_date: str | date) -> JsonValue:
        self.calls.append(("get_daily_hrv_summaries", (start_date, end_date)))
        return (
            self.daily_hrv_fn(start_date, end_date) if self.daily_hrv_fn else {"hrvSummaries": []}
        )

    def get_daily_body_battery(self, start_date: str | date, end_date: str | date) -> JsonValue:
        self.calls.append(("get_daily_body_battery", (start_date, end_date)))
        return (
            self.daily_body_battery_fn(start_date, end_date) if self.daily_body_battery_fn else []
        )

    def get_daily_vo2_max(self, start_date: str | date, end_date: str | date) -> JsonValue:
        self.calls.append(("get_daily_vo2_max", (start_date, end_date)))
        return self.daily_vo2_max_fn(start_date, end_date) if self.daily_vo2_max_fn else []

    def get_weight_measurements(self, start_date: str | date, end_date: str | date) -> JsonValue:
        self.calls.append(("get_weight_measurements", (start_date, end_date)))
        return (
            self.weight_fn(start_date, end_date) if self.weight_fn else {"dailyWeightSummaries": []}
        )

    def get_daily_hydration(self, start_date: str | date, end_date: str | date) -> JsonValue:
        self.calls.append(("get_daily_hydration", (start_date, end_date)))
        return self.hydration_fn(start_date, end_date) if self.hydration_fn else []

    def get_wellness_activity_summaries(
        self,
        start_date: str | date,
        end_date: str | date,
    ) -> JsonValue:
        self.calls.append(("get_wellness_activity_summaries", (start_date, end_date)))
        return self.wellness_fn(start_date, end_date) if self.wellness_fn else []

    def search_activities(
        self,
        *,
        start: int = 0,
        limit: int = 100,
        start_date: str | date | None = None,
        end_date: str | date | None = None,
    ) -> JsonValue:
        self.calls.append(("search_activities", (start, limit, start_date, end_date)))
        if self.search_activities_fn is None:
            return []
        return self.search_activities_fn(start, limit)

    def get_activity(self, activity_id: int | str) -> JsonValue:
        self.calls.append(("get_activity", (activity_id,)))
        return self.get_activity_fn(activity_id) if self.get_activity_fn else {}

    def download_activity(self, activity_id: int | str) -> bytes:
        self.calls.append(("download_activity", (activity_id,)))
        if self.download_activity_fn is None:
            return b""
        return self.download_activity_fn(activity_id)


def _assert_protocol_conformance(client: FakeGarminClient) -> GarminApiProtocol:
    return client


@pytest.fixture
def sample_payloads() -> dict[str, JsonValue]:
    """Realistic Garmin Personal API payloads matching live schema probes."""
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
