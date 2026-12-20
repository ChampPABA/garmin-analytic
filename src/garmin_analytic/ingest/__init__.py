"""Ingestion pipeline, endpoint chunking, and hardened .FIT extraction."""

from .chunking import HEALTH_ENDPOINT_SPECS, HEALTH_ENDPOINTS, EndpointSpec, iter_date_chunks
from .fit import DEFAULT_MAX_FIT_BYTES, extract_activity_file, read_fit_dataframes
from .pipeline import (
    ActivitySyncResult,
    FitSyncResult,
    IngestionPipeline,
    SyncOptions,
    SyncReport,
)

__all__ = [
    "DEFAULT_MAX_FIT_BYTES",
    "HEALTH_ENDPOINTS",
    "HEALTH_ENDPOINT_SPECS",
    "ActivitySyncResult",
    "EndpointSpec",
    "FitSyncResult",
    "IngestionPipeline",
    "SyncOptions",
    "SyncReport",
    "extract_activity_file",
    "iter_date_chunks",
    "read_fit_dataframes",
]
