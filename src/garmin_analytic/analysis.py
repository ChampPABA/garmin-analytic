"""Pandas summaries and matplotlib overview charts from local SQLite data."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import pandas as pd
from rich.console import Console
from rich.table import Table

VALID_TABLES = frozenset(
    {
        "daily_summaries",
        "daily_steps",
        "daily_stress",
        "daily_sleep",
        "daily_hrv",
        "daily_body_battery",
        "daily_vo2_max",
        "daily_hydration",
        "weight_measurements",
        "activities",
    }
)


def load_table(conn: sqlite3.Connection, table_name: str) -> pd.DataFrame:
    """Load an analytical SQLite table into a pandas DataFrame."""
    if table_name not in VALID_TABLES:
        raise ValueError(f"Unsupported table: {table_name}")
    df = pd.read_sql_query(f"SELECT * FROM {table_name}", conn)
    if "calendar_date" in df.columns and not df.empty:
        df["calendar_date"] = pd.to_datetime(df["calendar_date"])
        df = df.sort_values("calendar_date").reset_index(drop=True)
    if "start_time_local" in df.columns and not df.empty:
        df["start_time_local"] = pd.to_datetime(df["start_time_local"], errors="coerce")
    return df


def _fmt_num(series: pd.Series, suffix: str = "", digits: int = 1) -> str:
    clean = pd.to_numeric(series, errors="coerce").dropna()
    if clean.empty:
        return "-"
    return f"{clean.mean():,.{digits}f}{suffix}"


def print_summary(conn: sqlite3.Connection, console: Console) -> None:
    """Print an overview summary of health metrics and activity totals."""
    daily = load_table(conn, "daily_summaries")
    sleep = load_table(conn, "daily_sleep")
    hrv = load_table(conn, "daily_hrv")
    vo2 = load_table(conn, "daily_vo2_max")
    activities = load_table(conn, "activities")

    health_table = Table(title="Health Overview")
    health_table.add_column("Metric", style="cyan")
    health_table.add_column("Days", justify="right")
    health_table.add_column("Range", style="dim")
    health_table.add_column("Average", justify="right")

    if not daily.empty:
        d_range = f"{daily['calendar_date'].min().date()} .. {daily['calendar_date'].max().date()}"
        health_table.add_row(
            "Daily Steps",
            str(daily["steps"].notna().sum()),
            d_range,
            _fmt_num(daily["steps"], digits=0),
        )
        health_table.add_row(
            "Resting HR",
            str(daily["resting_hr"].notna().sum()),
            d_range,
            _fmt_num(daily["resting_hr"], " bpm", 1),
        )
        health_table.add_row(
            "Avg Stress",
            str(daily["avg_stress"].notna().sum()),
            d_range,
            _fmt_num(daily["avg_stress"], digits=1),
        )
        health_table.add_row(
            "Body Battery Charged",
            str(daily["bb_charged"].notna().sum()),
            d_range,
            _fmt_num(daily["bb_charged"], digits=1),
        )

    if not sleep.empty:
        s_range = f"{sleep['calendar_date'].min().date()} .. {sleep['calendar_date'].max().date()}"
        sleep_hrs = pd.to_numeric(sleep["sleep_seconds"], errors="coerce") / 3600.0
        health_table.add_row(
            "Sleep Duration",
            str(sleep_hrs.notna().sum()),
            s_range,
            _fmt_num(sleep_hrs, " h", 2),
        )
        health_table.add_row(
            "Sleep Score",
            str(sleep["sleep_score"].notna().sum()),
            s_range,
            _fmt_num(sleep["sleep_score"], digits=1),
        )

    if not hrv.empty:
        h_range = f"{hrv['calendar_date'].min().date()} .. {hrv['calendar_date'].max().date()}"
        health_table.add_row(
            "HRV Last Night Avg",
            str(hrv["last_night_avg"].notna().sum()),
            h_range,
            _fmt_num(hrv["last_night_avg"], " ms", 1),
        )

    if not vo2.empty:
        v_col = (
            vo2["vo2_max_running"]
            .combine_first(vo2["vo2_max_generic"])
            .combine_first(vo2["vo2_max_cycling"])
        )
        v_clean = pd.to_numeric(v_col, errors="coerce").dropna()
        v_range = f"{vo2['calendar_date'].min().date()} .. {vo2['calendar_date'].max().date()}"
        latest_str = (
            f"{v_clean.iloc[-1]:.1f} (avg {v_clean.mean():.1f})" if not v_clean.empty else "-"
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
        df_act["activity_type"] = df_act["activity_type"].fillna("unknown")
        df_act["distance_km"] = (
            pd.to_numeric(df_act["distance_m"], errors="coerce").fillna(0) / 1000
        )
        df_act["duration_h"] = pd.to_numeric(df_act["duration_s"], errors="coerce").fillna(0) / 3600

        grouped = (
            df_act.groupby("activity_type", as_index=False)
            .agg(
                count=("activity_id", "count"),
                distance_km=("distance_km", "sum"),
                duration_h=("duration_h", "sum"),
            )
            .sort_values("count", ascending=False)
        )
        for row in grouped.itertuples(index=False):
            act_table.add_row(
                str(row.activity_type),
                str(int(row.count)),
                f"{row.distance_km:,.1f}",
                f"{row.duration_h:,.1f}",
            )
        console.print(act_table)
    else:
        console.print("[dim]No activities stored yet.[/dim]")


def generate_overview_charts(conn: sqlite3.Connection, reports_dir: Path) -> list[Path]:
    """Generate PNG overview charts in ``reports_dir`` and return saved paths."""
    reports_dir.mkdir(parents=True, exist_ok=True)
    generated: list[Path] = []

    daily = load_table(conn, "daily_summaries")
    sleep = load_table(conn, "daily_sleep")
    hrv = load_table(conn, "daily_hrv")

    if not daily.empty or not sleep.empty or not hrv.empty:
        fig, axes = plt.subplots(4, 1, figsize=(12, 10), sharex=False)
        fig.suptitle("Garmin Health Trends", fontsize=14, fontweight="bold")

        if not daily.empty:
            s = daily.set_index("calendar_date")["steps"].dropna()
            axes[0].bar(s.index, s.values, alpha=0.3, color="#2563eb", label="Daily")
            axes[0].plot(
                s.index, s.rolling(7, min_periods=1).mean(), color="#1d4ed8", label="7d avg"
            )
            axes[0].set_ylabel("Steps")
            axes[0].legend(loc="upper right")
            axes[0].grid(alpha=0.25)

            rhr = daily.set_index("calendar_date")["resting_hr"].dropna()
            axes[1].plot(rhr.index, rhr.values, alpha=0.35, color="#dc2626", label="Daily")
            axes[1].plot(
                rhr.index, rhr.rolling(7, min_periods=1).mean(), color="#991b1b", label="7d avg"
            )
            axes[1].set_ylabel("Resting HR (bpm)")
            axes[1].legend(loc="upper right")
            axes[1].grid(alpha=0.25)
        else:
            axes[0].text(0.5, 0.5, "No daily summary data", ha="center", va="center")
            axes[1].text(0.5, 0.5, "No resting HR data", ha="center", va="center")

        if not sleep.empty:
            slp_h = (sleep.set_index("calendar_date")["sleep_seconds"].dropna()) / 3600.0
            axes[2].plot(slp_h.index, slp_h.values, alpha=0.35, color="#7c3aed", label="Nightly")
            axes[2].plot(
                slp_h.index, slp_h.rolling(7, min_periods=1).mean(), color="#5b21b6", label="7d avg"
            )
            axes[2].set_ylabel("Sleep (h)")
            axes[2].legend(loc="upper right")
            axes[2].grid(alpha=0.25)
        else:
            axes[2].text(0.5, 0.5, "No sleep data", ha="center", va="center")

        if not hrv.empty:
            hv = hrv.set_index("calendar_date")["last_night_avg"].dropna()
            axes[3].plot(hv.index, hv.values, alpha=0.35, color="#059669", label="Nightly")
            axes[3].plot(
                hv.index, hv.rolling(7, min_periods=1).mean(), color="#065f46", label="7d avg"
            )
            axes[3].set_ylabel("HRV (ms)")
            axes[3].legend(loc="upper right")
            axes[3].grid(alpha=0.25)
        else:
            axes[3].text(0.5, 0.5, "No HRV data", ha="center", va="center")

        fig.tight_layout(rect=(0, 0, 1, 0.96))
        health_path = reports_dir / "health_trends.png"
        fig.savefig(health_path, dpi=150)
        plt.close(fig)
        generated.append(health_path)

    activities = load_table(conn, "activities")
    if not activities.empty and activities["start_time_local"].notna().any():
        df_act = activities.dropna(subset=["start_time_local"]).copy()
        df_act["month"] = df_act["start_time_local"].dt.to_period("M").dt.to_timestamp()
        df_act["duration_h"] = pd.to_numeric(df_act["duration_s"], errors="coerce").fillna(0) / 3600
        df_act["distance_km"] = (
            pd.to_numeric(df_act["distance_m"], errors="coerce").fillna(0) / 1000
        )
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
        fig.savefig(act_path, dpi=150)
        plt.close(fig)
        generated.append(act_path)

    return generated
