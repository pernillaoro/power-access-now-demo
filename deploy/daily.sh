#!/usr/bin/env bash
# The daily agents, run on the server by energyads-daily.timer (installed by deploy.sh):
#   1. news signals        (app.news.run, minutes)
#   2. bankruptcies        (app.news.bankruptcies --fetch: reruns the scraper when Bolagsverket
#                           has a new weekly file, ~320 MB download; then loads it)
#   3. carbon intensity    (app.carbon.run, seconds)
#   4. listing scan        (powerscan, hours: ~10,000 Lokalguiden listings at 0.5 s a host)
#      then its import     (app.power.powerscan_import)
# Step 4 runs only when POWERSCAN_CONTACT is set in .env (its User-Agent contact).
# Logs: journalctl -u energyads-daily --since today
# Run by hand: sudo systemctl start energyads-daily   (or this script with a step: news|bankruptcies|carbon|listings)
set -uo pipefail
cd "$(dirname "$0")/.."
step="${1:-all}"
status=0
api() { docker compose exec -T api "$@"; }

if [[ $step == all || $step == news ]]; then
  echo "== news agent"
  api python -m app.news.run || status=1
fi
if [[ $step == all || $step == bankruptcies ]]; then
  echo "== bankruptcies (Bolagsverket)"
  api python -m app.news.bankruptcies --fetch || status=1
fi
if [[ $step == all || $step == carbon ]]; then
  echo "== carbon intensity"
  api python -m app.carbon.run || status=1
fi
if [[ $step == all || $step == listings ]]; then
  if api sh -c '[ -n "$POWERSCAN_CONTACT" ]'; then
    echo "== listing scan (powerscan)"
    # Exit 1 = an acceptance check failed (named in the summary): the files are still
    # written, so load them; exit 2 = bad options.
    api sh -c 'cd /srv/powerscan && python -m src.run'
    rc=$?
    [[ $rc -ne 0 ]] && status=1
    if [[ $rc -le 1 ]]; then
      echo "== listing import"
      api python -m app.power.powerscan_import || status=1
    fi
  else
    echo "== listing scan skipped: set POWERSCAN_CONTACT in .env"
  fi
fi
exit $status
