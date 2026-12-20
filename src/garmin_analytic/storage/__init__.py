"""SQLite storage seam with versioned migrations and payload normalizers."""

from .normalizers import (
    NORMALIZERS,
    normalize_and_upsert,
    normalize_daily_summaries,
    rebuild_all_normalized,
)
from .repository import ActivityFitCandidate, GarminRepository, RawResponseRow, utc_now_iso
from .schema import ANALYTICAL_TABLES, CURRENT_SCHEMA_VERSION, TABLE_COLUMNS

__all__ = [
    "ANALYTICAL_TABLES",
    "CURRENT_SCHEMA_VERSION",
    "NORMALIZERS",
    "TABLE_COLUMNS",
    "ActivityFitCandidate",
    "GarminRepository",
    "RawResponseRow",
    "normalize_and_upsert",
    "normalize_daily_summaries",
    "rebuild_all_normalized",
    "utc_now_iso",
]
