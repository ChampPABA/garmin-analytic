# garmin-analytic

Local-first Python CLI for syncing your Garmin Connect health and activity history via the official **Garmin Connect Personal API** (`garmin-connect-personal-api-python`) into a local SQLite database (`data/garmin.db`) and `.FIT` archive (`data/fit/`), with `pandas`/`matplotlib` summaries and `garmin-fit-sdk` parsing.

## Features

- Official read-only Garmin Connect Personal API (no scraping or unofficial logins)
- Auto-discovers account history start date and syncs health metrics in 28-day resumable chunks
- Incremental refreshes with HTTP `401` token refresh, HTTP `429`/5xx exponential backoff, and clean Ctrl+C resume (exit code `130`)
- Versioned SQLite schema migrations (`PRAGMA user_version`), raw JSON archive (`raw_responses`), and 10 normalized analytical tables (`rebuild` supported offline)
- Allowlisted SQL table/column identifiers, fail-closed zip-slip protection, streaming 100 MiB `.FIT` extraction limit, and secret-safe auth errors
- Local-first by default: `.env`, `data/`, and `reports/` are gitignored

## Package Structure

```text
src/garmin_analytic/
├── __init__.py          # Public exports
├── __main__.py          # `python -m garmin_analytic` entrypoint
├── config.py            # Validated Settings + .env loading
├── errors.py            # Custom exception hierarchy
├── clients/             # GarminApiProtocol seam + ResilientGarminClient
├── storage/             # Versioned SQLite schema, GarminRepository, normalizers
├── ingest/              # Endpoint specs, hardened .FIT extractor, IngestionPipeline
├── analytics/           # Read-only pandas summaries + headless matplotlib charts
└── cli.py               # Thin CLI wrapper
```

## Requirements

- Python 3.12+
- [`uv`](https://docs.astral.sh/uv/)
- A **Garmin Connect Personal API Key** (generate from Garmin Connect Web -> Account Settings -> Personal API Key)

## Quick Start

```bash
git clone https://github.com/ChampPABA/garmin-analytic.git
cd garmin-analytic
cp .env.example .env
chmod 600 .env
# Paste your GARMIN_PERSONAL_API_KEY into .env

uv sync
uv run python -m garmin_analytic probe
uv run garmin-analytic sync --recent-days 14 --limit-fit 5
uv run garmin-analytic status
uv run garmin-analytic summary --charts
```

## Common Commands

| Command | Description |
| --- | --- |
| `uv run garmin-analytic probe` | Verify API key authentication and inspect current DB state |
| `uv run garmin-analytic sync` | Full-history backfill (auto-discovers start date) + download pending `.FIT` files |
| `uv run garmin-analytic sync --recent-days 14` | Sync only the last 14 days of health metrics (plus new activities & pending `.FIT` files) |
| `uv run garmin-analytic sync --start-date 2024-01-01` | Sync health metrics starting from a specific date |
| `uv run garmin-analytic sync --skip-fit` | Sync health metrics and activities without downloading `.FIT` files |
| `uv run garmin-analytic sync --fit-only` | Download only pending `.FIT` files |
| `uv run garmin-analytic sync --retry-failed-fit` | Retry `.FIT` downloads previously marked `failed` |
| `uv run garmin-analytic status` | Show SQLite schema version, table counts, date coverage, chunk statuses, and `.FIT` stats |
| `uv run garmin-analytic rebuild` | Re-normalize analytical tables from stored `raw_responses` (offline) |
| `uv run garmin-analytic summary --charts` | Print `pandas` health/activity overview and save PNG charts to `reports/` |

## Development Checks

```bash
uv run ruff check src tests
uv run pyright
uv run pytest -v
```

## Privacy & Security

- Never commit `.env`, `data/`, or `reports/`. All personal data and API credentials stay on your machine.
- Garmin Personal API keys are read-only and intended for personal use by the account owner.
