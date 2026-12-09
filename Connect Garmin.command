#!/bin/zsh
# Run by the athlete in Terminal. The Garmin CLI prompts for credentials locally.
cd -- "${0:A:h}" || exit 1
if [[ ! -x .venv/bin/garmin ]]; then
    echo "Install the Garmin client first with .venv/bin/python -m pip install -r requirements-garmin.txt"
    exit 1
fi
echo "Running Mechanics Lab • Unofficial Garmin Connect client"
echo "Login tokens are saved locally. Return to Training plan and choose Check Garmin login after signing in."
exec .venv/bin/garmin login
