"""Chunked, resumable Garmin Connect Personal API sync pipeline."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from garmin_personal_api.errors import GarminPersonalApiError, HttpError
from rich.console import Console
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeElapsedColumn,
)

from .api import ResilientGarminClient
from .db import (
    get_activities_for_fit,
    get_completed_chunks,
    get_earliest_activity_date,
    get_existing_activity_ids,
    get_meta,
    record_chunk,
    save_profile_snapshot,
    save_raw_response,
    set_meta,
    update_activity_fit_status,
    utc_now_iso,
)
from .fit_reader import extract_activity_file
from .normalize import normalize_and_upsert, normalize_daily_summaries

logger = logging.getLogger(__name__)

HEALTH_ENDPOINTS: tuple[str, ...] = (
    "daily_summaries",
    "daily_steps",
    "daily_stress",
    "daily_sleep",
    "daily_hrv",
    "daily_body_battery",
    "daily_vo2_max",
    "weight_measurements",
    "daily_hydration",
)


@dataclass(frozen=True)
class ActivitySyncResult:
    fetched: int
    newly_inserted: int
    earliest_activity_date: str | None


@dataclass(frozen=True)
class FitSyncResult:
    downloaded: int
    reused_existing: int
    unavailable: int
    failed: int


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


def _has_meaningful_summary(row: dict[str, Any]) -> bool:
    return any(
        row.get(col) is not None
        for col in (
            "steps",
            "distance_m",
            "total_kcal",
            "active_kcal",
            "resting_hr",
            "avg_stress",
            "bb_highest",
            "moderate_intensity_min",
            "vigorous_intensity_min",
            "avg_spo2",
        )
    )


def sync_profile(client: ResilientGarminClient, conn: sqlite3.Connection) -> None:
    """Fetch profile settings, heart-rate zones, and activity types."""
    snapshots = (
        ("user_profile_settings", client.get_user_profile_settings),
        ("heart_rate_zones", client.get_heart_rate_zones),
        ("activity_types", client.get_activity_types),
    )
    for kind, fn in snapshots:
        try:
            payload = fn()
            save_profile_snapshot(conn, kind, payload)
        except HttpError as exc:
            logger.warning("Skipping profile snapshot %s (HTTP %s)", kind, exc.status_code)
    conn.commit()


def sync_activities(
    client: ResilientGarminClient,
    conn: sqlite3.Connection,
    *,
    full: bool = False,
    page_size: int = 100,
    console: Console | None = None,
) -> ActivitySyncResult:
    """Paginate activities and upsert into SQLite, preserving existing FIT status."""
    existing_ids = get_existing_activity_ids(conn)
    offset = 0
    fetched = 0
    newly_inserted = 0

    while True:
        payload = client.search_activities(start=offset, limit=page_size)
        if not isinstance(payload, list) or not payload:
            break

        page_ids = [
            int(item["activityId"])
            for item in payload
            if isinstance(item, dict) and item.get("activityId") is not None
        ]
        new_in_page = [aid for aid in page_ids if aid not in existing_ids]

        range_end = f"offset={offset + len(payload) - 1}"
        save_raw_response(conn, "activities", f"offset={offset}", range_end, payload)
        normalize_and_upsert(conn, "activities", payload)
        conn.commit()

        fetched += len(payload)
        newly_inserted += len(new_in_page)
        existing_ids.update(page_ids)

        if console is not None:
            console.log(
                f"[activities] offset={offset} fetched={len(payload)} new={len(new_in_page)}"
            )

        if not full and page_ids and not new_in_page:
            break
        if len(payload) < page_size:
            break
        offset += len(payload)

    earliest = get_earliest_activity_date(conn)
    return ActivitySyncResult(
        fetched=fetched,
        newly_inserted=newly_inserted,
        earliest_activity_date=earliest,
    )


def discover_earliest_date(
    client: ResilientGarminClient,
    conn: sqlite3.Connection,
    *,
    start_from: date | None = None,
    floor_date: date = date(2010, 1, 1),
    window_days: int = 180,
    force_rediscover: bool = False,
    console: Console | None = None,
) -> date:
    """Walk backward on daily_summaries to find the earliest date with real data."""
    if not force_rediscover:
        cached = get_meta(conn, "earliest_date")
        if cached:
            return date.fromisoformat(cached)

    today = date.today()
    earliest_act_str = get_earliest_activity_date(conn)
    earliest_act_date = date.fromisoformat(earliest_act_str) if earliest_act_str else None

    if start_from is not None:
        cursor_end = min(start_from, today)
    elif earliest_act_date is not None:
        cursor_end = min(earliest_act_date, today)
    else:
        cursor_end = today

    earliest_found: date | None = earliest_act_date
    empty_days_streak = 0
    max_empty_days = 730  # 2 consecutive empty years

    while cursor_end >= floor_date:
        cursor_start = max(floor_date, cursor_end - timedelta(days=window_days - 1))
        try:
            payload = client.get_daily_summaries(cursor_start, cursor_end)
        except HttpError as exc:
            logger.warning(
                "Earliest-date probe failed for %s..%s (HTTP %s); stopping probe",
                cursor_start,
                cursor_end,
                exc.status_code,
            )
            break

        rows = normalize_daily_summaries(payload)
        meaningful_dates = sorted(
            date.fromisoformat(r["calendar_date"]) for r in rows if _has_meaningful_summary(r)
        )
        span_days = (cursor_end - cursor_start).days + 1
        if meaningful_dates:
            candidate = meaningful_dates[0]
            earliest_found = candidate if earliest_found is None else min(earliest_found, candidate)
            empty_days_streak = 0
            if console is not None:
                console.log(
                    f"[discover] {cursor_start}..{cursor_end} -> earliest so far: {earliest_found}"
                )
        else:
            empty_days_streak += span_days
            if console is not None:
                console.log(
                    f"[discover] {cursor_start}..{cursor_end} -> empty "
                    f"(streak {empty_days_streak}d)"
                )
            if empty_days_streak >= max_empty_days:
                break

        cursor_end = cursor_start - timedelta(days=1)

    resolved = earliest_found or (today - timedelta(days=365))
    set_meta(conn, "earliest_date", resolved.isoformat())
    conn.commit()
    return resolved


def _endpoint_fetcher(
    client: ResilientGarminClient,
    endpoint: str,
) -> Callable[[date, date], Any]:
    mapping: dict[str, Callable[[date, date], Any]] = {
        "daily_summaries": client.get_daily_summaries,
        "daily_steps": client.get_daily_steps,
        "daily_stress": client.get_daily_stress,
        "daily_sleep": client.get_daily_sleep_summaries,
        "daily_hrv": client.get_daily_hrv_summaries,
        "daily_body_battery": client.get_daily_body_battery,
        "daily_vo2_max": client.get_daily_vo2_max,
        "weight_measurements": client.get_weight_measurements,
        "daily_hydration": client.get_daily_hydration,
    }
    if endpoint not in mapping:
        raise ValueError(f"Unknown health endpoint: {endpoint}")
    return mapping[endpoint]


def sync_health(
    client: ResilientGarminClient,
    conn: sqlite3.Connection,
    start_date: date,
    end_date: date,
    *,
    chunk_days: int = 28,
    recent_refresh_days: int = 7,
    force: bool = False,
    endpoints: list[str] | None = None,
    console: Console | None = None,
) -> dict[str, int]:
    """Sync all health endpoints in resumable inclusive date chunks."""
    selected = list(endpoints or HEALTH_ENDPOINTS)
    chunks = iter_date_chunks(start_date, end_date, chunk_days=chunk_days)
    refresh_cutoff = end_date - timedelta(days=max(0, recent_refresh_days))
    totals: dict[str, int] = {ep: 0 for ep in selected}

    completed_by_ep = {ep: get_completed_chunks(conn, ep) for ep in selected}
    work_items: list[tuple[str, date, date]] = []
    for ep in selected:
        done = completed_by_ep[ep]
        for c_start, c_end in chunks:
            key = (c_start.isoformat(), c_end.isoformat())
            is_recent = c_end >= refresh_cutoff
            if not force and not is_recent and key in done:
                continue
            work_items.append((ep, c_start, c_end))

    if not work_items:
        return totals

    def _run_one(ep: str, c_start: date, c_end: date) -> int:
        fetcher = _endpoint_fetcher(client, ep)
        s_iso = c_start.isoformat()
        e_iso = c_end.isoformat()
        try:
            payload = fetcher(c_start, c_end)
            save_raw_response(conn, ep, s_iso, e_iso, payload)
            count = normalize_and_upsert(conn, ep, payload)
            record_chunk(conn, ep, s_iso, e_iso, "done", record_count=count)
            conn.commit()
            return count
        except HttpError as exc:
            status = (
                f"skipped_http_{exc.status_code}" if exc.status_code in (400, 403, 404) else "error"
            )
            record_chunk(conn, ep, s_iso, e_iso, status, error=f"HTTP {exc.status_code}")
            conn.commit()
            logger.warning("Chunk %s %s..%s failed: HTTP %s", ep, s_iso, e_iso, exc.status_code)
            return 0

    if console is None:
        for ep, c_start, c_end in work_items:
            totals[ep] += _run_one(ep, c_start, c_end)
    else:
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            MofNCompleteColumn(),
            TimeElapsedColumn(),
            console=console,
        ) as progress:
            task = progress.add_task("Syncing health data", total=len(work_items))
            for ep, c_start, c_end in work_items:
                progress.update(
                    task,
                    description=f"[cyan]{ep}[/cyan] {c_start}..{c_end}",
                )
                totals[ep] += _run_one(ep, c_start, c_end)
                progress.advance(task)

    set_meta(conn, "last_sync_at", utc_now_iso())
    conn.commit()
    return totals


def sync_fit_files(
    client: ResilientGarminClient,
    conn: sqlite3.Connection,
    fit_dir: Path,
    *,
    limit: int | None = None,
    retry_failed: bool = False,
    console: Console | None = None,
) -> FitSyncResult:
    """Download and extract original .FIT files for pending activities."""
    fit_dir.mkdir(parents=True, exist_ok=True)
    rows = get_activities_for_fit(conn, retry_failed=retry_failed, limit=limit)

    downloaded = 0
    reused_existing = 0
    unavailable = 0
    failed = 0

    if not rows:
        return FitSyncResult(0, 0, 0, 0)

    def _handle_row(row: sqlite3.Row) -> None:
        nonlocal downloaded, reused_existing, unavailable, failed
        activity_id = int(row["activity_id"])
        existing_fit = fit_dir / f"{activity_id}.fit"
        if existing_fit.exists() and existing_fit.stat().st_size > 0:
            update_activity_fit_status(
                conn,
                activity_id,
                "downloaded",
                fit_path=str(existing_fit),
            )
            conn.commit()
            reused_existing += 1
            return

        try:
            raw_bytes = client.download_activity(activity_id)
            out_path = extract_activity_file(raw_bytes, activity_id, fit_dir)
            update_activity_fit_status(
                conn,
                activity_id,
                "downloaded",
                fit_path=str(out_path),
            )
            conn.commit()
            downloaded += 1
        except HttpError as exc:
            if exc.status_code in (204, 404):
                update_activity_fit_status(conn, activity_id, "unavailable")
                unavailable += 1
            else:
                logger.warning("FIT download failed for %s: HTTP %s", activity_id, exc.status_code)
                update_activity_fit_status(conn, activity_id, "failed")
                failed += 1
            conn.commit()
        except GarminPersonalApiError as exc:
            if "empty" in str(exc).lower():
                update_activity_fit_status(conn, activity_id, "unavailable")
                unavailable += 1
            else:
                logger.warning("FIT download failed for %s: %s", activity_id, exc)
                update_activity_fit_status(conn, activity_id, "failed")
                failed += 1
            conn.commit()
        except Exception as exc:
            logger.warning("FIT extract failed for %s: %s", activity_id, exc)
            update_activity_fit_status(conn, activity_id, "failed")
            failed += 1
            conn.commit()

    if console is None:
        for row in rows:
            _handle_row(row)
    else:
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            MofNCompleteColumn(),
            TimeElapsedColumn(),
            console=console,
        ) as progress:
            task = progress.add_task("Downloading .FIT files", total=len(rows))
            for row in rows:
                aid = int(row["activity_id"])
                progress.update(task, description=f"[green]FIT[/green] activity {aid}")
                _handle_row(row)
                progress.advance(task)

    return FitSyncResult(
        downloaded=downloaded,
        reused_existing=reused_existing,
        unavailable=unavailable,
        failed=failed,
    )
