from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from garmin_analytic.config import Settings
from garmin_analytic.errors import FitExtractionError, GarminHttpError
from garmin_analytic.ingest import IngestionPipeline, extract_activity_file
from garmin_analytic.storage import GarminRepository
from tests.conftest import FakeGarminClient


def _make_zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        project_root=tmp_path,
        db_path=tmp_path / "data" / "garmin.db",
        fit_dir=tmp_path / "data" / "fit",
        reports_dir=tmp_path / "reports",
        request_delay_sec=0.0,
    )


def test_extract_rejects_zip_slip_and_extracts_valid_member(tmp_path: Path) -> None:
    fit_bytes = b"\x0e\x10\x00\x00\x00\x00\x00\x00.FITpayload"
    fit_dir = tmp_path / "fit"

    for bad_name in ("../../evil/12345.fit", "/etc/passwd", "C:\\evil\\12345.fit"):
        with pytest.raises(FitExtractionError, match="Unsafe"):
            extract_activity_file(_make_zip({bad_name: fit_bytes}), 12345, fit_dir)

    valid_zip = _make_zip({"nested/activity_12345.FIT": fit_bytes})
    out = extract_activity_file(valid_zip, 12345, fit_dir)
    assert out == fit_dir / "12345.fit"
    assert out.read_bytes() == fit_bytes


def test_extract_rejects_oversized_member_while_streaming(tmp_path: Path) -> None:
    # Highly compressible payload exceeds 1024-byte streaming limit despite small ZIP size
    raw_zip = _make_zip({"big.fit": b"A" * 4096})
    with pytest.raises(FitExtractionError, match="exceeds"):
        extract_activity_file(raw_zip, 42, tmp_path / "fit", max_uncompressed_bytes=1024)


def test_extract_raw_fit_and_reject_empty_zip(tmp_path: Path) -> None:
    fit_bytes = b"\x0e\x10\x00\x00\x00\x00\x00\x00.FITrawdata"
    out = extract_activity_file(fit_bytes, 99, tmp_path / "fit")
    assert out == tmp_path / "fit" / "99.fit"
    assert out.read_bytes() == fit_bytes

    with pytest.raises(FitExtractionError, match="empty"):
        extract_activity_file(_make_zip({}), 777, tmp_path / "fit")

    with pytest.raises(FitExtractionError, match="Unrecognized"):
        extract_activity_file(b"not a zip or fit file", 778, tmp_path / "fit")


def test_sync_fit_statuses_and_retry_failed(tmp_path: Path) -> None:
    cfg = _settings(tmp_path)
    cfg.fit_dir.mkdir(parents=True)
    (cfg.fit_dir / "1.fit").write_bytes(b"already-here")

    attempt_5_ok = False

    def _download(aid: int | str) -> bytes:
        nonlocal attempt_5_ok
        activity_id = int(aid)
        if activity_id == 2:
            raise GarminHttpError(status_code=404, method="GET", url="https://example.test/fit/2")
        if activity_id == 3:
            raise GarminHttpError(status_code=204, method="GET", url="https://example.test/fit/3")
        if activity_id == 4:
            return b""
        if activity_id == 5:
            if not attempt_5_ok:
                attempt_5_ok = True
                return b"corrupt-bytes"
            return _make_zip({"ok.fit": b"\x0e\x10\x00\x00\x00\x00\x00\x00.FITok"})
        raise AssertionError(f"Unexpected download call for {activity_id}")

    client = FakeGarminClient(download_activity_fn=_download)
    with GarminRepository(cfg.db_path) as repo:
        repo.init_schema()
        repo.upsert_rows(
            "activities",
            "activity_id",
            [{"activity_id": i, "raw_json": "{}"} for i in range(1, 6)],
        )
        repo.commit()

        pipeline = IngestionPipeline(client, repo, cfg)
        res = pipeline.sync_fit_files()
        assert res.reused_existing == 1
        assert res.unavailable == 3
        assert res.failed == 1
        assert res.downloaded == 0

        # retry_failed=True retries only activity 5
        retry_res = pipeline.sync_fit_files(retry_failed=True)
        assert retry_res.downloaded == 1
        assert retry_res.failed == 0
        assert retry_res.unavailable == 0
        assert retry_res.reused_existing == 0

        df = repo.read_table_df("activities").sort_values("activity_id")
        assert list(df["fit_status"]) == [
            "downloaded",
            "unavailable",
            "unavailable",
            "unavailable",
            "downloaded",
        ]


def test_extract_rejects_member_count_and_disallowed_suffix(tmp_path: Path) -> None:
    from garmin_analytic.ingest.fit import MAX_ZIP_MEMBERS, read_fit_dataframes

    fit_bytes = b"\x0e\x10\x00\x00\x00\x00\x00\x00.FITpayload"
    too_many = {f"m{i}.fit": fit_bytes for i in range(MAX_ZIP_MEMBERS + 1)}
    with pytest.raises(FitExtractionError, match="too many entries"):
        extract_activity_file(_make_zip(too_many), 10, tmp_path / "fit")

    with pytest.raises(FitExtractionError, match="No allowed activity file"):
        extract_activity_file(_make_zip({"run.exe": b"MZ"}), 11, tmp_path / "fit")

    # Non-activity manifest preceding valid .gpx still extracts the .gpx cleanly
    mixed_zip = _make_zip({"manifest.json": b"{}", "track.gpx": b"<gpx/>"})
    out_gpx = extract_activity_file(mixed_zip, 12, tmp_path / "fit")
    assert out_gpx == tmp_path / "fit" / "12.gpx"
    assert out_gpx.read_bytes() == b"<gpx/>"

    # Raw .FIT validates max_uncompressed_bytes consistently
    with pytest.raises(ValueError, match="max_uncompressed_bytes"):
        extract_activity_file(fit_bytes, 13, tmp_path / "fit", max_uncompressed_bytes=0)

    # sync_fit_files reuses existing non-.fit allowed file (.gpx) on disk
    cfg = _settings(tmp_path)
    cfg.fit_dir.mkdir(parents=True, exist_ok=True)
    (cfg.fit_dir / "12.gpx").write_bytes(b"<gpx/>")
    client = FakeGarminClient(
        download_activity_fn=lambda _aid: (_ for _ in ()).throw(AssertionError("should reuse"))
    )
    with GarminRepository(cfg.db_path) as repo:
        repo.init_schema()
        repo.upsert_rows("activities", "activity_id", [{"activity_id": 12, "raw_json": "{}"}])
        repo.commit()
        res = IngestionPipeline(client, repo, cfg).sync_fit_files()
        assert res.reused_existing == 1

    bad_fit = tmp_path / "bad.fit"
    bad_fit.write_bytes(b"not a real fit")
    with pytest.raises(FitExtractionError, match="Failed to decode"):
        read_fit_dataframes(bad_fit)
