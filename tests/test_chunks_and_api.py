from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import MagicMock

import pytest
from garmin_personal_api.auth import BearerToken
from garmin_personal_api.errors import HttpError

from garmin_analytic.api import ResilientGarminClient
from garmin_analytic.sync import iter_date_chunks


def _http_error(status_code: int, url: str = "https://example.test/api") -> HttpError:
    return HttpError(
        status_code=status_code,
        method="GET",
        url=url,
        response_text=f"error {status_code}",
    )


def test_iter_date_chunks_inclusive_28_day_boundaries() -> None:
    start = date(2024, 1, 1)  # leap year
    end = date(2024, 3, 15)
    chunks = iter_date_chunks(start, end, chunk_days=28)

    assert chunks[0][0] == start
    assert chunks[-1][1] == end
    for idx, (c_start, c_end) in enumerate(chunks):
        span = (c_end - c_start).days + 1
        assert 1 <= span <= 28
        if idx > 0:
            prev_end = chunks[idx - 1][1]
            assert c_start == prev_end + timedelta(days=1)


def test_iter_date_chunks_single_day_and_empty() -> None:
    d = date(2026, 6, 1)
    assert iter_date_chunks(d, d, chunk_days=28) == [(d, d)]
    assert iter_date_chunks(d, d - timedelta(days=1), chunk_days=28) == []


def test_resilient_client_refreshes_on_401_once() -> None:
    auth = MagicMock()
    auth.obtain_token.return_value = BearerToken(
        access_token="fresh-token", expires_at=9999999999.0
    )

    api = MagicMock()
    api.get_user_profile_settings.side_effect = [_http_error(401), {"ok": True}]

    client = ResilientGarminClient(
        api_key="dummy-key",
        request_delay_sec=0.0,
        authenticator=auth,
        api_client=api,
        sleep_fn=lambda _: None,
    )
    result = client.get_user_profile_settings()

    assert result == {"ok": True}
    auth.obtain_token.assert_called_once_with("dummy-key", force_refresh=True)
    api.update_bearer_token.assert_called_once_with("fresh-token")
    assert api.get_user_profile_settings.call_count == 2


def test_resilient_client_retries_429_with_backoff() -> None:
    sleeps: list[float] = []
    auth = MagicMock()
    api = MagicMock()
    api.get_daily_steps.side_effect = [
        _http_error(429),
        _http_error(429),
        [{"calendarDate": "2026-01-01", "totalSteps": 5000}],
    ]

    client = ResilientGarminClient(
        api_key="dummy-key",
        request_delay_sec=0.0,
        authenticator=auth,
        api_client=api,
        sleep_fn=sleeps.append,
    )
    result = client.get_daily_steps("2026-01-01", "2026-01-01")

    assert result == [{"calendarDate": "2026-01-01", "totalSteps": 5000}]
    assert len(sleeps) == 2
    assert sleeps[0] >= 2.0
    assert sleeps[1] >= 4.0


def test_resilient_client_does_not_retry_404() -> None:
    auth = MagicMock()
    api = MagicMock()
    api.download_activity.side_effect = _http_error(404)

    client = ResilientGarminClient(
        api_key="dummy-key",
        request_delay_sec=0.0,
        authenticator=auth,
        api_client=api,
        sleep_fn=lambda _: None,
    )
    with pytest.raises(HttpError) as exc_info:
        client.download_activity(12345)

    assert exc_info.value.status_code == 404
    assert api.download_activity.call_count == 1
