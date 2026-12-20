"""Command-line interface for garmin-analytic."""

from __future__ import annotations

import argparse
import logging
from datetime import date, timedelta

from rich.console import Console
from rich.table import Table

from .analysis import generate_overview_charts, print_summary
from .api import ResilientGarminClient
from .config import load_settings
from .db import connect_db, get_db_status, init_db
from .normalize import rebuild_all_normalized
from .sync import (
    discover_earliest_date,
    sync_activities,
    sync_fit_files,
    sync_health,
    sync_profile,
)


def _parse_date(value: str) -> date:
    return date.fromisoformat(value)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="garmin-analytic",
        description="Sync and analyze Garmin Connect Personal API data locally.",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable debug logging.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    probe_p = sub.add_parser("probe", help="Verify authentication and inspect account/DB state.")
    probe_p.add_argument("--delay", type=float, default=0.25)

    sync_p = sub.add_parser("sync", help="Sync health metrics, activities, and .FIT files.")
    sync_p.add_argument("--start-date", type=_parse_date, default=None)
    sync_p.add_argument("--end-date", type=_parse_date, default=None)
    sync_p.add_argument("--recent-days", type=int, default=None)
    sync_p.add_argument("--full", action="store_true")
    sync_p.add_argument("--force", action="store_true")
    sync_p.add_argument("--skip-health", action="store_true")
    sync_p.add_argument("--skip-activities", action="store_true")
    sync_p.add_argument("--skip-fit", action="store_true")
    sync_p.add_argument("--fit-only", action="store_true")
    sync_p.add_argument("--limit-fit", type=int, default=None)
    sync_p.add_argument("--retry-failed-fit", action="store_true")
    sync_p.add_argument("--delay", type=float, default=0.25)

    sub.add_parser("status", help="Show SQLite row counts, date coverage, and .FIT stats.")
    sub.add_parser("rebuild", help="Re-normalize analytical tables from stored raw_responses.")

    sum_p = sub.add_parser("summary", help="Print pandas overview summary.")
    sum_p.add_argument("--charts", action="store_true", help="Generate PNG charts in reports/.")

    return parser


def _print_status(conn, console: Console) -> None:
    info = get_db_status(conn)

    table = Table(title="SQLite Database Status")
    table.add_column("Table", style="cyan")
    table.add_column("Rows", justify="right")
    table.add_column("Min Date", style="dim")
    table.add_column("Max Date", style="dim")

    for name, stats in info["tables"].items():
        table.add_row(
            name,
            f"{stats['count']:,}",
            str(stats["min_date"] or "-"),
            str(stats["max_date"] or "-"),
        )
    console.print(table)

    console.print(
        f"raw_responses: [bold]{info['raw_responses']:,}[/bold] | "
        f"earliest_date_meta: [bold]{info['earliest_date_meta'] or '-'}[/bold] | "
        f"last_sync_at: [bold]{info['last_sync_at'] or '-'}[/bold]"
    )

    if info["fit_status"]:
        parts = ", ".join(f"{k}={v}" for k, v in sorted(info["fit_status"].items()))
        console.print(f".FIT status: {parts}")

    if info["chunks"]:
        chunk_table = Table(title="Sync Chunks")
        chunk_table.add_column("Endpoint", style="cyan")
        chunk_table.add_column("Statuses")
        for ep, counts in info["chunks"].items():
            detail = ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
            chunk_table.add_row(ep, detail)
        console.print(chunk_table)


def _cmd_probe(args: argparse.Namespace, console: Console) -> int:
    settings = load_settings(request_delay_sec=args.delay)
    settings.ensure_dirs()
    with connect_db(settings.db_path) as conn:
        init_db(conn)
        with ResilientGarminClient(request_delay_sec=settings.request_delay_sec) as client:
            profile = client.get_user_profile_settings()
            recent_acts = client.search_activities(start=0, limit=5)
            recent_count = len(recent_acts) if isinstance(recent_acts, list) else 0
            profile_keys = sorted(profile.keys()) if isinstance(profile, dict) else []
            console.print("[green]Authentication OK[/green]")
            console.print(
                f"Profile keys: {len(profile_keys)} | Recent activities probe: {recent_count}"
            )
        _print_status(conn, console)
    return 0


