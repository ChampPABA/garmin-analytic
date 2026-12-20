"""Deep, resumable Garmin Connect Personal API ingestion pipeline."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeElapsedColumn,
)

from ..clients.protocol import GarminApiProtocol, JsonValue
from ..config import Settings
from ..errors import FitExtractionError, GarminHttpError, GarminNetworkError
from ..storage.normalizers import normalize_and_upsert, normalize_daily_summaries
from ..storage.repository import ActivityFitCandidate, GarminRepository, utc_now_iso
from .chunking import HEALTH_ENDPOINT_SPECS, HEALTH_ENDPOINTS, iter_date_chunks
from .fit import ALLOWED_ACTIVITY_SUFFIXES, extract_activity_file

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SyncOptions:
    """Declarative options controlling a single pipeline run."""

    start_date: date | None = None
    end_date: date | None = None
    recent_days: int | None = None
    full: bool = False
    force: bool = False
    skip_health: bool = False
    skip_activities: bool = False
    skip_fit: bool = False
    limit_fit: int | None = None
    retry_failed_fit: bool = False
    endpoints: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        if self.limit_fit is not None and self.limit_fit < 0:
            raise ValueError("limit_fit must be >= 0")
        if self.recent_days is not None and self.recent_days < 1:
            raise ValueError("recent_days must be >= 1")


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


@dataclass(frozen=True)
class SyncReport:
    """Structured result returned by ``IngestionPipeline.run``."""

    activities: ActivitySyncResult | None
    health_start: date | None
    health_end: date | None
    health_rows: dict[str, int]
    fit: FitSyncResult | None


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


class IngestionPipeline:
    """Coordinates profile, activities, chunked health metrics, and .FIT downloads."""

    def __init__(
        self,
        client: GarminApiProtocol,
        repo: GarminRepository,
        settings: Settings,
        *,
        console: Console | None = None,
    ) -> None:
        self._client = client
        self._repo = repo
        self._settings = settings
        self._console = console

    def sync_profile(self) -> None:
        """Fetch profile settings, heart-rate zones, and activity types."""
        snapshots: tuple[tuple[str, Callable[[], JsonValue]], ...] = (
            ("user_profile_settings", self._client.get_user_profile_settings),
            ("heart_rate_zones", self._client.get_heart_rate_zones),
            ("activity_types", self._client.get_activity_types),
        )
        for kind, fn in snapshots:
            try:
                self._repo.save_profile_snapshot(kind, fn())
            except GarminHttpError as exc:
                logger.warning("Skipping profile snapshot %s (HTTP %s)", kind, exc.status_code)
            except GarminNetworkError as exc:
                logger.warning("Skipping profile snapshot %s (%s)", kind, exc)
        self._repo.commit()

    def sync_activities(self, *, full: bool = False, page_size: int = 100) -> ActivitySyncResult:
        """Paginate activities and upsert into SQLite, preserving existing FIT status."""
        existing_ids = self._repo.get_existing_activity_ids()
        offset = 0
        fetched = 0
        newly_inserted = 0

        while True:
            payload = self._client.search_activities(start=offset, limit=page_size)
            if not isinstance(payload, list) or not payload:
                break

            page_ids = [
                int(item["activityId"])
                for item in payload
                if isinstance(item, dict) and item.get("activityId") is not None
            ]
            new_in_page = [aid for aid in page_ids if aid not in existing_ids]

            range_end = f"offset={offset + len(payload) - 1}"
            self._repo.save_raw_response("activities", f"offset={offset}", range_end, payload)
            normalize_and_upsert(self._repo, "activities", payload)
            self._repo.commit()

            fetched += len(payload)
            newly_inserted += len(new_in_page)
            existing_ids.update(page_ids)

            if self._console is not None:
                self._console.log(
                    f"[activities] offset={offset} fetched={len(payload)} new={len(new_in_page)}"
                )

            if not full and page_ids and not new_in_page:
                break
            if len(payload) < page_size:
                break
            offset += len(payload)

        return ActivitySyncResult(
            fetched=fetched,
            newly_inserted=newly_inserted,
            earliest_activity_date=self._repo.get_earliest_activity_date(),
        )

    def discover_earliest_date(
        self,
        *,
        start_from: date | None = None,
        window_days: int = 180,
        force_rediscover: bool = False,
    ) -> date:
        """Walk backward on daily_summaries to find the earliest date with real data."""
        if not force_rediscover:
            cached = self._repo.get_meta("earliest_date")
            if cached:
                return date.fromisoformat(cached)

        today = date.today()
        floor_date = self._settings.history_floor_date
        earliest_act_str = self._repo.get_earliest_activity_date()
        earliest_act_date = date.fromisoformat(earliest_act_str) if earliest_act_str else None

        if start_from is not None:
            cursor_end = min(start_from, today)
        elif earliest_act_date is not None:
            cursor_end = min(earliest_act_date, today)
        else:
            cursor_end = today

        earliest_found: date | None = earliest_act_date
        empty_days_streak = 0
        max_empty_days = 730
        aborted_on_error = False

        while cursor_end >= floor_date:
            cursor_start = max(floor_date, cursor_end - timedelta(days=window_days - 1))
            try:
                payload = self._client.get_daily_summaries(cursor_start, cursor_end)
            except GarminHttpError as exc:
                logger.warning(
                    "Earliest-date probe failed for %s..%s (HTTP %s); stopping probe",
                    cursor_start,
                    cursor_end,
                    exc.status_code,
                )
                aborted_on_error = True
                break
            except GarminNetworkError as exc:
                logger.warning(
                    "Earliest-date probe failed for %s..%s (%s); stopping probe",
                    cursor_start,
                    cursor_end,
                    exc,
                )
                aborted_on_error = True
                break

            rows = normalize_daily_summaries(payload)
            meaningful_dates = sorted(
                date.fromisoformat(r["calendar_date"]) for r in rows if _has_meaningful_summary(r)
            )
            span_days = (cursor_end - cursor_start).days + 1
            if meaningful_dates:
                candidate = meaningful_dates[0]
                earliest_found = (
                    candidate if earliest_found is None else min(earliest_found, candidate)
                )
                empty_days_streak = 0
                if self._console is not None:
                    self._console.log(
                        f"[discover] {cursor_start}..{cursor_end} "
                        f"-> earliest so far: {earliest_found}"
                    )
            else:
                empty_days_streak += span_days
                if self._console is not None:
                    self._console.log(
                        f"[discover] {cursor_start}..{cursor_end} -> empty "
                        f"(streak {empty_days_streak}d)"
                    )
                if empty_days_streak >= max_empty_days:
                    break

            cursor_end = cursor_start - timedelta(days=1)

        resolved = earliest_found or (today - timedelta(days=365))
        if not aborted_on_error:
            self._repo.set_meta("earliest_date", resolved.isoformat())
            self._repo.commit()
        return resolved

    def _endpoint_fetcher(self, endpoint: str) -> Callable[[date, date], JsonValue]:
        mapping: dict[str, Callable[[date, date], JsonValue]] = {
            "daily_summaries": self._client.get_daily_summaries,
            "daily_steps": self._client.get_daily_steps,
            "daily_stress": self._client.get_daily_stress,
            "daily_sleep": self._client.get_daily_sleep_summaries,
            "daily_hrv": self._client.get_daily_hrv_summaries,
            "daily_body_battery": self._client.get_daily_body_battery,
            "daily_vo2_max": self._client.get_daily_vo2_max,
            "weight_measurements": self._client.get_weight_measurements,
            "daily_hydration": self._client.get_daily_hydration,
        }
        if endpoint not in mapping:
            raise ValueError(f"Unknown health endpoint: {endpoint}")
        return mapping[endpoint]

    def sync_health(
        self,
        start_date: date,
        end_date: date,
        *,
        force: bool = False,
        endpoints: tuple[str, ...] | None = None,
    ) -> dict[str, int]:
        """Sync health endpoints in resumable inclusive chunks, committing per chunk."""
        selected = list(HEALTH_ENDPOINTS if endpoints is None else endpoints)
        spec_max_days = {spec.name: spec.max_days for spec in HEALTH_ENDPOINT_SPECS}
        refresh_cutoff = end_date - timedelta(days=self._settings.recent_refresh_days)
        totals: dict[str, int] = {ep: 0 for ep in selected}

        completed_by_ep = {ep: self._repo.get_completed_chunks(ep) for ep in selected}
        work_items: list[tuple[str, date, date]] = []
        for ep in selected:
            ep_chunk_days = min(self._settings.chunk_days, spec_max_days.get(ep, 28))
            chunks = iter_date_chunks(start_date, end_date, chunk_days=ep_chunk_days)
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
            fetcher = self._endpoint_fetcher(ep)
            s_iso = c_start.isoformat()
            e_iso = c_end.isoformat()
            try:
                payload = fetcher(c_start, c_end)
                self._repo.save_raw_response(ep, s_iso, e_iso, payload)
                count = normalize_and_upsert(self._repo, ep, payload)
                self._repo.record_chunk(ep, s_iso, e_iso, "done", record_count=count)
                self._repo.commit()
                return count
            except GarminHttpError as exc:
                status = (
                    f"skipped_http_{exc.status_code}"
                    if exc.status_code in (400, 403, 404)
                    else "error"
                )
                self._repo.record_chunk(ep, s_iso, e_iso, status, error=f"HTTP {exc.status_code}")
                self._repo.commit()
                logger.warning("Chunk %s %s..%s failed: HTTP %s", ep, s_iso, e_iso, exc.status_code)
                return 0
            except GarminNetworkError as exc:
                self._repo.record_chunk(ep, s_iso, e_iso, "error", error=str(exc))
                self._repo.commit()
                logger.warning("Chunk %s %s..%s failed: %s", ep, s_iso, e_iso, exc)
                return 0

        if self._console is None:
            for ep, c_start, c_end in work_items:
                totals[ep] += _run_one(ep, c_start, c_end)
        else:
            with Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                BarColumn(),
                MofNCompleteColumn(),
                TimeElapsedColumn(),
                console=self._console,
            ) as progress:
                task = progress.add_task("Syncing health data", total=len(work_items))
                for ep, c_start, c_end in work_items:
                    progress.update(
                        task,
                        description=f"[cyan]{ep}[/cyan] {c_start}..{c_end}",
                    )
                    totals[ep] += _run_one(ep, c_start, c_end)
                    progress.advance(task)

        self._repo.set_meta("last_sync_at", utc_now_iso())
        self._repo.commit()
        return totals

    def sync_fit_files(
        self,
        *,
        limit: int | None = None,
        retry_failed: bool = False,
    ) -> FitSyncResult:
        """Download and extract original .FIT files for pending activities."""
        fit_dir = self._settings.fit_dir
        fit_dir.mkdir(parents=True, exist_ok=True)
        candidates = self._repo.get_activities_for_fit(retry_failed=retry_failed, limit=limit)

        if not candidates:
            return FitSyncResult(0, 0, 0, 0)

        downloaded = 0
        reused_existing = 0
        unavailable = 0
        failed = 0

        def _find_existing_activity_file(activity_id: int) -> Path | None:
            ordered = (".fit",) + tuple(s for s in sorted(ALLOWED_ACTIVITY_SUFFIXES) if s != ".fit")
            for suffix in ordered:
                candidate = fit_dir / f"{activity_id}{suffix}"
                if candidate.exists() and candidate.stat().st_size > 0:
                    return candidate
            return None

        def _handle_one(item: ActivityFitCandidate) -> None:
            nonlocal downloaded, reused_existing, unavailable, failed
            activity_id = item.activity_id
            existing_file = _find_existing_activity_file(activity_id)
            if existing_file is not None:
                self._repo.update_activity_fit_status(
                    activity_id,
                    "downloaded",
                    fit_path=str(existing_file),
                )
                self._repo.commit()
                reused_existing += 1
                return

            try:
                raw_bytes = self._client.download_activity(activity_id)
                if not raw_bytes:
                    self._repo.update_activity_fit_status(activity_id, "unavailable")
                    self._repo.commit()
                    unavailable += 1
                    return

                out_path = extract_activity_file(raw_bytes, activity_id, fit_dir)
                self._repo.update_activity_fit_status(
                    activity_id,
                    "downloaded",
                    fit_path=str(out_path),
                )
                self._repo.commit()
                downloaded += 1
            except GarminHttpError as exc:
                if exc.status_code in (204, 404):
                    self._repo.update_activity_fit_status(activity_id, "unavailable")
                    unavailable += 1
                else:
                    logger.warning(
                        "FIT download failed for %s: HTTP %s",
                        activity_id,
                        exc.status_code,
                    )
                    self._repo.update_activity_fit_status(activity_id, "failed")
                    failed += 1
                self._repo.commit()
            except (FitExtractionError, GarminNetworkError) as exc:
                logger.warning("FIT extract/network failed for %s: %s", activity_id, exc)
                self._repo.update_activity_fit_status(activity_id, "failed")
                failed += 1
                self._repo.commit()

        if self._console is None:
            for item in candidates:
                _handle_one(item)
        else:
            with Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                BarColumn(),
                MofNCompleteColumn(),
                TimeElapsedColumn(),
                console=self._console,
            ) as progress:
                task = progress.add_task("Downloading .FIT files", total=len(candidates))
                for item in candidates:
                    progress.update(
                        task,
                        description=f"[green]FIT[/green] activity {item.activity_id}",
                    )
                    _handle_one(item)
                    progress.advance(task)

        return FitSyncResult(
            downloaded=downloaded,
            reused_existing=reused_existing,
            unavailable=unavailable,
            failed=failed,
        )

    def run(self, options: SyncOptions) -> SyncReport:
        """Execute the configured ingestion stages and return a SyncReport."""
        end_date = options.end_date or date.today()
        activities_result: ActivitySyncResult | None = None
        health_start: date | None = None
        health_end: date | None = None
        health_rows: dict[str, int] = {}
        fit_result: FitSyncResult | None = None

        if not options.skip_health or not options.skip_activities:
            self.sync_profile()

        if not options.skip_activities:
            if self._console is not None:
                self._console.rule("Activities")
            activities_result = self.sync_activities(full=options.full)
            if self._console is not None:
                self._console.print(
                    f"Activities fetched={activities_result.fetched:,} "
                    f"new={activities_result.newly_inserted:,} "
                    f"earliest={activities_result.earliest_activity_date or '-'}"
                )

        if not options.skip_health:
            if self._console is not None:
                self._console.rule("Health Data")
            if options.start_date is not None:
                health_start = options.start_date
            elif options.recent_days is not None:
                health_start = end_date - timedelta(days=max(0, options.recent_days - 1))
            else:
                health_start = self.discover_earliest_date(force_rediscover=options.full)
            health_end = end_date
            if self._console is not None:
                self._console.print(
                    f"Health sync range: [bold]{health_start} .. {health_end}[/bold]"
                )
            health_rows = self.sync_health(
                health_start,
                health_end,
                force=options.force,
                endpoints=options.endpoints,
            )
            if self._console is not None:
                summary_str = ", ".join(f"{ep}={n}" for ep, n in health_rows.items())
                self._console.print(f"Health rows upserted: {summary_str}")

        if not options.skip_fit:
            if self._console is not None:
                self._console.rule(".FIT Downloads")
            fit_result = self.sync_fit_files(
                limit=options.limit_fit,
                retry_failed=options.retry_failed_fit,
            )
            if self._console is not None:
                self._console.print(
                    f".FIT downloaded={fit_result.downloaded} "
                    f"reused={fit_result.reused_existing} "
                    f"unavailable={fit_result.unavailable} "
                    f"failed={fit_result.failed}"
                )

        return SyncReport(
            activities=activities_result,
            health_start=health_start,
            health_end=health_end,
            health_rows=health_rows,
            fit=fit_result,
        )
