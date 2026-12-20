"""Application error hierarchy for garmin-analytic."""

from __future__ import annotations


class GarminAnalyticError(Exception):
    """Base exception for all garmin-analytic errors."""


class GarminNetworkError(GarminAnalyticError):
    """Raised when network retries to the Garmin Personal API are exhausted.

    Messages intentionally exclude request objects, auth headers, and secrets.
    """


class AuthError(GarminAnalyticError):
    """Raised when Garmin Personal API authentication fails.

    Messages intentionally exclude API keys, bearer tokens, and auth headers.
    """


class GarminHttpError(GarminAnalyticError):
    """Raised when a Garmin Personal API HTTP request fails."""

    def __init__(
        self,
        *,
        status_code: int,
        method: str,
        url: str,
        detail: str = "",
    ) -> None:
        self.status_code = status_code
        self.method = method
        self.url = url
        self.detail = detail
        message = f"{method} {url} returned HTTP {status_code}"
        if detail.strip():
            message = f"{message}: {detail.strip()}"
        super().__init__(message)


class StorageError(GarminAnalyticError):
    """Raised when SQLite schema migration or persistence fails."""


class FitExtractionError(GarminAnalyticError):
    """Raised when extracting or validating a downloaded .FIT archive fails."""
