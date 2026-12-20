"""Normalize raw Garmin Personal API JSON payloads into SQLite rows."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from typing import Any

from .db import dump_json, upsert_rows


def _get_nested(obj: Any, *keys: str) -> Any:
    current = obj
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _as_list(payload: Any, *wrapper_keys: str) -> list[dict[str, Any]]:
    if payload is None:
        return []
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in wrapper_keys:
            value = payload.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
        if payload.get("calendarDate") or payload.get("date"):
            return [payload]
    return []


def normalize_daily_summaries(payload: Any) -> list[dict[str, Any]]:
    items = _as_list(payload, "data")
    rows: list[dict[str, Any]] = []
    for item in items:
        cal_date = item.get("calendarDate")
        if not cal_date:
            continue
        rows.append(
            {
                "calendar_date": str(cal_date),
                "steps": _get_nested(item, "movement", "steps", "value"),
                "distance_m": _get_nested(item, "movement", "steps", "distanceInMeters"),
                "total_kcal": _get_nested(item, "calories", "burnedTotal"),
                "active_kcal": _get_nested(item, "calories", "burnedActive"),
                "bmr_kcal": _get_nested(item, "calories", "burnedResting"),
                "floors_ascended": _get_nested(item, "movement", "floorsAscended", "value"),
                "floors_descended": _get_nested(item, "movement", "floorsDescended", "value"),
                "min_hr": _get_nested(item, "heartRate", "minValue"),
                "max_hr": _get_nested(item, "heartRate", "maxValue"),
                "resting_hr": _get_nested(item, "heartRate", "restingValue"),
                "avg_stress": _get_nested(item, "stress", "avgLevel"),
                "max_stress": _get_nested(item, "stress", "maxLevel"),
                "bb_highest": _get_nested(item, "bodyBattery", "maxValue"),
                "bb_lowest": _get_nested(item, "bodyBattery", "minValue"),
                "bb_charged": _get_nested(item, "bodyBattery", "chargedValue"),
                "bb_drained": _get_nested(item, "bodyBattery", "drainedValue"),
                "moderate_intensity_min": _get_nested(item, "intensityMinutes", "moderate"),
                "vigorous_intensity_min": _get_nested(item, "intensityMinutes", "vigorous"),
                "avg_spo2": _get_nested(item, "pulseOx", "avgValue"),
                "lowest_spo2": _get_nested(item, "pulseOx", "minValue"),
                "avg_waking_respiration": _get_nested(item, "respiration", "avgValue"),
                "raw_json": dump_json(item),
            }
        )
    return rows


def normalize_daily_steps(payload: Any) -> list[dict[str, Any]]:
    items = _as_list(payload, "data")
    rows: list[dict[str, Any]] = []
    for item in items:
        cal_date = item.get("calendarDate")
        if not cal_date:
            continue
        rows.append(
            {
                "calendar_date": str(cal_date),
                "total_steps": item.get("totalSteps"),
                "step_goal": item.get("stepGoal"),
                "total_distance_m": item.get("totalDistance"),
                "raw_json": dump_json(item),
            }
        )
    return rows


def normalize_daily_stress(payload: Any) -> list[dict[str, Any]]:
    items = _as_list(payload, "data")
    rows: list[dict[str, Any]] = []
    for item in items:
        cal_date = item.get("calendarDate")
        if not cal_date:
            continue
        values = item.get("values") if isinstance(item.get("values"), dict) else item
        rows.append(
            {
                "calendar_date": str(cal_date),
                "overall_stress": values.get("overallStressLevel"),
                "rest_duration_s": values.get("restStressDuration"),
                "low_duration_s": values.get("lowStressDuration"),
                "medium_duration_s": values.get("mediumStressDuration"),
                "high_duration_s": values.get("highStressDuration"),
                "raw_json": dump_json(item),
            }
        )
    return rows


def normalize_daily_sleep(payload: Any) -> list[dict[str, Any]]:
    items = _as_list(payload, "dailySleepDTO", "data")
    rows: list[dict[str, Any]] = []
    for item in items:
        dto = item.get("dailySleepDTO") if isinstance(item.get("dailySleepDTO"), dict) else item
        cal_date = dto.get("calendarDate")
        if not cal_date:
            continue
        sleep_score = _get_nested(dto, "sleepScores", "overall", "value")
        if sleep_score is None:
            sleep_score = _get_nested(item, "sleepScores", "overall", "value")
        rows.append(
            {
                "calendar_date": str(cal_date),
                "sleep_seconds": dto.get("sleepTimeSeconds"),
                "deep_seconds": dto.get("deepSleepSeconds"),
                "light_seconds": dto.get("lightSleepSeconds"),
                "rem_seconds": dto.get("remSleepSeconds"),
                "awake_seconds": dto.get("awakeSleepSeconds"),
                "sleep_score": sleep_score,
                "avg_spo2": dto.get("averageSpO2Value"),
                "avg_respiration": dto.get("averageRespirationValue"),
                "sleep_start_gmt": dto.get("sleepStartTimestampGMT"),
                "sleep_end_gmt": dto.get("sleepEndTimestampGMT"),
                "raw_json": dump_json(item),
            }
        )
    return rows


def normalize_daily_hrv(payload: Any) -> list[dict[str, Any]]:
    items = _as_list(payload, "hrvSummaries", "data")
    rows: list[dict[str, Any]] = []
    for item in items:
        cal_date = item.get("calendarDate")
        if not cal_date:
            continue
        rows.append(
            {
                "calendar_date": str(cal_date),
                "weekly_avg": item.get("weeklyAvg"),
                "last_night_avg": item.get("lastNightAvg"),
                "last_night_5min_high": item.get("lastNight5MinHigh"),
                "status": item.get("status"),
                "baseline_low_upper": _get_nested(item, "baseline", "lowUpper"),
                "baseline_balanced_low": _get_nested(item, "baseline", "balancedLow"),
                "baseline_balanced_upper": _get_nested(item, "baseline", "balancedUpper"),
                "raw_json": dump_json(item),
            }
        )
    return rows


def normalize_daily_body_battery(payload: Any) -> list[dict[str, Any]]:
    items = _as_list(payload, "data")
    rows: list[dict[str, Any]] = []
    for item in items:
        cal_date = item.get("date") or item.get("calendarDate")
        if not cal_date:
            continue

        level_idx = 1
        descriptors = item.get("bodyBatteryValueDescriptorDTOList")
        if isinstance(descriptors, list):
            for desc in descriptors:
                if (
                    isinstance(desc, dict)
                    and desc.get("bodyBatteryValueDescriptorKey") == "bodyBatteryLevel"
                    and isinstance(desc.get("bodyBatteryValueDescriptorIndex"), int)
                ):
                    level_idx = desc["bodyBatteryValueDescriptorIndex"]
                    break

        levels: list[int] = []
        values_array = item.get("bodyBatteryValuesArray")
        if isinstance(values_array, list):
            for entry in values_array:
                if isinstance(entry, list) and len(entry) > level_idx:
                    val = entry[level_idx]
                    if isinstance(val, (int, float)):
                        levels.append(int(val))

        rows.append(
            {
                "calendar_date": str(cal_date),
                "charged": item.get("charged"),
                "drained": item.get("drained"),
                "highest": max(levels) if levels else None,
                "lowest": min(levels) if levels else None,
                "start_level": levels[0] if levels else None,
                "end_level": levels[-1] if levels else None,
                "raw_json": dump_json(item),
            }
        )
    return rows


def normalize_daily_vo2_max(payload: Any) -> list[dict[str, Any]]:
    items = _as_list(payload, "data")
    by_date: dict[str, dict[str, Any]] = {}
    for item in items:
        generic = item.get("generic") if isinstance(item.get("generic"), dict) else None
        running = item.get("running") if isinstance(item.get("running"), dict) else None
        cycling = item.get("cycling") if isinstance(item.get("cycling"), dict) else None

        cal_date = (
            item.get("calendarDate")
            or _get_nested(generic, "calendarDate")
            or _get_nested(running, "calendarDate")
            or _get_nested(cycling, "calendarDate")
        )
        if not cal_date:
            continue
        date_str = str(cal_date)
        row = by_date.setdefault(
            date_str,
            {
                "calendar_date": date_str,
                "vo2_max_generic": None,
                "vo2_max_running": None,
                "vo2_max_cycling": None,
                "fitness_age": None,
                "raw_json": dump_json(item),
            },
        )
        if generic is not None:
            row["vo2_max_generic"] = generic.get("vo2MaxPreciseValue") or generic.get("vo2MaxValue")
            if generic.get("fitnessAge") is not None:
                row["fitness_age"] = generic.get("fitnessAge")
        if running is not None:
            row["vo2_max_running"] = running.get("vo2MaxPreciseValue") or running.get("vo2MaxValue")
            if row["fitness_age"] is None and running.get("fitnessAge") is not None:
                row["fitness_age"] = running.get("fitnessAge")
        if cycling is not None:
            row["vo2_max_cycling"] = cycling.get("vo2MaxPreciseValue") or cycling.get("vo2MaxValue")
            if row["fitness_age"] is None and cycling.get("fitnessAge") is not None:
                row["fitness_age"] = cycling.get("fitnessAge")
        row["raw_json"] = dump_json(item)
    return list(by_date.values())


def normalize_daily_hydration(payload: Any) -> list[dict[str, Any]]:
    items = _as_list(payload, "data")
    rows: list[dict[str, Any]] = []
    for item in items:
        cal_date = item.get("calendarDate")
        if not cal_date:
            continue
        rows.append(
            {
                "calendar_date": str(cal_date),
                "value_ml": item.get("valueInML"),
                "goal_ml": item.get("goalInML"),
                "sweat_loss_ml": item.get("sweatLossInML"),
                "raw_json": dump_json(item),
            }
        )
    return rows


def normalize_weight_measurements(payload: Any) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    if isinstance(payload, dict):
        if isinstance(payload.get("dateWeightList"), list):
            entries.extend(w for w in payload["dateWeightList"] if isinstance(w, dict))
        elif isinstance(payload.get("dailyWeightSummaries"), list):
            for summary in payload["dailyWeightSummaries"]:
                if not isinstance(summary, dict):
                    continue
                if isinstance(summary.get("allWeightMetrics"), list):
                    entries.extend(w for w in summary["allWeightMetrics"] if isinstance(w, dict))
                elif isinstance(summary.get("latestWeight"), dict):
                    entries.append(summary["latestWeight"])
    elif isinstance(payload, list):
        entries.extend(w for w in payload if isinstance(w, dict))

    rows: list[dict[str, Any]] = []
    for item in entries:
        cal_date = item.get("calendarDate")
        if not cal_date:
            continue
        ts_gmt = item.get("timestampGMT")
        sample_pk = item.get("samplePk")
        measurement_id = str(sample_pk) if sample_pk is not None else f"{cal_date}:{ts_gmt or 0}"
        rows.append(
            {
                "measurement_id": measurement_id,
                "calendar_date": str(cal_date),
                "timestamp_gmt": ts_gmt,
                "weight_g": item.get("weight"),
                "bmi": item.get("bmi"),
                "body_fat_pct": item.get("bodyFat"),
                "body_water_pct": item.get("bodyWater"),
                "bone_mass_g": item.get("boneMass"),
                "muscle_mass_g": item.get("muscleMass"),
                "source_type": item.get("sourceType"),
                "raw_json": dump_json(item),
            }
        )
    return rows


def normalize_activities(payload: Any) -> list[dict[str, Any]]:
    items = _as_list(payload, "data", "activities")
    rows: list[dict[str, Any]] = []
    for item in items:
        activity_id = item.get("activityId")
        if activity_id is None:
            continue
        rows.append(
            {
                "activity_id": int(activity_id),
                "activity_name": item.get("activityName"),
                "activity_type": _get_nested(item, "activityType", "typeKey"),
                "start_time_local": item.get("startTimeLocal"),
                "start_time_gmt": item.get("startTimeGMT"),
                "duration_s": item.get("duration"),
                "moving_duration_s": item.get("movingDuration"),
                "distance_m": item.get("distance"),
                "calories": item.get("calories"),
                "avg_hr": item.get("averageHR"),
                "max_hr": item.get("maxHR"),
                "avg_speed_mps": item.get("averageSpeed"),
                "max_speed_mps": item.get("maxSpeed"),
                "elevation_gain_m": item.get("elevationGain"),
                "elevation_loss_m": item.get("elevationLoss"),
                "avg_cadence": item.get("averageRunningCadenceInStepsPerMinute"),
                "training_effect_aerobic": item.get("aerobicTrainingEffect"),
                "training_effect_anaerobic": item.get("anaerobicTrainingEffect"),
                "vo2_max": item.get("vO2MaxValue"),
                "raw_json": dump_json(item),
            }
        )
    return rows


NORMALIZERS: dict[str, tuple[str, str, Callable[[Any], list[dict[str, Any]]], tuple[str, ...]]] = {
    "daily_summaries": ("daily_summaries", "calendar_date", normalize_daily_summaries, ()),
    "daily_steps": ("daily_steps", "calendar_date", normalize_daily_steps, ()),
    "daily_stress": ("daily_stress", "calendar_date", normalize_daily_stress, ()),
    "daily_sleep": ("daily_sleep", "calendar_date", normalize_daily_sleep, ()),
    "daily_hrv": ("daily_hrv", "calendar_date", normalize_daily_hrv, ()),
    "daily_body_battery": (
        "daily_body_battery",
        "calendar_date",
        normalize_daily_body_battery,
        (),
    ),
    "daily_vo2_max": ("daily_vo2_max", "calendar_date", normalize_daily_vo2_max, ()),
    "daily_hydration": ("daily_hydration", "calendar_date", normalize_daily_hydration, ()),
    "weight_measurements": (
        "weight_measurements",
        "measurement_id",
        normalize_weight_measurements,
        (),
    ),
    "activities": (
        "activities",
        "activity_id",
        normalize_activities,
        ("fit_path", "fit_status", "fit_downloaded_at"),
    ),
}


def normalize_and_upsert(conn: sqlite3.Connection, endpoint: str, payload: Any) -> int:
    """Normalize a raw endpoint payload and upsert rows into SQLite."""
    spec = NORMALIZERS.get(endpoint)
    if spec is None:
        return 0
    table, pk_col, fn, preserve_cols = spec
    rows = fn(payload)
    return upsert_rows(conn, table, pk_col, rows, preserve_cols=preserve_cols)


def rebuild_all_normalized(conn: sqlite3.Connection) -> dict[str, int]:
    """Re-normalize every stored raw_responses row into analytical tables."""
    counts: dict[str, int] = {}
    rows = conn.execute(
        "SELECT endpoint, payload_json FROM raw_responses ORDER BY fetched_at ASC"
    ).fetchall()
    for row in rows:
        endpoint = str(row["endpoint"])
        if endpoint not in NORMALIZERS:
            continue
        payload = json.loads(str(row["payload_json"]))
        n = normalize_and_upsert(conn, endpoint, payload)
        counts[endpoint] = counts.get(endpoint, 0) + n
    conn.commit()
    return counts
