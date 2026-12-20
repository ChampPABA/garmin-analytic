"""Project configuration and environment loading."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

from dotenv import load_dotenv


def default_project_root() -> Path:
    """Resolve the repository root relative to this module."""
    return Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    """Runtime paths and sync defaults."""

    project_root: Path
    db_path: Path
    fit_dir: Path
    reports_dir: Path
    request_delay_sec: float = 0.25
    chunk_days: int = 28
    recent_refresh_days: int = 7
    history_floor_date: date = date(2010, 1, 1)

    def ensure_dirs(self) -> None:
        """Create local output directories if they do not exist."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.fit_dir.mkdir(parents=True, exist_ok=True)
        self.reports_dir.mkdir(parents=True, exist_ok=True)


def load_settings(
    project_root: Path | None = None,
    *,
    request_delay_sec: float = 0.25,
) -> Settings:
    """Load `.env` (explicit path) without overriding existing environment vars."""
    root = (project_root or default_project_root()).resolve()
    env_file = root / ".env"
    if env_file.exists():
        load_dotenv(dotenv_path=env_file, override=False)

    return Settings(
        project_root=root,
        db_path=root / "data" / "garmin.db",
        fit_dir=root / "data" / "fit",
        reports_dir=root / "reports",
        request_delay_sec=max(0.0, request_delay_sec),
    )
