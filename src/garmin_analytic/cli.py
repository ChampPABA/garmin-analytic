"""Thin command-line interface for garmin-analytic."""

from __future__ import annotations

import argparse
import logging
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import date
from typing import Any

from rich.console import Console
from rich.table import Table

from .analytics import generate_overview_charts, print_summary
from .clients import GarminApiProtocol, ResilientGarminClient
from .config import Settings, load_settings
from .errors import AuthError, GarminAnalyticError
from .ingest import IngestionPipeline, SyncOptions
from .storage import GarminRepository, rebuild_all_normalized

ClientFactory = Callable[[Settings], AbstractContextManager[GarminApiProtocol]]


def _default_client_factory(settings: Settings) -> AbstractContextManager[GarminApiProtocol]:
    return ResilientGarminClient(request_delay_sec=settings.request_delay_sec)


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


def _print_status(repo: GarminRepository, console: Console) -> None:
    info: dict[str, Any] = repo.get_db_status()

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
        f"schema_version: [bold]{info['schema_version']}[/bold] | "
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


def _resolve_settings(args: argparse.Namespace, injected: Settings | None) -> Settings:
    if injected is not None:
        return injected
    delay = float(getattr(args, "delay", 0.25))
    return load_settings(request_delay_sec=delay)


def _open_client(
    settings: Settings,
    client_factory: ClientFactory | None,
) -> AbstractContextManager[GarminApiProtocol]:
    factory = client_factory or _default_client_factory
    return factory(settings)


def _cmd_probe(
    settings: Settings,
    console: Console,
    client_factory: ClientFactory | None,
) -> int:
    settings.ensure_dirs()
    with GarminRepository(settings.db_path) as repo:
        repo.init_schema()
        with _open_client(settings, client_factory) as client:
            profile = client.get_user_profile_settings()
            recent_acts = client.search_activities(start=0, limit=5)
            recent_count = len(recent_acts) if isinstance(recent_acts, list) else 0
            profile_keys = sorted(profile.keys()) if isinstance(profile, dict) else []
            console.print("[green]Authentication OK[/green]")
            console.print(
                f"Profile keys: {len(profile_keys)} | Recent activities probe: {recent_count}"
            )
        _print_status(repo, console)
    return 0


def _cmd_sync(
    args: argparse.Namespace,
    settings: Settings,
    console: Console,
    client_factory: ClientFactory | None,
) -> int:
    end_date = args.end_date or date.today()
    if args.start_date is not None and args.recent_days is not None:
        console.print("[red]Error: cannot use --start-date and --recent-days together.[/red]")
        return 2
    if args.start_date is not None and args.start_date > end_date:
        console.print("[red]Error: --start-date cannot be after --end-date.[/red]")
        return 2
    if args.limit_fit is not None and args.limit_fit < 0:
        console.print("[red]Error: --limit-fit must be >= 0.[/red]")
        return 2
    if args.recent_days is not None and args.recent_days < 1:
        console.print("[red]Error: --recent-days must be >= 1.[/red]")
        return 2

    settings.ensure_dirs()
    options = SyncOptions(
        start_date=args.start_date,
        end_date=end_date,
        recent_days=args.recent_days,
        full=bool(args.full),
        force=bool(args.force),
        skip_health=bool(args.skip_health or args.fit_only),
        skip_activities=bool(args.skip_activities or args.fit_only),
        skip_fit=bool(args.skip_fit),
        limit_fit=args.limit_fit,
        retry_failed_fit=bool(args.retry_failed_fit),
    )

    with GarminRepository(settings.db_path) as repo:
        repo.init_schema()
        with _open_client(settings, client_factory) as client:
            pipeline = IngestionPipeline(client, repo, settings, console=console)
            pipeline.run(options)
    return 0


def _cmd_status(settings: Settings, console: Console) -> int:
    settings.ensure_dirs()
    with GarminRepository(settings.db_path) as repo:
        repo.init_schema()
        _print_status(repo, console)
    return 0


def _cmd_rebuild(settings: Settings, console: Console) -> int:
    settings.ensure_dirs()
    with GarminRepository(settings.db_path) as repo:
        repo.init_schema()
        counts = rebuild_all_normalized(repo)
    console.print("Rebuild complete:", counts)
    return 0


def _cmd_summary(args: argparse.Namespace, settings: Settings, console: Console) -> int:
    settings.ensure_dirs()
    with GarminRepository(settings.db_path) as repo:
        repo.init_schema()
        print_summary(repo, console)
        if args.charts:
            paths = generate_overview_charts(repo, settings.reports_dir)
            if paths:
                console.print("Charts saved:")
                for p in paths:
                    console.print(f"  - {p}")
            else:
                console.print("[dim]No data available to plot charts.[/dim]")
    return 0


def main(
    argv: list[str] | None = None,
    *,
    settings: Settings | None = None,
    client_factory: ClientFactory | None = None,
    console: Console | None = None,
) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )
    active_console = console or Console()

    try:
        active_settings = _resolve_settings(args, settings)
        if args.command == "probe":
            return _cmd_probe(active_settings, active_console, client_factory)
        if args.command == "sync":
            return _cmd_sync(args, active_settings, active_console, client_factory)
        if args.command == "status":
            return _cmd_status(active_settings, active_console)
        if args.command == "rebuild":
            return _cmd_rebuild(active_settings, active_console)
        if args.command == "summary":
            return _cmd_summary(args, active_settings, active_console)
    except AuthError as exc:
        active_console.print(f"[red]Authentication error: {exc}[/red]")
        return 1
    except GarminAnalyticError as exc:
        active_console.print(f"[red]Error: {exc}[/red]")
        return 1
    except ValueError as exc:
        active_console.print(f"[red]Invalid input: {exc}[/red]")
        return 2
    except KeyboardInterrupt:
        active_console.print(
            "\n[yellow]Interrupted. Completed chunks and .FIT files are safely saved; "
            "re-run the same command to resume.[/yellow]"
        )
        return 130

    parser.error(f"Unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
