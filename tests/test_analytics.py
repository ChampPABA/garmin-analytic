from __future__ import annotations

from pathlib import Path
from typing import Any

from rich.console import Console

from garmin_analytic.analytics import generate_overview_charts, print_summary
from garmin_analytic.storage import GarminRepository, normalize_and_upsert


def test_summary_and_headless_chart_generation(
    tmp_path: Path,
    sample_payloads: dict[str, Any],
) -> None:
    db_path = tmp_path / "data" / "garmin.db"
    reports_dir = tmp_path / "reports"
    console = Console(file=None, width=120, force_terminal=False, record=True)

    with GarminRepository(db_path) as repo:
        repo.init_schema()
        # Empty DB summary & chart generation must succeed cleanly
        print_summary(repo, console)
        assert "No activities stored yet." in console.export_text()
        assert generate_overview_charts(repo, reports_dir) == []

        # Populate DB and verify summary + headless Agg PNG outputs
        for ep, data in sample_payloads.items():
            normalize_and_upsert(repo, ep, data)
        repo.commit()

        print_summary(repo, console)
        out = console.export_text()
        assert "Daily Steps" in out
        assert "running" in out

        charts = generate_overview_charts(repo, reports_dir)
        names = {p.name for p in charts}
        assert names == {"health_trends.png", "activities_monthly.png"}
        for path in charts:
            assert path.exists()
            assert path.stat().st_size > 1000
