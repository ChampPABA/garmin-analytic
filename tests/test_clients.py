from __future__ import annotations

import logging
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from garmin_personal_api.auth import BearerToken
from garmin_personal_api.errors import HttpError

from garmin_analytic.clients import ResilientGarminClient
from garmin_analytic.config import Settings
from garmin_analytic.errors import AuthError, GarminHttpError


def _sdk_http_error(
    status_code: int,
    *,
    url: str = "https://example.test/api",
    text: str | None = None,
) -> HttpError:
    return HttpError(
        status_code=status_code,
        method="GET",
        url=url,
        response_text=text if text is not None else f"error {status_code}",
    )


def test_missing_api_key_raises_auth_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("GARMIN_PERSONAL_API_KEY", raising=False)
    monkeypatch.setattr(
        "garmin_personal_api.api_keys.DEFAULT_API_KEY_FILE",
        tmp_path / "missing-key-file",
    )

    with pytest.raises(AuthError):
        ResilientGarminClient(api_key="")

    with pytest.raises(AuthError):
        ResilientGarminClient(api_key=None)


def test_401_refreshes_once_and_does_not_leak_secrets(caplog: pytest.LogCaptureFixture) -> None:
    secret_key = "SECRET_KEY_123"
    secret_token = "SECRET_JWT_456"

    auth = MagicMock()
    auth.obtain_token.return_value = BearerToken(access_token=secret_token, expires_at=9999999999.0)

    api = MagicMock()
    api.get_user_profile_settings.side_effect = [
        _sdk_http_error(401, text=f"bad key {secret_key}"),
        {"ok": True},
    ]

    with caplog.at_level(logging.DEBUG):
        client = ResilientGarminClient(
            api_key=secret_key,
            request_delay_sec=0.0,
            authenticator=auth,
            api_client=api,
            sleep_fn=lambda _: None,
        )
        assert client.get_user_profile_settings() == {"ok": True}
        auth.obtain_token.assert_called_once_with(secret_key, force_refresh=True)
        api.update_bearer_token.assert_called_once_with(secret_token)

        # Second consecutive 401 on a fresh call raises AuthError without leaking secrets
        api.get_user_profile_settings.side_effect = [
            _sdk_http_error(401, text=f"bad token {secret_token}"),
            _sdk_http_error(401, text=f"still bad {secret_key} {secret_token}"),
        ]
        with pytest.raises(AuthError) as exc_info:
            client.get_user_profile_settings()

    err_text = str(exc_info.value)
    assert secret_key not in err_text
    assert secret_token not in err_text
    assert secret_key not in caplog.text
    assert secret_token not in caplog.text


def test_429_and_5xx_retry_with_backoff_and_exhaustion() -> None:
    sleeps: list[float] = []
    auth = MagicMock()
    api = MagicMock()
    api.get_daily_steps.side_effect = [
        _sdk_http_error(429),
        _sdk_http_error(503),
        [{"calendarDate": "2026-01-01", "totalSteps": 5000}],
    ]

    client = ResilientGarminClient(
        api_key="dummy-key",
        request_delay_sec=0.0,
        max_attempts=4,
        authenticator=auth,
        api_client=api,
        sleep_fn=sleeps.append,
    )
    result = client.get_daily_steps("2026-01-01", "2026-01-01")
    assert result == [{"calendarDate": "2026-01-01", "totalSteps": 5000}]
    assert len(sleeps) == 2
    assert sleeps[0] >= 2.0
    assert sleeps[1] >= 4.0

    # Exhaustion raises GarminHttpError
    sleeps.clear()
    api.get_daily_steps.side_effect = [_sdk_http_error(429)] * 4
    with pytest.raises(GarminHttpError) as exc_info:
        client.get_daily_steps("2026-01-01", "2026-01-01")
    assert exc_info.value.status_code == 429
    assert len(sleeps) == 3


def test_404_propagates_without_retry() -> None:
    auth = MagicMock()
    api = MagicMock()
    api.download_activity.side_effect = _sdk_http_error(404)

    client = ResilientGarminClient(
        api_key="dummy-key",
        request_delay_sec=0.0,
        authenticator=auth,
        api_client=api,
        sleep_fn=lambda _: None,
    )
    with pytest.raises(GarminHttpError) as exc_info:
        client.download_activity(12345)

    assert exc_info.value.status_code == 404
    assert api.download_activity.call_count == 1