def _cmd_sync(args: argparse.Namespace, console: Console) -> int:
    settings = load_settings(request_delay_sec=args.delay)
    settings.ensure_dirs()

    skip_health = bool(args.skip_health or args.fit_only)
    skip_activities = bool(args.skip_activities or args.fit_only)
    skip_fit = bool(args.skip_fit)

    today = date.today()
    end_date = args.end_date or today

    with connect_db(settings.db_path) as conn:
        init_db(conn)
        with ResilientGarminClient(request_delay_sec=settings.request_delay_sec) as client:
            if not skip_health or not skip_activities:
                sync_profile(client, conn)

            if not skip_activities:
                console.rule("Activities")
                act_res = sync_activities(
                    client,
                    conn,
                    full=bool(args.full),
                    console=console,
                )
                console.print(
                    f"Activities fetched={act_res.fetched:,} new={act_res.newly_inserted:,} "
                    f"earliest={act_res.earliest_activity_date or '-'}"
                )

            if not skip_health:
                console.rule("Health Data")
                if args.start_date is not None:
                    start_date = args.start_date
                elif args.recent_days is not None:
                    start_date = end_date - timedelta(days=max(0, args.recent_days - 1))
                else:
                    start_date = discover_earliest_date(
                        client,
                        conn,
                        floor_date=settings.history_floor_date,
                        force_rediscover=bool(args.full),
                        console=console,
                    )
                console.print(f"Health sync range: [bold]{start_date} .. {end_date}[/bold]")
                totals = sync_health(
                    client,
                    conn,
                    start_date,
                    end_date,
                    chunk_days=settings.chunk_days,
                    recent_refresh_days=settings.recent_refresh_days,
                    force=bool(args.force),
                    console=console,
                )
                summary_str = ", ".join(f"{ep}={n}" for ep, n in totals.items())
                console.print(f"Health rows upserted: {summary_str}")

            if not skip_fit:
                console.rule(".FIT Downloads")
                fit_res = sync_fit_files(
                    client,
                    conn,
                    settings.fit_dir,
                    limit=args.limit_fit,
                    retry_failed=bool(args.retry_failed_fit),
                    console=console,
                )
                console.print(
                    f".FIT downloaded={fit_res.downloaded} reused={fit_res.reused_existing} "
                    f"unavailable={fit_res.unavailable} failed={fit_res.failed}"
                )

    return 0


def _cmd_status(console: Console) -> int:
    settings = load_settings()
    settings.ensure_dirs()
    with connect_db(settings.db_path) as conn:
        init_db(conn)
        _print_status(conn, console)
    return 0


def _cmd_rebuild(console: Console) -> int:
    settings = load_settings()
    settings.ensure_dirs()
    with connect_db(settings.db_path) as conn:
        init_db(conn)
        counts = rebuild_all_normalized(conn)
    console.print("Rebuild complete:", counts)
    return 0


def _cmd_summary(args: argparse.Namespace, console: Console) -> int:
    settings = load_settings()
    settings.ensure_dirs()
    with connect_db(settings.db_path) as conn:
        init_db(conn)
        print_summary(conn, console)
        if args.charts:
            paths = generate_overview_charts(conn, settings.reports_dir)
            if paths:
                console.print("Charts saved:")
                for p in paths:
                    console.print(f"  - {p}")
            else:
                console.print("[dim]No data available to plot charts.[/dim]")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )
    console = Console()

    if args.command == "probe":
        return _cmd_probe(args, console)
    if args.command == "sync":
        return _cmd_sync(args, console)
    if args.command == "status":
        return _cmd_status(console)
    if args.command == "rebuild":
        return _cmd_rebuild(console)
    if args.command == "summary":
        return _cmd_summary(args, console)

    parser.error(f"Unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
