"""Endpoint metadata registry and inclusive date chunking."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta


@dataclass(frozen=True)
class EndpointSpec:
    """Range metadata for a single Garmin Personal API health endpoint."""

    name: str
    max_days: int


HEALTH_ENDPOINT_SPECS: tuple[EndpointSpec, ...] = (
    EndpointSpec("daily_summaries", max_days=365),
    EndpointSpec("daily_steps", max_days=28),
    EndpointSpec("daily_stress", max_days=28),
    EndpointSpec("daily_sleep", max_days=31),
    EndpointSpec("daily_hrv", max_days=28),
    EndpointSpec("daily_body_battery", max_days=28),
    EndpointSpec("daily_vo2_max", max_days=28),
    EndpointSpec("weight_measurements", max_days=28),
    EndpointSpec("daily_hydration", max_days=28),
)

HEALTH_ENDPOINTS: tuple[str, ...] = tuple(spec.name for spec in HEALTH_ENDPOINT_SPECS)


def iter_date_chunks(
    start_date: date,
    end_date: date,
    chunk_days: int = 28,
) -> list[tuple[date, date]]:
    """Split an inclusive date range into non-overlapping inclusive chunks."""
    if chunk_days < 1:
        raise ValueError("chunk_days must be >= 1")
    if end_date < start_date:
        return []

    chunks: list[tuple[date, date]] = []
    cursor = start_date
    while cursor <= end_date:
        chunk_end = min(cursor + timedelta(days=chunk_days - 1), end_date)
        chunks.append((cursor, chunk_end))
        cursor = chunk_end + timedelta(days=1)
    return chunks
