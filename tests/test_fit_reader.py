from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from garmin_analytic.fit_reader import extract_activity_file


def _make_zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def test_extract_activity_file_prevents_zip_slip(tmp_path: Path) -> None:
    fit_bytes = b"\x0e\x10\x00\x00\x00\x00\x00\x00.FITpayload"
    raw_zip = _make_zip({"../../evil/12345_ACTIVITY.FIT": fit_bytes})

    out = extract_activity_file(raw_zip, 12345, tmp_path / "fit")

    assert out == tmp_path / "fit" / "12345.fit"
    assert out.read_bytes() == fit_bytes
    assert not (tmp_path / "evil").exists()


def test_extract_activity_file_raw_fit_bytes(tmp_path: Path) -> None:
    fit_bytes = b"\x0e\x10\x00\x00\x00\x00\x00\x00.FITrawdata"
    out = extract_activity_file(fit_bytes, 99, tmp_path / "fit")

    assert out == tmp_path / "fit" / "99.fit"
    assert out.read_bytes() == fit_bytes


def test_extract_activity_file_empty_zip_raises(tmp_path: Path) -> None:
    raw_zip = _make_zip({})
    with pytest.raises(ValueError, match="empty"):
        extract_activity_file(raw_zip, 777, tmp_path / "fit")
