#!/usr/bin/env bash
# Run Stock Ratings in a browser instead of the Mac app. Creates the venv on first run.
set -e
cd "$(dirname "$0")"

if [ ! -d .venv ]; then
    echo "Creating virtualenv..."
    /opt/homebrew/bin/python3.12 -m venv .venv
    .venv/bin/python -m pip install --upgrade pip
    .venv/bin/python -m pip install -r requirements.txt
fi

exec .venv/bin/python -m streamlit run app.py "$@"
