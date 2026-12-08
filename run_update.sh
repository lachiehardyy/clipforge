#!/bin/bash
# Started (detached) by the app when you press "Update now": applies the downloaded update, then starts ClipForge again.
{
cd "$(dirname "$0")" || exit 1
PORT="${1:-8765}"
mkdir -p data
sleep 0.5
bash ./check_update.sh "$PORT" >> data/update.log 2>&1
NO_BROWSER=1 PORT="$PORT" nohup ./.venv/bin/python app.py >> data/server.log 2>&1 &
exit 0
}