def test_settings_validation(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "garmin.db"
    fit_dir = tmp_path / "data" / "fit"
    reports_dir = tmp_path / "reports"

    with pytest.raises(ValueError, match="request_delay_sec"):
        Settings(
            project_root=tmp_path,
            db_path=db_path,
            fit_dir=fit_dir,
            reports_dir=reports_dir,
            request_delay_sec=-0.1,
        )

    with pytest.raises(ValueError, match="chunk_days"):
        Settings(
            project_root=tmp_path,
            db_path=db_path,
            fit_dir=fit_dir,
            reports_dir=reports_dir,
            chunk_days=0,
        )

    with pytest.raises(ValueError, match="recent_refresh_days"):
        Settings(
            project_root=tmp_path,
            db_path=db_path,
            fit_dir=fit_dir,
            reports_dir=reports_dir,
            recent_refresh_days=-1,
        )


def test_token_exchange_error_has_no_secret_cause(monkeypatch: pytest.MonkeyPatch) -> None:
    import requests
    from garmin_personal_api.errors import GarminPersonalApiError

    secret_key = "TOP_SECRET_API_KEY"
    auth = MagicMock()
    auth.obtain_token.side_effect = _sdk_http_error(403, text=f"denied {secret_key}")

    with pytest.raises(AuthError) as exc_info:
        ResilientGarminClient(api_key=secret_key, authenticator=auth)

    assert secret_key not in str(exc_info.value)
    assert exc_info.value.__cause__ is None
    # Caller-owned authenticator must not be closed by ResilientGarminClient
    auth.close.assert_not_called()

    # Internally created authenticator must be closed on init failure
    owned_auth = MagicMock()
    owned_auth.obtain_token.side_effect = _sdk_http_error(403, text=f"denied {secret_key}")
    monkeypatch.setattr(
        "garmin_analytic.clients.garmin.PersonalApiAuthenticator",
        lambda: owned_auth,
    )
    with pytest.raises(AuthError):
        ResilientGarminClient(api_key=secret_key)
    owned_auth.close.assert_called_once()

    # RequestException during call retries and redacts secrets in GarminHttpError
    auth2 = MagicMock()
    api2 = MagicMock()
    api2.download_activity.side_effect = GarminPersonalApiError(
        "The original activity file response was empty"
    )
    client = ResilientGarminClient(
        api_key=secret_key,
        request_delay_sec=0.0,
        max_attempts=2,
        authenticator=auth2,
        api_client=api2,
        sleep_fn=lambda _: None,
    )
    assert client.download_activity(123) == b""

    api2.get_daily_steps.side_effect = _sdk_http_error(400, text=f"bad {secret_key}")
    with pytest.raises(GarminHttpError) as http_exc:
        client.get_daily_steps("2026-01-01", "2026-01-01")
    assert secret_key not in str(http_exc.value)
    assert "[REDACTED]" in str(http_exc.value)

    api2.get_daily_steps.side_effect = [
        requests.ConnectionError("boom"),
        [{"calendarDate": "2026-01-01", "totalSteps": 100}],
    ]
    assert client.get_daily_steps("2026-01-01", "2026-01-01") == [
        {"calendarDate": "2026-01-01", "totalSteps": 100}
    ]

    # Exhausted RequestException translates to GarminNetworkError with no __cause__
    from garmin_analytic.errors import GarminNetworkError

    api2.get_daily_steps.side_effect = requests.ConnectionError(f"auth {secret_key}")
    with pytest.raises(GarminNetworkError) as net_exc:
        client.get_daily_steps("2026-01-01", "2026-01-01")
    assert net_exc.value.__cause__ is None
    assert secret_key not in str(net_exc.value)


def test_settings_rejects_non_finite_delay(tmp_path: Path) -> None:
    for bad in (float("nan"), float("inf")):
        with pytest.raises(ValueError, match="finite"):
            Settings(
                project_root=tmp_path,
                db_path=tmp_path / "data" / "garmin.db",
                fit_dir=tmp_path / "data" / "fit",
                reports_dir=tmp_path / "reports",
                request_delay_sec=bad,
            )
