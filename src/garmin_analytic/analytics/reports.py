"""Read-only analytics summaries and headless matplotlib overview charts."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import pandas as pd
from rich.console import Console
from rich.table import Table

from ..storage.repository import GarminRepository


def _col(df: pd.DataFrame, name: str) -> pd.Series:
    return pd.Series(df[name], index=df.index)


def _numeric_series(df: pd.DataFrame, name: str) -> pd.Series:
    return pd.Series(
        pd.to_numeric(df[name], errors="coerce"),
        index=df.index,
        dtype="float64",
    )


def _fmt_mean(series: pd.Series, suffix: str = "", digits: int = 1) -> str:
    clean = pd.Series(pd.to_numeric(series, errors="coerce"), dtype="float64").dropna()
    if clean.empty:
        return "-"
    return f"{float(clean.mean()):,.{digits}f}{suffix}"


def _non_null_count(df: pd.DataFrame, name: str) -> str:
    return str(int(_col(df, name).notna().sum()))


def _date_range(df: pd.DataFrame) -> str:
    dates = _col(df, "calendar_date")
    return f"{dates.min().date()} .. {dates.max().date()}"


def print_summary(repo: GarminRepository, console: Console) -> None:
    """Print an overview summary of health metrics and activity totals."""
    daily = repo.read_table_df("daily_summaries")
    sleep = repo.read_table_df("daily_sleep")
    hrv = repo.read_table_df("daily_hrv")
    vo2 = repo.read_table_df("daily_vo2_max")
    activities = repo.read_table_df("activities")

    health_table = Table(title="Health Overview")
    health_table.add_column("Metric", style="cyan")
    health_table.add_column("Days", justify="right")
    health_table.add_column("Range", style="dim")
    health_table.add_column("Average", justify="right")

    if not daily.empty:
        d_range = _date_range(daily)
        health_table.add_row(
            "Daily Steps",
            _non_null_count(daily, "steps"),
            d_range,
            _fmt_mean(_numeric_series(daily, "steps"), digits=0),
        )
        health_table.add_row(
            "Resting HR",
            _non_null_count(daily, "resting_hr"),
            d_range,
            _fmt_mean(_numeric_series(daily, "resting_hr"), " bpm", 1),
        )
        health_table.add_row(
            "Avg Stress",
            _non_null_count(daily, "avg_stress"),
            d_range,
            _fmt_mean(_numeric_series(daily, "avg_stress"), digits=1),
        )
        health_table.add_row(
            "Body Battery Charged",
            _non_null_count(daily, "bb_charged"),
            d_range,
            _fmt_mean(_numeric_series(daily, "bb_charged"), digits=1),
        )

    if not sleep.empty:
        s_range = _date_range(sleep)
        sleep_hrs = _numeric_series(sleep, "sleep_seconds") / 3600.0
        health_table.add_row(
            "Sleep Duration",
            str(int(sleep_hrs.notna().sum())),
            s_range,
            _fmt_mean(sleep_hrs, " h", 2),
        )
        health_table.add_row(
            "Sleep Score",
            _non_null_count(sleep, "sleep_score"),
            s_range,
            _fmt_mean(_numeric_series(sleep, "sleep_score"), digits=1),
        )

    if not hrv.empty:
        h_range = _date_range(hrv)
        health_table.add_row(
            "HRV Last Night Avg",
            _non_null_count(hrv, "last_night_avg"),
            h_range,
            _fmt_mean(_numeric_series(hrv, "last_night_avg"), " ms", 1),
        )

    if not vo2.empty:
        v_col = (
            _numeric_series(vo2, "vo2_max_running")
            .combine_first(_numeric_series(vo2, "vo2_max_generic"))
            .combine_first(_numeric_series(vo2, "vo2_max_cycling"))
        )
        v_clean = v_col.dropna()
        v_range = _date_range(vo2)
        latest_str = (
            f"{float(v_clean.iloc[-1]):.1f} (avg {float(v_clean.mean()):.1f})"
            if not v_clean.empty
            else "-"
        )
        health_table.add_row("VO2 Max", str(len(v_clean)), v_range, latest_str)

    console.print(health_table)

    if not activities.empty:
        act_table = Table(title="Activities by Type")
        act_table.add_column("Type", style="green")
        act_table.add_column("Count", justify="right")
        act_table.add_column("Distance (km)", justify="right")
        act_table.add_column("Duration (h)", justify="right")

        df_act = activities.copy()
        df_act["activity_type"] = _col(df_act, "activity_type").fillna("unknown")
        df_act["distance_km"] = _numeric_series(df_act, "distance_m").fillna(0.0) / 1000.0
        df_act["duration_h"] = _numeric_series(df_act, "duration_s").fillna(0.0) / 3600.0

        grouped = (
            df_act.groupby("activity_type", as_index=False)
            .agg(
                count=("activity_id", "count"),
                distance_km=("distance_km", "sum"),
                duration_h=("duration_h", "sum"),
            )
            .sort_values("count", ascending=False)
        )
        for record in grouped.to_dict(orient="records"):
            act_table.add_row(
                str(record["activity_type"]),
                str(int(record["count"])),
                f"{float(record['distance_km']):,.1f}",
                f"{float(record['duration_h']):,.1f}",
            )
        console.print(act_table)
    else:
        console.print("[dim]No activities stored yet.[/dim]")


def _plot_series(
    ax: Any,
    dates: pd.Series,
    values: pd.Series,
    *,
    ylabel: str,
    bar: bool = False,
    color: str,
    avg_color: str,
    empty_label: str,
    nightly_label: str = "Daily",
) -> None:
    clean = pd.DataFrame(
        {"d": dates, "v": pd.Series(pd.to_numeric(values, errors="coerce"), dtype="float64")}
    ).dropna()
    if clean.empty:
        ax.text(0.5, 0.5, empty_label, ha="center", va="center")
        return
    series = _col(clean.set_index("d"), "v")
    if bar:
        ax.bar(series.index, series.values, alpha=0.3, color=color, label=nightly_label)
    else:
        ax.plot(series.index, series.values, alpha=0.35, color=color, label=nightly_label)
    ax.plot(
        series.index,
        series.rolling(7, min_periods=1).mean(),
        color=avg_color,
        label="7d avg",
    )
    ax.set_ylabel(ylabel)
    ax.legend(loc="upper right")
    ax.grid(alpha=0.25)


def generate_overview_charts(repo: GarminRepository, reports_dir: Path) -> list[Path]:
    """Generate PNG overview charts in ``reports_dir`` and return saved paths."""
    reports_dir.mkdir(parents=True, exist_ok=True)
    generated: list[Path] = []

    daily = repo.read_table_df("daily_summaries")
    sleep = repo.read_table_df("daily_sleep")
    hrv = repo.read_table_df("daily_hrv")

    if not daily.empty or not sleep.empty or not hrv.empty:
        fig, axes = plt.subplots(4, 1, figsize=(12, 10), sharex=False)
        fig.suptitle("Garmin Health Trends", fontsize=14, fontweight="bold")

        if not daily.empty:
            _plot_series(
                axes[0],
                _col(daily, "calendar_date"),
                _numeric_series(daily, "steps"),
                ylabel="Steps",
                bar=True,
                color="#2563eb",
                avg_color="#1d4ed8",
                empty_label="No step data",
            )
            _plot_series(
                axes[1],
                _col(daily, "calendar_date"),
                _numeric_series(daily, "resting_hr"),
                ylabel="Resting HR (bpm)",
                color="#dc2626",
                avg_color="#991b1b",
                empty_label="No resting HR data",
            )
        else:
            axes[0].text(0.5, 0.5, "No daily summary data", ha="center", va="center")
            axes[1].text(0.5, 0.5, "No resting HR data", ha="center", va="center")

        if not sleep.empty:
            _plot_series(
                axes[2],
                _col(sleep, "calendar_date"),
                _numeric_series(sleep, "sleep_seconds") / 3600.0,
                ylabel="Sleep (h)",
                color="#7c3aed",
                avg_color="#5b21b6",
                empty_label="No sleep data",
                nightly_label="Nightly",
            )
        else:
            axes[2].text(0.5, 0.5, "No sleep data", ha="center", va="center")

        if not hrv.empty:
            _plot_series(
                axes[3],
                _col(hrv, "calendar_date"),
                _numeric_series(hrv, "last_night_avg"),
                ylabel="HRV (ms)",
                color="#059669",
                avg_color="#065f46",
                empty_label="No HRV data",
                nightly_label="Nightly",
            )
        else:
            axes[3].text(0.5, 0.5, "No HRV data", ha="center", va="center")

        fig.tight_layout(rect=(0, 0, 1, 0.96))
        health_path = reports_dir / "health_trends.png"
        try:
            fig.savefig(health_path, dpi=150)
        finally:
            plt.close(fig)
        generated.append(health_path)

    activities = repo.read_table_df("activities")
    if not activities.empty and bool(_col(activities, "start_time_local").notna().any()):
        df_act = activities.dropna(subset=["start_time_local"]).copy()
        df_act["month"] = _col(df_act, "start_time_local").dt.to_period("M").dt.to_timestamp()
        df_act["duration_h"] = _numeric_series(df_act, "duration_s").fillna(0.0) / 3600.0
        df_act["distance_km"] = _numeric_series(df_act, "distance_m").fillna(0.0) / 1000.0
        monthly = df_act.groupby("month", as_index=False).agg(
            duration_h=("duration_h", "sum"),
            distance_km=("distance_km", "sum"),
            count=("activity_id", "count"),
        )

        fig, axes = plt.subplots(2, 1, figsize=(12, 6), sharex=True)
        fig.suptitle("Monthly Activity Volume", fontsize=14, fontweight="bold")
        axes[0].bar(monthly["month"], monthly["duration_h"], width=20, color="#0ea5e9")
        axes[0].set_ylabel("Duration (hours)")
        axes[0].grid(axis="y", alpha=0.25)

        axes[1].bar(monthly["month"], monthly["distance_km"], width=20, color="#f59e0b")
        axes[1].set_ylabel("Distance (km)")
        axes[1].grid(axis="y", alpha=0.25)

        fig.tight_layout(rect=(0, 0, 1, 0.94))
        act_path = reports_dir / "activities_monthly.png"
        try:
            fig.savefig(act_path, dpi=150)
        finally:
            plt.close(fig)
        generated.append(act_path)

    return generated
