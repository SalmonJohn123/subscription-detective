#!/bin/zsh
set -e
cd "${0:A:h}/.."
if [[ ! -x .venv/bin/python ]]; then
  python3 -m venv .venv
  .venv/bin/python -m pip install -e '.[dev]'
fi
# Unknown service names are looked up on Wikidata (only the name is sent), like the web version.
# Set SD_CATEGORY_LOOKUP=off before running this script to never look anything up online.
export SD_CATEGORY_LOOKUP=${SD_CATEGORY_LOOKUP:-on}
export SD_REMINDER_INTERVAL_MINUTES=60
# Python from python.org on macOS has no root certificates until "Install Certificates.command"
# is run, so HTTPS calls (Google, Wikidata) fail. Use certifi's certificates instead.
if [[ -z "${SSL_CERT_FILE:-}" ]] && cert=$(.venv/bin/python -c 'import certifi; print(certifi.where())' 2>/dev/null); then
  export SSL_CERT_FILE="$cert"
fi
exec .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
