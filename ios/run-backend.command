#!/bin/zsh
set -e
cd "${0:A:h}/.."
if [[ ! -x .venv/bin/python ]]; then
  python3 -m venv .venv
  .venv/bin/python -m pip install -e '.[dev]'
fi
export SD_CATEGORY_LOOKUP=off
export SD_REMINDER_INTERVAL_MINUTES=60
exec .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
