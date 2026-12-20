"""Deep SQLite repository encapsulating schema migration and allowlisted SQL."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from ..errors import StorageError
from .schema import ANALYTICAL_TABLES, DATE_TABLE_EXPRESSIONS, TABLE_COLUMNS, migrate_schema


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def dump_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


@dataclass(frozen=True)
class ActivityFitCandidate:
    """Minimal activity metadata needed by the .FIT download pipeline."""

    activity_id: int
    start_time_local: str | None
    activity_name: str | None
    fit_status: str


@dataclass(frozen=True)
class RawResponseRow:
    """Stored raw API response ready for offline re-normalization."""

    endpoint: str
    range_start: str
    range_end: str
    fetched_at: str
    payload_json: str


class GarminRepository:
    """Context-managed SQLite persistence layer with allowlisted SQL identifiers."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(db_path)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
        except sqlite3.Error as exc:
            if conn is not None:
                conn.close()
            raise StorageError(f"Failed to open SQLite database {db_path}: {exc}") from exc
        self._conn = conn

    def __enter__(self) -> GarminRepository:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        self._conn.close()

    def commit(self) -> None:
        self._conn.commit()

    def init_schema(self) -> int:
        return migrate_schema(self._conn)

    def schema_version(self) -> int:
        row = self._conn.execute("PRAGMA user_version").fetchone()
        return int(row[0]) if row is not None else 0

    def get_meta(self, key: str) -> str | None:
        row = self._conn.execute("SELECT value FROM sync_meta WHERE key = ?", (key,)).fetchone()
        return None if row is None else str(row["value"])

    def set_meta(self, key: str, value: str) -> None:
        self._conn.execute(
            """
            INSERT INTO sync_meta (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
            """,
            (key, value, utc_now_iso()),
        )

    def save_profile_snapshot(self, kind: str, payload: Any) -> None:
        self._conn.execute(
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
        self,
        endpoint: str,
        range_start: str,
        range_end: str,
        payload: Any,
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO raw_responses (endpoint, range_start, range_end, fetched_at, payload_json)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(endpoint, range_start, range_end) DO UPDATE SET
                fetched_at = excluded.fetched_at,
                payload_json = excluded.payload_json
            """,
            (endpoint, range_start, range_end, utc_now_iso(), dump_json(payload)),
        )

    def iter_raw_responses(self) -> Iterator[RawResponseRow]:
        cursor = self._conn.execute(
            """
            SELECT endpoint, range_start, range_end, fetched_at, payload_json
            FROM raw_responses
            ORDER BY fetched_at ASC
            """
        )
        for row in cursor:
            yield RawResponseRow(
                endpoint=str(row["endpoint"]),
                range_start=str(row["range_start"]),
                range_end=str(row["range_end"]),
                fetched_at=str(row["fetched_at"]),
                payload_json=str(row["payload_json"]),
            )

    def record_chunk(
        self,
        endpoint: str,
        chunk_start: str,
        chunk_end: str,
        status: str,
        *,
        record_count: int = 0,
        error: str | None = None,
    ) -> None:
        self._conn.execute(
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

    def get_completed_chunks(self, endpoint: str) -> set[tuple[str, str]]:
        rows = self._conn.execute(
            """
            SELECT chunk_start, chunk_end
            FROM sync_chunks
            WHERE endpoint = ? AND status = 'done'
            """,
            (endpoint,),
        ).fetchall()
        return {(str(row["chunk_start"]), str(row["chunk_end"])) for row in rows}

    def upsert_rows(
        self,
        table: str,
        pk_col: str,
        rows: Iterable[Mapping[str, Any]],
        *,
        preserve_cols: tuple[str, ...] = (),
    ) -> int:
        """Validate table/column names against allowlists and upsert rows idempotently."""
        allowed_cols = TABLE_COLUMNS.get(table)
        if allowed_cols is None:
            raise ValueError(f"Disallowed table name: {table}")
        if pk_col not in allowed_cols:
            raise ValueError(f"Disallowed primary key column '{pk_col}' for table '{table}'")
        for col in preserve_cols:
            if col not in allowed_cols:
                raise ValueError(f"Disallowed column '{col}' for table '{table}'")

        row_list = list(rows)
        if not row_list:
            return 0

        for row in row_list:
            if row.get(pk_col) is None:
                raise ValueError(
                    f"Missing primary key column '{pk_col}' in row for table '{table}'"
                )

        # Validate every key across all rows and preserve the union of columns.
        columns = list(dict.fromkeys(key for row in row_list for key in row))
        for key in columns:
            if key not in allowed_cols:
                raise ValueError(f"Disallowed column '{key}' for table '{table}'")
        if "updated_at" not in columns:
            columns.append("updated_at")

        now = utc_now_iso()
        preserve_set = set(preserve_cols) | {pk_col}
        update_cols = [c for c in columns if c not in preserve_set]
        placeholders = ", ".join("?" for _ in columns)
        col_sql = ", ".join(columns)

        if update_cols:
            update_sql = ", ".join(f"{c} = excluded.{c}" for c in update_cols)
            conflict_sql = f"ON CONFLICT({pk_col}) DO UPDATE SET {update_sql}"
        else:
            conflict_sql = f"ON CONFLICT({pk_col}) DO NOTHING"

        sql = f"INSERT INTO {table} ({col_sql}) VALUES ({placeholders}) {conflict_sql}"
        values = [
            tuple(row.get(c, now if c == "updated_at" else None) for c in columns)
            for row in row_list
        ]
        self._conn.executemany(sql, values)
        return len(values)

    def get_existing_activity_ids(self) -> set[int]:
        rows = self._conn.execute("SELECT activity_id FROM activities").fetchall()
        return {int(row["activity_id"]) for row in rows}

    def get_earliest_activity_date(self) -> str | None:
        row = self._conn.execute(
            "SELECT MIN(substr(start_time_local, 1, 10)) AS d FROM activities"
        ).fetchone()
        if row is None or row["d"] is None:
            return None
        return str(row["d"])

    def get_activities_for_fit(
        self,
        *,
        retry_failed: bool = False,
        limit: int | None = None,
    ) -> list[ActivityFitCandidate]:
        if limit is not None and limit < 0:
            raise ValueError("limit must be >= 0")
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
        rows = self._conn.execute(sql, params).fetchall()
        return [
            ActivityFitCandidate(
                activity_id=int(row["activity_id"]),
                start_time_local=(
                    None if row["start_time_local"] is None else str(row["start_time_local"])
                ),
                activity_name=(None if row["activity_name"] is None else str(row["activity_name"])),
                fit_status=str(row["fit_status"]),
            )
            for row in rows
        ]

    def update_activity_fit_status(
        self,
        activity_id: int,
        status: str,
        *,
        fit_path: str | None = None,
    ) -> None:
        downloaded_at = utc_now_iso() if status == "downloaded" else None
        self._conn.execute(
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

    def read_table_df(self, table_name: str) -> pd.DataFrame:
        """Load an allowlisted analytical table into a pandas DataFrame."""
        if table_name not in ANALYTICAL_TABLES:
            raise ValueError(f"Disallowed table name: {table_name}")
        df = pd.read_sql_query(f"SELECT * FROM {table_name}", self._conn)
        if "calendar_date" in df.columns and not df.empty:
            df["calendar_date"] = pd.to_datetime(df["calendar_date"])
            df = df.sort_values("calendar_date").reset_index(drop=True)
        if "start_time_local" in df.columns and not df.empty:
            df["start_time_local"] = pd.to_datetime(df["start_time_local"], errors="coerce")
        return df

    def get_db_status(self) -> dict[str, Any]:
        """Return row counts, min/max dates, chunk stats, and FIT download breakdown."""
        tables: dict[str, dict[str, Any]] = {}
        for table, date_expr in DATE_TABLE_EXPRESSIONS:
            row = self._conn.execute(
                f"SELECT COUNT(*) AS n, MIN({date_expr}) AS min_d, MAX({date_expr}) AS max_d "
                f"FROM {table}"
            ).fetchone()
            tables[table] = {
                "count": int(row["n"]),
                "min_date": row["min_d"],
                "max_date": row["max_d"],
            }

        raw_count = int(self._conn.execute("SELECT COUNT(*) FROM raw_responses").fetchone()[0])

        chunk_rows = self._conn.execute(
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

        fit_rows = self._conn.execute(
            "SELECT fit_status, COUNT(*) AS cnt FROM activities GROUP BY fit_status"
        ).fetchall()
        fit_status = {str(row["fit_status"]): int(row["cnt"]) for row in fit_rows}

        return {
            "schema_version": self.schema_version(),
            "tables": tables,
            "raw_responses": raw_count,
            "chunks": chunks,
            "fit_status": fit_status,
            "earliest_date_meta": self.get_meta("earliest_date"),
            "last_sync_at": self.get_meta("last_sync_at"),
        }
