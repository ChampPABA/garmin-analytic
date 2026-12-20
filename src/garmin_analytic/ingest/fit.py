"""Hardened extraction and parsing for Garmin .FIT activity files."""

from __future__ import annotations

import io
import os
import re
import tempfile
import zipfile
import zlib
from pathlib import Path, PurePosixPath

import pandas as pd
from garmin_fit_sdk import Decoder, Stream

from ..errors import FitExtractionError

SEMICIRCLES_TO_DEGREES = 180.0 / (2**31)
DEFAULT_MAX_FIT_BYTES = 100 * 1024 * 1024  # 100 MiB uncompressed cap
MAX_ZIP_MEMBERS = 16
ALLOWED_ACTIVITY_SUFFIXES = frozenset({".fit", ".gpx", ".tcx"})
READ_CHUNK_BYTES = 64 * 1024
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")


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


def _validate_member_path(filename: str) -> PurePosixPath:
    """Fail-closed validation against absolute paths, Windows drives, and '..' traversal."""
    if not filename:
        raise FitExtractionError("ZIP member has an empty filename.")
    if filename.startswith(("/", "\\")) or _WINDOWS_DRIVE_RE.match(filename):
        raise FitExtractionError(f"Unsafe absolute path in ZIP archive: {filename!r}")
    normalized = PurePosixPath(filename.replace("\\", "/"))
    if any(part == ".." for part in normalized.parts):
        raise FitExtractionError(f"Unsafe path traversal in ZIP archive: {filename!r}")
    return normalized


def _read_member_bounded(
    archive: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    max_bytes: int,
    activity_id: int,
) -> bytes:
    """Stream decompressed bytes and abort immediately if actual size exceeds ``max_bytes``."""
    if max_bytes < 1:
        raise ValueError("max_uncompressed_bytes must be >= 1")

    buffer = bytearray()
    with archive.open(info, mode="r") as stream:
        while True:
            chunk = stream.read(READ_CHUNK_BYTES)
            if not chunk:
                break
            if len(buffer) + len(chunk) > max_bytes:
                raise FitExtractionError(
                    f"Activity {activity_id} archive member exceeds "
                    f"{max_bytes} uncompressed bytes limit."
                )
            buffer.extend(chunk)
    if not buffer:
        raise FitExtractionError(f"Extracted member is empty for activity {activity_id}")
    return bytes(buffer)


def extract_activity_file(
    raw_bytes: bytes,
    activity_id: int,
    fit_dir: Path,
    *,
    max_uncompressed_bytes: int = DEFAULT_MAX_FIT_BYTES,
) -> Path:
    """Extract a downloaded Garmin activity payload safely into ``fit_dir``."""
    if max_uncompressed_bytes < 1:
        raise ValueError("max_uncompressed_bytes must be >= 1")
    if not raw_bytes:
        raise FitExtractionError(f"Empty activity file bytes for activity {activity_id}")

    if zipfile.is_zipfile(io.BytesIO(raw_bytes)):
        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes)) as archive:
                all_entries = archive.infolist()
                if len(all_entries) > MAX_ZIP_MEMBERS:
                    raise FitExtractionError(
                        f"Activity {activity_id} ZIP archive has too many entries "
                        f"({len(all_entries)} > {MAX_ZIP_MEMBERS})."
                    )
                members = [info for info in all_entries if not info.is_dir()]
                if not members:
                    raise FitExtractionError(
                        f"Activity ZIP archive is empty for activity {activity_id}"
                    )

                validated = [(info, _validate_member_path(info.filename)) for info in members]
                allowed_candidates = [
                    pair
                    for pair in validated
                    if pair[1].suffix.lower() in ALLOWED_ACTIVITY_SUFFIXES
                ]
                if not allowed_candidates:
                    allowed = ", ".join(sorted(ALLOWED_ACTIVITY_SUFFIXES))
                    raise FitExtractionError(
                        f"No allowed activity file ({allowed}) "
                        f"found in activity {activity_id} archive."
                    )
                fit_candidates = [
                    pair for pair in allowed_candidates if pair[1].suffix.lower() == ".fit"
                ]
                chosen_info, chosen_path = (
                    fit_candidates[0] if fit_candidates else allowed_candidates[0]
                )
                suffix = chosen_path.suffix.lower()
                payload = _read_member_bounded(
                    archive,
                    chosen_info,
                    max_uncompressed_bytes,
                    activity_id,
                )
                destination = fit_dir / f"{activity_id}{suffix}"
                return _atomic_write_bytes(destination, payload)
        except (
            zipfile.BadZipFile,
            zlib.error,
            EOFError,
            RuntimeError,
            NotImplementedError,
        ) as exc:
            raise FitExtractionError(
                f"Failed to extract ZIP archive for activity {activity_id}: {type(exc).__name__}"
            ) from exc

    if _is_raw_fit(raw_bytes):
        if len(raw_bytes) > max_uncompressed_bytes:
            raise FitExtractionError(
                f"Raw .FIT file for activity {activity_id} exceeds "
                f"{max_uncompressed_bytes} bytes limit."
            )
        return _atomic_write_bytes(fit_dir / f"{activity_id}.fit", raw_bytes)

    raise FitExtractionError(f"Unrecognized activity file format for activity {activity_id}")


def _convert_positions(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    out = df.copy()
    for src, dst in (("position_lat", "latitude_deg"), ("position_long", "longitude_deg")):
        if src in out.columns:
            numeric = pd.Series(
                pd.to_numeric(out[src], errors="coerce"),
                index=out.index,
                dtype="float64",
            )
            out[dst] = numeric * SEMICIRCLES_TO_DEGREES
    return out


def read_fit_dataframes(fit_path: Path) -> dict[str, pd.DataFrame]:
    """Parse a `.fit` file into pandas DataFrames for records, laps, and sessions."""
    stream = Stream.from_file(str(fit_path))
    decoder = Decoder(stream)
    messages, errors = decoder.read()
    if errors and not messages:
        raise FitExtractionError(f"Failed to decode {fit_path}: {errors[:3]}")

    records_df = _convert_positions(pd.DataFrame(messages.get("record_mesgs", [])))
    laps_df = pd.DataFrame(messages.get("lap_mesgs", []))
    sessions_df = pd.DataFrame(messages.get("session_mesgs", []))

    return {
        "records": records_df,
        "laps": laps_df,
        "sessions": sessions_df,
    }
