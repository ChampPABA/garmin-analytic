"""Resilient adapter around the official Garmin Connect Personal API SDK."""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Callable
from datetime import date
from typing import TypeVar

import requests
from garmin_personal_api import (
    GarminPersonalApiClient,
    PersonalApiAuthenticator,
    resolve_api_key,
)
from garmin_personal_api.errors import GarminPersonalApiError, HttpError

from ..errors import AuthError, FitExtractionError, GarminHttpError, GarminNetworkError
from .protocol import JsonValue

logger = logging.getLogger(__name__)

T = TypeVar("T")

RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


def _sanitize_text(text: str, secrets: tuple[str, ...]) -> str:
    """Remove any known secret values from error text before raising or logging."""
    cleaned = text
    for secret in secrets:
        if secret:
            cleaned = cleaned.replace(secret, "[REDACTED]")
    return cleaned


class ResilientGarminClient:
    """Handles token refresh on HTTP 401, backoff on 429/5xx, and polite pacing."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        request_delay_sec: float = 0.25,
        max_attempts: int = 6,
        base_backoff_sec: float = 2.0,
        max_backoff_sec: float = 60.0,
        authenticator: PersonalApiAuthenticator | None = None,
        api_client: GarminPersonalApiClient | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        try:
            self._api_key = resolve_api_key(api_key)
        except GarminPersonalApiError:
            raise AuthError(
                "Missing or invalid Garmin Personal API key. Set GARMIN_PERSONAL_API_KEY in .env."
            ) from None

        self._request_delay_sec = max(0.0, request_delay_sec)
        self._max_attempts = max(1, max_attempts)
        self._base_backoff_sec = base_backoff_sec
        self._max_backoff_sec = max_backoff_sec
        self._sleep = sleep_fn
        self._clock = clock_fn
        self._last_request_at: float | None = None
        self._bearer_token = ""

        self._owns_authenticator = authenticator is None
        self._authenticator = authenticator or PersonalApiAuthenticator()
        self._owns_client = api_client is None

        if api_client is None:
            try:
                token = self._obtain_token(force_refresh=False)
            except Exception:
                if self._owns_authenticator:
                    self._authenticator.close()
                raise
            self._client = GarminPersonalApiClient(token)
        else:
            self._client = api_client

    def _secrets(self) -> tuple[str, ...]:
        return (self._api_key, self._bearer_token)

    def _obtain_token(self, *, force_refresh: bool) -> str:
        try:
            token = self._authenticator.obtain_token(self._api_key, force_refresh=force_refresh)
        except HttpError as exc:
            raise AuthError(f"Garmin token exchange failed (HTTP {exc.status_code}).") from None
        except GarminPersonalApiError:
            raise AuthError("Garmin token exchange failed.") from None
        except requests.RequestException as exc:
            raise AuthError(
                f"Garmin token exchange network error ({type(exc).__name__})."
            ) from None
        self._bearer_token = token.access_token
        return token.access_token

    def close(self) -> None:
        if self._owns_client:
            self._client.close()
        if self._owns_authenticator:
            self._authenticator.close()

    def __enter__(self) -> ResilientGarminClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def _pace(self) -> None:
        if self._request_delay_sec <= 0:
            return
        now = self._clock()
        if self._last_request_at is not None:
            elapsed = now - self._last_request_at
            remaining = self._request_delay_sec - elapsed
            if remaining > 0:
                self._sleep(remaining)
        self._last_request_at = self._clock()

    def _refresh_token(self) -> None:
        logger.info("Refreshing Garmin Personal API bearer token")
        new_token = self._obtain_token(force_refresh=True)
        self._client.update_bearer_token(new_token)

    def _to_http_error(self, exc: HttpError) -> GarminHttpError:
        detail = _sanitize_text(exc.response_text, self._secrets())
        return GarminHttpError(
            status_code=exc.status_code,
            method=exc.method,
            url=_sanitize_text(exc.url, self._secrets()),
            detail=detail[:300],
        )

    def call(self, fn: Callable[..., T], *args: object, **kwargs: object) -> T:
        """Invoke an SDK method with 401 refresh and exponential backoff retries."""
        refreshed_for_401 = False
        attempt = 0

        while True:
            self._pace()
            try:
                return fn(*args, **kwargs)
            except HttpError as exc:
                if exc.status_code == 401:
                    if not refreshed_for_401:
                        refreshed_for_401 = True
                        self._refresh_token()
                        continue
                    raise AuthError(
                        "Garmin API authentication failed after token refresh (HTTP 401)."
                    ) from None

                if exc.status_code in RETRYABLE_STATUS_CODES and attempt + 1 < self._max_attempts:
                    delay = min(
                        self._max_backoff_sec,
                        self._base_backoff_sec * (2**attempt),
                    ) + random.uniform(0.0, 1.0)
                    logger.warning(
                        "HTTP %s on %s; retry %d/%d in %.1fs",
                        exc.status_code,
                        _sanitize_text(exc.url, self._secrets()),
                        attempt + 1,
                        self._max_attempts,
                        delay,
                    )
                    attempt += 1
                    self._sleep(delay)
                    continue

                raise self._to_http_error(exc) from None
            except requests.RequestException as exc:
                if attempt + 1 >= self._max_attempts:
                    raise GarminNetworkError(
                        f"Garmin API network error ({type(exc).__name__})."
                    ) from None
                delay = min(
                    self._max_backoff_sec,
                    self._base_backoff_sec * (2**attempt),
                ) + random.uniform(0.0, 1.0)
                logger.warning(
                    "Network error (%s); retry %d/%d in %.1fs",
                    type(exc).__name__,
                    attempt + 1,
                    self._max_attempts,
                    delay,
                )
                attempt += 1
                self._sleep(delay)

    def get_user_profile_settings(self) -> JsonValue:
        return self.call(self._client.get_user_profile_settings)

    def get_heart_rate_zones(self) -> JsonValue:
        return self.call(self._client.get_heart_rate_zones)

    def get_activity_types(self) -> JsonValue:
        return self.call(self._client.get_activity_types)

    def get_daily_summaries(self, start_date: str | date, end_date: str | date) -> JsonValue:
        return self.call(self._client.get_daily_summaries, start_date, end_date)

    def get_daily_steps(self, start_date: str | date, end_date: str | date) -> JsonValue:
        return self.call(self._client.get_daily_steps, start_date, end_date)

    def get_daily_stress(self, start_date: str | date, end_date: str | date) -> JsonValue:
        return self.call(self._client.get_daily_stress, start_date, end_date)

    def get_daily_sleep_summaries(
        self,
        start_date: str | date,
        end_date: str | date,
    ) -> JsonValue:
        return self.call(self._client.get_daily_sleep_summaries, start_date, end_date)

    def get_daily_hrv_summaries(self, start_date: str | date, end_date: str | date) -> JsonValue:
        return self.call(self._client.get_daily_hrv_summaries, start_date, end_date)

    def get_daily_body_battery(self, start_date: str | date, end_date: str | date) -> JsonValue:
        return self.call(self._client.get_daily_body_battery, start_date, end_date)

    def get_daily_vo2_max(self, start_date: str | date, end_date: str | date) -> JsonValue:
        return self.call(self._client.get_daily_vo2_max, start_date, end_date)

    def get_weight_measurements(self, start_date: str | date, end_date: str | date) -> JsonValue:
        return self.call(self._client.get_weight_measurements, start_date, end_date)

    def get_daily_hydration(self, start_date: str | date, end_date: str | date) -> JsonValue:
        return self.call(self._client.get_daily_hydration, start_date, end_date)

    def get_wellness_activity_summaries(
        self,
        start_date: str | date,
        end_date: str | date,
    ) -> JsonValue:
        return self.call(self._client.get_wellness_activity_summaries, start_date, end_date)

    def search_activities(
        self,
        *,
        start: int = 0,
        limit: int = 100,
        start_date: str | date | None = None,
        end_date: str | date | None = None,
    ) -> JsonValue:
        return self.call(
            self._client.search_activities,
            start=start,
            limit=limit,
            start_date=start_date,
            end_date=end_date,
        )

    def get_activity(self, activity_id: int | str) -> JsonValue:
        return self.call(self._client.get_activity, activity_id)

    def download_activity(self, activity_id: int | str) -> bytes:
        try:
            return self.call(self._client.download_activity, activity_id)
        except GarminPersonalApiError as exc:
            if "empty" in str(exc).lower():
                return b""
            raise FitExtractionError(f"Activity {activity_id} download rejected by SDK.") from None
