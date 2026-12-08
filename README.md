# Running Mechanics Lab

Local-first, read-only Garmin running dynamics dashboard. No account key or real athlete data included. Python 3.11+ recommended.

## Run on macOS

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m streamlit run app.py --server.address 127.0.0.1
```

Open http://localhost:8501. Enter a Garmin Connect **Personal API** key into the local password field, select dates, then click Sync Garmin. Or export original activity FIT/ZIP files from Garmin Connect and upload them. The app stores raw files in local `data/` with SHA-256 filenames and a separate synced-ID index. Subsequent syncs skip downloaded IDs. If a FIT file is deleted, remove the corresponding synced index or re-import the original manually. No credentials are written by the app; keys can instead be provided as the `GARMIN_API_KEY` environment variable (avoid shell history, shared terminals and GitHub). Only use the app bound to localhost; do not deploy it publicly.

Optional command-line sync (prompts securely if environment variable absent):

```sh
python garmin_sync.py --days 90 --max-runs 100
```

## Analysis

- Trends: per-run averages and trailing 5-run median.
- Pace relationships: scatter by Garmin subtype; use a narrow pace window, optionally cap climb per mile.
- Before/after: median and sample counts on each side of a selected change date. Select one subtype and comparable pace first.
- Run detail: moving record samples against distance or timestamp.
- Export: filtered CSV without GPS routes or exact timestamps, missing-data coverage.

Garmin FIT SDK applies scaling; cadence cycles/min are converted to steps/min, vertical oscillation mm to cm, step length mm to meters. Pace = timer seconds / distance in miles / 60. GCT balance is displayed as the recorded percentage (side convention not assumed). Missing data remain missing. Single-session running FIT files only; multisport activities are excluded. Running-dynamics sensor availability varies. Date display assumes America/New_York. Pace and terrain filters are based on whole-run summaries, not grade-adjusted pace or segment matching. Training type, shoes, sensor source and weather aren't controlled. Verify a few values against Garmin before using conclusions. No diagnostic or injury-risk scoring.

## GitHub

Create an empty **private** repository named `running-mechanics-lab` at https://github.com/new, then from this directory:

```sh
git init -b main
git add app.py mechanics.py garmin_sync.py requirements.txt README.md test_mechanics.py .gitignore
git commit -m 'Initial running mechanics dashboard'
git remote add origin https://github.com/mmestres91/running-mechanics-lab.git
git push -u origin main
```

Do not upload FIT files, CSV exports, synced IDs, tokens or secrets. Garmin Personal API is intended for accessing your own data, not a multi-user commercial service. Review Garmin terms before any commercial integration.

## Tests

`python -m unittest -v test_mechanics` tests unit conversion, pace and before/after calculations. Live API and real FIT validation require your own key and sample activities. References: https://developer.garmin.com/gc-developer-program/personal/personal-faq/ and https://github.com/garmin/connect-personal-api-python and https://github.com/garmin/fit-python-sdk.
