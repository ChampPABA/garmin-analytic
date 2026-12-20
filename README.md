# garmin-analytic

Local-first Python CLI for syncing your Garmin Connect health and activity history via the official **Garmin Connect Personal API** (`garmin-connect-personal-api-python`) into a local SQLite database (`data/garmin.db`) and `.FIT` archive (`data/fit/`), with `pandas`/`matplotlib` summaries and `garmin-fit-sdk` parsing.

## Features

- Uses the official read-only Garmin Connect Personal API (no scraping or unofficial logins)
- Auto-discovers account history start date and syncs health metrics in 28-day resumable chunks
- Incremental daily refreshes with HTTP `401` token refresh and HTTP `429`/5xx exponential backoff
- Stores both raw JSON payloads (`raw_responses`) and 10 normalized SQLite tables (`rebuild` supported offline)
- Safe ZIP-to-`.FIT` extraction (`data/fit/<activity_id>.fit`) with zip-slip protection and `garmin-fit-sdk` DataFrame helper
- Local-first by default: `.env`, `data/`, and `reports/` are gitignored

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
uv run garmin-analytic probe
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
| `uv run garmin-analytic status` | Show SQLite table counts, date coverage, chunk statuses, and `.FIT` download stats |
| `uv run garmin-analytic rebuild` | Re-normalize analytical tables from stored `raw_responses` (offline) |
| `uv run garmin-analytic summary --charts` | Print `pandas` health/activity overview and save PNG charts to `reports/` |

## Privacy & Security

- Never commit `.env`, `data/`, or `reports/` — all personal data and API credentials stay on your machine.
- Garmin Personal API keys are read-only and intended for personal use by the account owner.
