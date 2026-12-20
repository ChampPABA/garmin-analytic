"""Safe extraction and parsing helpers for Garmin .FIT activity files."""

from __future__ import annotations

import io
import os
import tempfile
import zipfile
from pathlib import Path

import pandas as pd
from garmin_fit_sdk import Decoder, Stream

SEMICIRCLES_TO_DEGREES = 180.0 / (2**31)


def _atomic_write_bytes(destination: Path, data: bytes) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=destination.parent,
            prefix=f".{destination.name}.",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(data)
        os.replace(tmp_path, destination)
        return destination
    except Exception:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise


def _is_raw_fit(raw_bytes: bytes) -> bool:
    return len(raw_bytes) >= 12 and raw_bytes[8:12] == b".FIT"


def extract_activity_file(raw_bytes: bytes, activity_id: int, fit_dir: Path) -> Path:
    """Extract a downloaded Garmin activity payload safely into ``fit_dir``."""
    if not raw_bytes:
        raise ValueError(f"Empty activity file bytes for activity {activity_id}")

    if zipfile.is_zipfile(io.BytesIO(raw_bytes)):
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as archive:
            members = [info for info in archive.infolist() if not info.is_dir()]
            if not members:
                raise ValueError(f"Activity ZIP archive is empty for activity {activity_id}")

            fit_members = [m for m in members if Path(m.filename).suffix.lower() == ".fit"]
            chosen = fit_members[0] if fit_members else members[0]
            # Always ignore archive directory paths to prevent zip-slip attacks.
            suffix = Path(chosen.filename).suffix.lower() or ".fit"
            destination = fit_dir / f"{activity_id}{suffix}"
            payload = archive.read(chosen)
            if not payload:
                raise ValueError(f"Extracted member is empty for activity {activity_id}")
            return _atomic_write_bytes(destination, payload)

    if _is_raw_fit(raw_bytes):
        return _atomic_write_bytes(fit_dir / f"{activity_id}.fit", raw_bytes)

    raise ValueError(f"Unrecognized activity file format for activity {activity_id}")


def _convert_positions(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    out = df.copy()
    for src, dst in (("position_lat", "latitude_deg"), ("position_long", "longitude_deg")):
        if src in out.columns:
            out[dst] = pd.to_numeric(out[src], errors="coerce") * SEMICIRCLES_TO_DEGREES
    return out


def read_fit_dataframes(fit_path: Path) -> dict[str, pd.DataFrame]:
    """Parse a `.fit` file into pandas DataFrames for records, laps, and sessions."""
    stream = Stream.from_file(str(fit_path))
    decoder = Decoder(stream)
    messages, errors = decoder.read()
    if errors and not messages:
        raise ValueError(f"Failed to decode {fit_path}: {errors[:3]}")

    records_df = _convert_positions(pd.DataFrame(messages.get("record_mesgs", [])))
    laps_df = pd.DataFrame(messages.get("lap_mesgs", []))
    sessions_df = pd.DataFrame(messages.get("session_mesgs", []))

    return {
        "records": records_df,
        "laps": laps_df,
        "sessions": sessions_df,
    }
