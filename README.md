# Running Mechanics Lab

Local-first, read-only Garmin running dynamics dashboard. No account key or real athlete data included. Python 3.11+ recommended.

## Run on macOS

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m streamlit run app.py --server.address 127.0.0.1
```

Open http://localhost:8501. Enter a Garmin Connect **Personal API** key into the local password field, select dates, then click Sync Garmin. Or export original activity FIT/ZIP files from Garmin Connect and upload them. The app stores raw files in local `data/` with SHA-256 filenames and a separate synced-ID index. Subsequent syncs skip downloaded IDs. If a FIT file is deleted, remove the corresponding synced index or re-import the original manually. Saved connections use macOS Keychain. A Garmin key can also be provided through the `GARMIN_API_KEY` environment variable (avoid shell history, shared terminals and GitHub). Only use the app bound to localhost; do not deploy it publicly.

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

`python -m unittest -v` runs the full suite, including mocked Strava sync, strength scheduling and race forecasts. Live API and real FIT validation require your own key and sample activities. References: https://developer.garmin.com/gc-developer-program/personal/personal-faq/ and https://github.com/garmin/connect-personal-api-python and https://github.com/garmin/fit-python-sdk.

## Running and strength

Use **Today** for your daily session, weekly progress and recovery. **Race** groups readiness, A/B/C forecasts, benchmarks, weekly reviews and goal settings. Forecasts are conditional estimates. Training efforts can be compared separately without marking them as races. Weekly snapshots stay in the local data directory. **Training plan** combines the race calendar with strength sessions. Choose a week and open **Schedule strength** to save one planned lift per date. Select **No lift** to clear the plan. Completed activities remain separate. **Performance** contains matched runs, trends, comparisons and training insights. Open the sidebar for connections and analysis filters.

In the sidebar, open **Connect Strava**, enter the app credentials locally, select **Start connection** and **Authorize on Strava**, and approve activity access. Keep the dashboard tab open. It completes authorization and imports activities automatically. By default it saves Strava separately in macOS Keychain and syncs on each new dashboard session. Uncheck the save option for session-only access. Use **Sync Strava activities** for a manual retry or **Disconnect Strava** to remove only its saved access. Garmin and weather sync are optional. The import covers at least the last year and goes back to the first imported FIT run if earlier. Dates use New York time.

In **Activities → Strength**, review generic Strava workouts and correct labels inferred from weight training titles. Review and Other entries are excluded from lifting totals. Labels are local and survive repeat imports. Repeated syncs update activities by Strava ID. They do not remove previously imported activities deleted on Strava.

**Recovery** summarizes lifting and Garmin readings. Weekly totals add recorded running minutes and lifting duration without converting strength work into miles. Time can include rest between sets. The app does not infer weights, repetitions or intensity from session length.

## Garmin workout delivery

Under **Training plan → Garmin workouts**, choose a planned run in the selected week. Set an optional pace or heart-rate range and download the FIT workout. The file does not automatically schedule a calendar entry. For USB transfer, copy it to the watch's GARMIN/NewFiles folder using a data cable and an MTP-compatible file manager, then disconnect and open Run → Training → Workouts. See [Garmin's workout file guide](https://developer.garmin.com/fit/cookbook/encoding-workout-files/).

Easy, long and race runs use distance steps. Race steps use the full event distance. Interval sessions use a distance warm-up, two timed ten-minute work steps with three minutes of recovery, and a distance cool-down. The actual total depends on running pace. Only the work steps receive the custom target.

### Optional Garmin Connect publishing

The dashboard uses the [unofficial garmin-connect-api client](https://github.com/happyc0der/garmin-connect-api) locally. Its private endpoints can change and its author warns that use is not sanctioned by Garmin's terms. This is separate from the read-only Garmin Personal API. The client stores account tokens on this computer and can make changes to your account. For file-only use, skip installation and login.

From the project folder, install with `.venv/bin/python -m pip install -r requirements-garmin.txt`. On macOS, double-click **Connect Garmin.command** or run `.venv/bin/garmin login` in Terminal. Complete any MFA there. Keep the default token directory outside the repository. Return to **Send to Garmin Connect**, check login and find your 955.

- **Send selected run** uses the preview. **Sync next 7 days** includes today and six more days, even across calendar weeks. Batch sync uses open targets by default and retains previously sent targets for unchanged session types.
- Opt-in automatic sync checks the next seven days on dashboard open and plan changes. There is no background service. Review old dates in Garmin workouts to unschedule tracked entries individually.
- Only this dashboard's tracked workouts are updated. The local delivery database tracks progress so retries can resume. Keep it when moving your local data. Check Garmin Connect after ambiguous errors before retrying.
- A queued workout reaches the watch on device sync. Garmin Connect acceptance does not confirm delivery to the watch.

## Adaptive coaching

Under **Training plan → Paces**, **Your training paces** compares current, four-week-old and goal-equivalent estimates. The latest tagged 3–27 mile race within 90 days provides a Riegel marathon equivalent. Otherwise four or more qualifying runs provide a provisional estimate. Unrated runs can include workouts. Effort and pace ranges are planning heuristics.

In **Training plan → Settings → Adaptive workouts**, choose today or a future date before race day, then enable or schedule the switch. Editing the date alone leaves the plan unchanged. You can change or cancel the start. The calendar shows which days are standard and adaptive, even within a single week. The first scheduled run on or after the saved date uses adaptive coaching. The switch applies only to the current block.

Adaptive coaching switches the current block to a phase-based rotation with at most one quality session per week. The standard plan remains available. Check the Garmin preview before sending. Coach targets apply to work steps only. Hills, strides and benchmarks use effort. Seven-day sync retains prior target choices for unchanged session types, including open targets. A hard effort logged on a recent planned easy day can trigger a lighter week.

**Activities → Run detail → Post-run coaching** compares a run to a saved prescription. Opening the calendar saves the next seven days locally in `prescriptions.sqlite`. Explicit downloads and successful Garmin sends take precedence over calendar snapshots. The last explicit prescription on each date wins. No historical plans are inferred. For double runs, confirm which activity to compare. Step boundaries use FIT distance (or integrated speed) and moving time, excluding gaps over ten seconds. These are estimates, especially after manual lap changes. HR targets require at least 80% heart-rate coverage per step. The HR drop is the change from the beginning to the end of each recovery jog.

## Marathon coach

Open **Race → Readiness** for the current training priority and a comparison with four weeks ago. The scorecard uses the saved marathon goal and unfiltered local running history. The four-week mean includes zero-mile weeks after the import boundary. The longest training run excludes tagged races. Long-run drift compares heart rate at similar speed, without assuming the run was at goal pace. The indicators are coaching heuristics, not calibrated finish probabilities.

Checkpoints come from the existing calendar. The FIT download saves the planned steps locally. It does not push a workout or change the schedule. The history shows estimated work segments on single-run dates with complete work steps. Date matching alone cannot confirm execution.

The weekly review covers up to twelve completed Monday–Sunday weeks. It reconstructs activity, strength, matched heart rate and Garmin recovery as of the selected Sunday. Projection changes require two consecutive saved forecasts with an unchanged goal. Missing training records can reflect incomplete imports.


## Adaptive scheduling

In **Training plan → Calendar → Adjust schedule**, preview and save a move, swap, skip, easier session, date lock or time off. Moves stay in one Monday–Sunday week and cannot overwrite a completed run or race. Time off can span weeks. Missed runs can move to a free date in the current week. A lock protects manual date changes. Recovery adjustments and logged runs still take priority. Settings and edits belong to the current race block.

The calendar flags long or quality sessions on or immediately after lower-body or full-body lifting, including planned lifts. Suggested moves are optional. Strength labels describe focus, not measured fatigue.

**Outdoor forecast and effort targets** requests a seven-day forecast from Open-Meteo only when clicked. The request uses the latest outdoor start rounded to 0.1 degrees and New York time. Forecasts last six hours in the session. At 75°F apparent temperature or 20 mph wind, the dashboard suggests an optional open target. This planning rule is not a safety threshold. Accepted overrides stay on the date until cleared. Manual single sends follow the selected target.

Under **Garmin workouts → Send to Garmin Connect**, review the next seven days and send replacements before removing an old scheduled date. Manual targets stay with the same date and session type. Recheck them after moves. Cleanup is separate from automatic sync, restricted to dashboard-tracked rest, skipped and time-off dates. It checks the scheduled workout ID and ownership description before removing a calendar entry. The library workout remains available. Sync the watch in Garmin Connect afterward.
