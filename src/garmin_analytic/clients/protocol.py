"""Typing seam for Garmin Connect Personal API clients."""

from __future__ import annotations

from datetime import date
from typing import Any, Protocol

JsonValue = dict[str, Any] | list[Any] | str | int | float | bool | None


class GarminApiProtocol(Protocol):
    """Protocol implemented by both the live resilient client and test fakes."""

    def get_user_profile_settings(self) -> JsonValue: ...

    def get_heart_rate_zones(self) -> JsonValue: ...

    def get_activity_types(self) -> JsonValue: ...

    def get_daily_summaries(self, start_date: str | date, end_date: str | date) -> JsonValue: ...

    def get_daily_steps(self, start_date: str | date, end_date: str | date) -> JsonValue: ...

    def get_daily_stress(self, start_date: str | date, end_date: str | date) -> JsonValue: ...

    def get_daily_sleep_summaries(
        self,
        start_date: str | date,
        end_date: str | date,
    ) -> JsonValue: ...

    def get_daily_hrv_summaries(
        self,
        start_date: str | date,
        end_date: str | date,
    ) -> JsonValue: ...

    def get_daily_body_battery(
        self,
        start_date: str | date,
        end_date: str | date,
    ) -> JsonValue: ...

    def get_daily_vo2_max(self, start_date: str | date, end_date: str | date) -> JsonValue: ...

    def get_weight_measurements(
        self,
        start_date: str | date,
        end_date: str | date,
    ) -> JsonValue: ...

    def get_daily_hydration(self, start_date: str | date, end_date: str | date) -> JsonValue: ...

    def get_wellness_activity_summaries(
        self,
        start_date: str | date,
        end_date: str | date,
    ) -> JsonValue: ...

    def search_activities(
        self,
        *,
        start: int = 0,
        limit: int = 100,
        start_date: str | date | None = None,
        end_date: str | date | None = None,
    ) -> JsonValue: ...

    def get_activity(self, activity_id: int | str) -> JsonValue: ...

    def download_activity(self, activity_id: int | str) -> bytes: ...
