from __future__ import annotations

from contextlib import nullcontext
from datetime import date
from pathlib import Path
from typing import Any

from rich.console import Console

from garmin_analytic.cli import main
from garmin_analytic.config import Settings
from tests.conftest import FakeGarminClient


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        project_root=tmp_path,
        db_path=tmp_path / "data" / "garmin.db",
        fit_dir=tmp_path / "data" / "fit",
        reports_dir=tmp_path / "reports",
        request_delay_sec=0.0,
    )


def test_cli_subcommands_validation_and_interrupt(
    tmp_path: Path,
    sample_payloads: dict[str, Any],
) -> None:
    cfg = _settings(tmp_path)
    console = Console(width=120, force_terminal=False, record=True)

    fake = FakeGarminClient(
        daily_summaries_fn=lambda _s, _e: sample_payloads["daily_summaries"],
        daily_steps_fn=lambda _s, _e: sample_payloads["daily_steps"],
        daily_stress_fn=lambda _s, _e: sample_payloads["daily_stress"],
        daily_sleep_fn=lambda _s, _e: sample_payloads["daily_sleep"],
        daily_hrv_fn=lambda _s, _e: sample_payloads["daily_hrv"],
        daily_body_battery_fn=lambda _s, _e: sample_payloads["daily_body_battery"],
        daily_vo2_max_fn=lambda _s, _e: sample_payloads["daily_vo2_max"],
        weight_fn=lambda _s, _e: sample_payloads["weight_measurements"],
        hydration_fn=lambda _s, _e: sample_payloads["daily_hydration"],
        search_activities_fn=lambda start, _limit: (
            sample_payloads["activities"] if start == 0 else []
        ),
    )

    def _factory(_s: Settings):
        return nullcontext(fake)

    # probe
    assert main(["probe"], settings=cfg, client_factory=_factory, console=console) == 0
    assert "Authentication OK" in console.export_text()

    # invalid date range returns exit code 2
    assert (
        main(
            ["sync", "--start-date", "2026-12-10", "--end-date", "2026-12-01"],
            settings=cfg,
            client_factory=_factory,
            console=console,
        )
        == 2
    )

    # sync single day with --skip-fit
    assert (
        main(
            [
                "sync",
                "--start-date",
                "2026-12-01",
                "--end-date",
                "2026-12-01",
                "--skip-fit",
            ],
            settings=cfg,
            client_factory=_factory,
            console=console,
        )
        == 0
    )

    # status, rebuild, summary --charts
    assert main(["status"], settings=cfg, console=console) == 0
    assert "schema_version: 1" in console.export_text()
    assert main(["rebuild"], settings=cfg, console=console) == 0
    assert main(["summary", "--charts"], settings=cfg, console=console) == 0
    assert (cfg.reports_dir / "health_trends.png").exists()

    # KeyboardInterrupt returns exit code 130
    def _interrupt(_s: str | date, _e: str | date) -> Any:
        raise KeyboardInterrupt

    fake_int = FakeGarminClient(daily_summaries_fn=_interrupt)
    assert (
        main(
            [
                "sync",
                "--start-date",
                "2026-12-01",
                "--end-date",
                "2026-12-01",
                "--skip-activities",
                "--skip-fit",
                "--force",
            ],
            settings=cfg,
            client_factory=lambda _s: nullcontext(fake_int),
            console=console,
        )
        == 130
    )
    assert "Interrupted" in console.export_text()

    # Negative --limit-fit, zero --recent-days, and conflicting flags return exit code 2
    assert main(["sync", "--limit-fit", "-1"], settings=cfg, console=console) == 2
    assert main(["sync", "--recent-days", "0"], settings=cfg, console=console) == 2
    assert (
        main(
            ["sync", "--start-date", "2026-12-01", "--recent-days", "7"],
            settings=cfg,
            console=console,
        )
        == 2
    )

    # AuthError, GarminHttpError, and GarminNetworkError return exit code 1 cleanly
    from garmin_analytic.errors import AuthError, GarminHttpError, GarminNetworkError

    def _auth_fail(_s: Settings):
        raise AuthError("bad key")

    assert main(["probe"], settings=cfg, client_factory=_auth_fail, console=console) == 1

    def _http_fail(_s: Settings):
        raise GarminHttpError(status_code=503, method="GET", url="https://example.test/api")

    assert main(["probe"], settings=cfg, client_factory=_http_fail, console=console) == 1

    def _net_fail(_s: Settings):
        raise GarminNetworkError("offline")

    assert main(["probe"], settings=cfg, client_factory=_net_fail, console=console) == 1
