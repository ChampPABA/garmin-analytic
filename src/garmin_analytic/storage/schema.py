"""Versioned SQLite schema definitions and allowlisted identifiers."""

from __future__ import annotations

import sqlite3

from ..errors import StorageError

CURRENT_SCHEMA_VERSION = 1

SCHEMA_V1_SQL = """
CREATE TABLE IF NOT EXISTS sync_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS profile_snapshots (
    kind TEXT PRIMARY KEY,
    fetched_at TEXT NOT NULL,
    payload_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS raw_responses (
    endpoint TEXT NOT NULL,
    range_start TEXT NOT NULL,
    range_end TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (endpoint, range_start, range_end)
);

CREATE TABLE IF NOT EXISTS sync_chunks (
    endpoint TEXT NOT NULL,
    chunk_start TEXT NOT NULL,
    chunk_end TEXT NOT NULL,
    status TEXT NOT NULL,
    record_count INTEGER NOT NULL DEFAULT 0,
    synced_at TEXT NOT NULL,
    error TEXT,
    PRIMARY KEY (endpoint, chunk_start, chunk_end)
);

CREATE TABLE IF NOT EXISTS daily_summaries (
    calendar_date TEXT PRIMARY KEY,
    steps INTEGER,
    distance_m REAL,
    total_kcal REAL,
    active_kcal REAL,
    bmr_kcal REAL,
    floors_ascended REAL,
    floors_descended REAL,
    min_hr INTEGER,
    max_hr INTEGER,
    resting_hr INTEGER,
    avg_stress INTEGER,
    max_stress INTEGER,
    bb_highest INTEGER,
    bb_lowest INTEGER,
    bb_charged INTEGER,
    bb_drained INTEGER,
    moderate_intensity_min INTEGER,
    vigorous_intensity_min INTEGER,
    avg_spo2 REAL,
    lowest_spo2 REAL,
    avg_waking_respiration REAL,
    raw_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_steps (
    calendar_date TEXT PRIMARY KEY,
    total_steps INTEGER,
    step_goal INTEGER,
    total_distance_m REAL,
    raw_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_stress (
    calendar_date TEXT PRIMARY KEY,
    overall_stress INTEGER,
    rest_duration_s INTEGER,
    low_duration_s INTEGER,
    medium_duration_s INTEGER,
    high_duration_s INTEGER,
    raw_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_sleep (
    calendar_date TEXT PRIMARY KEY,
    sleep_seconds INTEGER,
    deep_seconds INTEGER,
    light_seconds INTEGER,
    rem_seconds INTEGER,
    awake_seconds INTEGER,
    sleep_score INTEGER,
    avg_spo2 REAL,
    avg_respiration REAL,
    sleep_start_gmt INTEGER,
    sleep_end_gmt INTEGER,
    raw_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_hrv (
    calendar_date TEXT PRIMARY KEY,
    weekly_avg REAL,
    last_night_avg REAL,
    last_night_5min_high REAL,
    status TEXT,
    baseline_low_upper REAL,
    baseline_balanced_low REAL,
    baseline_balanced_upper REAL,
    raw_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_body_battery (
    calendar_date TEXT PRIMARY KEY,
    charged INTEGER,
    drained INTEGER,
    highest INTEGER,
    lowest INTEGER,
    start_level INTEGER,
    end_level INTEGER,
    raw_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_vo2_max (
    calendar_date TEXT PRIMARY KEY,
    vo2_max_generic REAL,
    vo2_max_running REAL,
    vo2_max_cycling REAL,
    fitness_age REAL,
    raw_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_hydration (
    calendar_date TEXT PRIMARY KEY,
    value_ml REAL,
    goal_ml REAL,
    sweat_loss_ml REAL,
    raw_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS weight_measurements (
    measurement_id TEXT PRIMARY KEY,
    calendar_date TEXT NOT NULL,
    timestamp_gmt INTEGER,
    weight_g REAL,
    bmi REAL,
    body_fat_pct REAL,
    body_water_pct REAL,
    bone_mass_g REAL,
    muscle_mass_g REAL,
    source_type TEXT,
    raw_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_weight_measurements_date
    ON weight_measurements (calendar_date);

CREATE TABLE IF NOT EXISTS activities (
    activity_id INTEGER PRIMARY KEY,
    activity_name TEXT,
    activity_type TEXT,
    start_time_local TEXT,
    start_time_gmt TEXT,
    duration_s REAL,
    moving_duration_s REAL,
    distance_m REAL,
    calories REAL,
    avg_hr REAL,
    max_hr REAL,
    avg_speed_mps REAL,
    max_speed_mps REAL,
    elevation_gain_m REAL,
    elevation_loss_m REAL,
    avg_cadence REAL,
    training_effect_aerobic REAL,
    training_effect_anaerobic REAL,
    vo2_max REAL,
    fit_path TEXT,
    fit_status TEXT NOT NULL DEFAULT 'pending',
    fit_downloaded_at TEXT,
    raw_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_activities_start_local
    ON activities (start_time_local);

CREATE INDEX IF NOT EXISTS idx_activities_fit_status
    ON activities (fit_status);
"""

