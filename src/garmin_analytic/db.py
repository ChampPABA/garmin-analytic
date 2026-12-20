"""SQLite schema, connection setup, and persistence helpers."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA_SQL = """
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

DATE_TABLES: tuple[tuple[str, str], ...] = (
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


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def connect_db(db_path: Path) -> sqlite3.Connection:
    """Open SQLite connection with WAL mode and Row factory."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    """Create all tables and indexes if absent."""
    conn.executescript(SCHEMA_SQL)
    conn.commit()


def dump_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM sync_meta WHERE key = ?", (key,)).fetchone()
    return None if row is None else str(row["value"])


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        """
        INSERT INTO sync_meta (key, value, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET
            value = excluded.value,
            updated_at = excluded.updated_at
        """,
        (key, value, utc_now_iso()),
    )


def save_profile_snapshot(conn: sqlite3.Connection, kind: str, payload: Any) -> None:
    conn.execute(
        """
        INSERT INTO profile_snapshots (kind, fetched_at, payload_json)
        VALUES (?, ?, ?)
        ON CONFLICT(kind) DO UPDATE SET
            fetched_at = excluded.fetched_at,
            payload_json = excluded.payload_json
        """,
        (kind, utc_now_iso(), dump_json(payload)),
    )


def save_raw_response(
    conn: sqlite3.Connection,
    endpoint: str,
    range_start: str,
    range_end: str,
    payload: Any,
) -> None:
    conn.execute(
        """
        INSERT INTO raw_responses (endpoint, range_start, range_end, fetched_at, payload_json)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(endpoint, range_start, range_end) DO UPDATE SET
            fetched_at = excluded.fetched_at,
            payload_json = excluded.payload_json
        """,
        (endpoint, range_start, range_end, utc_now_iso(), dump_json(payload)),
    )


def record_chunk(
    conn: sqlite3.Connection,
    endpoint: str,
    chunk_start: str,
    chunk_end: str,
    status: str,
    *,
    record_count: int = 0,
    error: str | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO sync_chunks
            (endpoint, chunk_start, chunk_end, status, record_count, synced_at, error)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(endpoint, chunk_start, chunk_end) DO UPDATE SET
            status = excluded.status,
            record_count = excluded.record_count,
            synced_at = excluded.synced_at,
            error = excluded.error
        """,
        (endpoint, chunk_start, chunk_end, status, record_count, utc_now_iso(), error),
    )


def get_completed_chunks(
    conn: sqlite3.Connection,
    endpoint: str,
) -> set[tuple[str, str]]:
    rows = conn.execute(
        """
        SELECT chunk_start, chunk_end
        FROM sync_chunks
        WHERE endpoint = ? AND status = 'done'
        """,
        (endpoint,),
    ).fetchall()
    return {(str(row["chunk_start"]), str(row["chunk_end"])) for row in rows}


def upsert_rows(
    conn: sqlite3.Connection,
    table: str,
    pk_col: str,
    rows: Iterable[Mapping[str, Any]],
    *,
    preserve_cols: tuple[str, ...] = (),
) -> int:
    """Generic idempotent upsert helper for normalized tables."""
    row_list = list(rows)
    if not row_list:
        return 0

    now = utc_now_iso()
    columns = list(row_list[0].keys())
    if "updated_at" not in columns:
        columns.append("updated_at")

    preserve_set = set(preserve_cols) | {pk_col}
    update_cols = [c for c in columns if c not in preserve_set]
    placeholders = ", ".join("?" for _ in columns)
    col_sql = ", ".join(columns)
    update_sql = ", ".join(f"{c} = excluded.{c}" for c in update_cols)

    sql = (
        f"INSERT INTO {table} ({col_sql}) VALUES ({placeholders}) "
        f"ON CONFLICT({pk_col}) DO UPDATE SET {update_sql}"
    )

    values = [
        tuple(row.get(c, now if c == "updated_at" else None) for c in columns) for row in row_list
    ]
    conn.executemany(sql, values)
    return len(values)


def get_existing_activity_ids(conn: sqlite3.Connection) -> set[int]:
    rows = conn.execute("SELECT activity_id FROM activities").fetchall()
    return {int(row["activity_id"]) for row in rows}


def get_earliest_activity_date(conn: sqlite3.Connection) -> str | None:
    row = conn.execute(
        "SELECT MIN(substr(start_time_local, 1, 10)) AS d FROM activities"
    ).fetchone()
    if row is None or row["d"] is None:
        return None
    return str(row["d"])


def get_activities_for_fit(
    conn: sqlite3.Connection,
    *,
    retry_failed: bool = False,
    limit: int | None = None,
) -> list[sqlite3.Row]:
    statuses = ("pending", "failed") if retry_failed else ("pending",)
    placeholders = ", ".join("?" for _ in statuses)
    sql = (
        f"SELECT activity_id, start_time_local, activity_name, fit_status "
        f"FROM activities WHERE fit_status IN ({placeholders}) "
        f"ORDER BY COALESCE(start_time_gmt, start_time_local, '') DESC, activity_id DESC"
    )
    params: list[Any] = list(statuses)
    if limit is not None:
        sql += " LIMIT ?"
        params.append(limit)
    return conn.execute(sql, params).fetchall()


def update_activity_fit_status(
    conn: sqlite3.Connection,
    activity_id: int,
    status: str,
    *,
    fit_path: str | None = None,
) -> None:
    downloaded_at = utc_now_iso() if status == "downloaded" else None
    conn.execute(
        """
        UPDATE activities
        SET fit_status = ?,
            fit_path = COALESCE(?, fit_path),
            fit_downloaded_at = COALESCE(?, fit_downloaded_at),
            updated_at = ?
        WHERE activity_id = ?
        """,
        (status, fit_path, downloaded_at, utc_now_iso(), activity_id),
    )


def get_db_status(conn: sqlite3.Connection) -> dict[str, Any]:
    """Return row counts, min/max dates, chunk stats, and FIT download breakdown."""
    tables: dict[str, dict[str, Any]] = {}
    for table, date_expr in DATE_TABLES:
        row = conn.execute(
            f"SELECT COUNT(*) AS n, MIN({date_expr}) AS min_d, MAX({date_expr}) AS max_d "
            f"FROM {table}"
        ).fetchone()
        tables[table] = {
            "count": int(row["n"]),
            "min_date": row["min_d"],
            "max_date": row["max_d"],
        }

    raw_count = int(conn.execute("SELECT COUNT(*) FROM raw_responses").fetchone()[0])

    chunk_rows = conn.execute(
        """
        SELECT endpoint, status, COUNT(*) AS cnt
        FROM sync_chunks
        GROUP BY endpoint, status
        ORDER BY endpoint, status
        """
    ).fetchall()
    chunks: dict[str, dict[str, int]] = {}
    for row in chunk_rows:
        chunks.setdefault(str(row["endpoint"]), {})[str(row["status"])] = int(row["cnt"])

    fit_rows = conn.execute(
        "SELECT fit_status, COUNT(*) AS cnt FROM activities GROUP BY fit_status"
    ).fetchall()
    fit_status = {str(row["fit_status"]): int(row["cnt"]) for row in fit_rows}

    return {
        "tables": tables,
        "raw_responses": raw_count,
        "chunks": chunks,
        "fit_status": fit_status,
        "earliest_date_meta": get_meta(conn, "earliest_date"),
        "last_sync_at": get_meta(conn, "last_sync_at"),
    }
