#!/usr/bin/env bash
# Run the PAPER swarm on this machine and serve the dashboard. Restarts the loop if it ever exits; resumes from data/checkpoint.pkl.
#   scripts/run_local.sh            then open http://127.0.0.1:8000/index.html
# Optional LLM layer: export SWARM_LLM_MODEL and SWARM_LLM_API_KEY (or XAI_API_KEY) first. Never paste keys into files or chat.
set -uo pipefail
cd "$(dirname "$0")/.."
PORT="${PORT:-8000}"
python3 -m http.server "$PORT" --bind 127.0.0.1 >/dev/null 2>&1 &
SERVER=$!
trap 'kill "$SERVER" 2>/dev/null || true' EXIT INT TERM
echo "dashboard: http://127.0.0.1:$PORT/index.html   (Ctrl-C stops the loop and the server)"
python3 -m swarm.cli doctor || echo "doctor reported problems; starting anyway"
while true; do
  python3 -m swarm.cli run --interval 15 --data data --verbose
  echo "run exited with $?; restarting in 15s"
  sleep 15
done