TABLE_COLUMNS: dict[str, frozenset[str]] = {
    "daily_summaries": frozenset(
        {
            "calendar_date",
            "steps",
            "distance_m",
            "total_kcal",
            "active_kcal",
            "bmr_kcal",
            "floors_ascended",
            "floors_descended",
            "min_hr",
            "max_hr",
            "resting_hr",
            "avg_stress",
            "max_stress",
            "bb_highest",
            "bb_lowest",
            "bb_charged",
            "bb_drained",
            "moderate_intensity_min",
            "vigorous_intensity_min",
            "avg_spo2",
            "lowest_spo2",
            "avg_waking_respiration",
            "raw_json",
            "updated_at",
        }
    ),
    "daily_steps": frozenset(
        {
            "calendar_date",
            "total_steps",
            "step_goal",
            "total_distance_m",
            "raw_json",
            "updated_at",
        }
    ),
    "daily_stress": frozenset(
        {
            "calendar_date",
            "overall_stress",
            "rest_duration_s",
            "low_duration_s",
            "medium_duration_s",
            "high_duration_s",
            "raw_json",
            "updated_at",
        }
    ),
    "daily_sleep": frozenset(
        {
            "calendar_date",
            "sleep_seconds",
            "deep_seconds",
            "light_seconds",
            "rem_seconds",
            "awake_seconds",
            "sleep_score",
            "avg_spo2",
            "avg_respiration",
            "sleep_start_gmt",
            "sleep_end_gmt",
            "raw_json",
            "updated_at",
        }
    ),
    "daily_hrv": frozenset(
        {
            "calendar_date",
            "weekly_avg",
            "last_night_avg",
            "last_night_5min_high",
            "status",
            "baseline_low_upper",
            "baseline_balanced_low",
            "baseline_balanced_upper",
            "raw_json",
            "updated_at",
        }
    ),
    "daily_body_battery": frozenset(
        {
            "calendar_date",
            "charged",
            "drained",
            "highest",
            "lowest",
            "start_level",
            "end_level",
            "raw_json",
            "updated_at",
        }
    ),
    "daily_vo2_max": frozenset(
        {
            "calendar_date",
            "vo2_max_generic",
            "vo2_max_running",
            "vo2_max_cycling",
            "fitness_age",
            "raw_json",
            "updated_at",
        }
    ),
    "daily_hydration": frozenset(
        {
            "calendar_date",
            "value_ml",
            "goal_ml",
            "sweat_loss_ml",
            "raw_json",
            "updated_at",
        }
    ),
    "weight_measurements": frozenset(
        {
            "measurement_id",
            "calendar_date",
            "timestamp_gmt",
            "weight_g",
            "bmi",
            "body_fat_pct",
            "body_water_pct",
            "bone_mass_g",
            "muscle_mass_g",
            "source_type",
            "raw_json",
            "updated_at",
        }
    ),
    "activities": frozenset(
        {
            "activity_id",
            "activity_name",
            "activity_type",
            "start_time_local",
            "start_time_gmt",
            "duration_s",
            "moving_duration_s",
            "distance_m",
            "calories",
            "avg_hr",
            "max_hr",
            "avg_speed_mps",
            "max_speed_mps",
            "elevation_gain_m",
            "elevation_loss_m",
            "avg_cadence",
            "training_effect_aerobic",
            "training_effect_anaerobic",
            "vo2_max",
            "fit_path",
            "fit_status",
            "fit_downloaded_at",
            "raw_json",
            "updated_at",
        }
    ),
}

ANALYTICAL_TABLES: frozenset[str] = frozenset(TABLE_COLUMNS.keys())

DATE_TABLE_EXPRESSIONS: tuple[tuple[str, str], ...] = (
    ("daily_summaries", "calendar_date"),
    ("daily_steps", "calendar_date"),
    ("daily_stress", "calendar_date"),
    ("daily_sleep", "calendar_date"),
    ("daily_hrv", "calendar_date"),
    ("daily_body_battery", "calendar_date"),
    ("daily_vo2_max", "calendar_date"),
    ("daily_hydration", "calendar_date"),
    ("weight_measurements", "calendar_date"),
    ("activities", "substr(start_time_local, 1, 10)"),
)


def migrate_schema(conn: sqlite3.Connection) -> int:
    """Apply idempotent schema migrations and return the active user_version."""
    try:
        version_row = conn.execute("PRAGMA user_version").fetchone()
        current_version = int(version_row[0]) if version_row is not None else 0

        if current_version > CURRENT_SCHEMA_VERSION:
            raise StorageError(
                f"Database schema version {current_version} is newer than supported "
                f"version {CURRENT_SCHEMA_VERSION}."
            )

        if current_version < 1:
            conn.executescript(SCHEMA_V1_SQL)
            conn.execute(f"PRAGMA user_version = {CURRENT_SCHEMA_VERSION}")
            conn.commit()
            current_version = CURRENT_SCHEMA_VERSION

        return current_version
    except StorageError:
        raise
    except sqlite3.Error as exc:
        raise StorageError(f"SQLite schema migration failed: {exc}") from exc
