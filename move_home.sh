#!/bin/bash
# Moves the ClipForge folder out of Downloads / Documents / Desktop (macOS blocks background apps from reading those),
# repairs it, installs the ClipForge app for the new place and starts ClipForge from there.
# Usage: move_home.sh <old folder> <new folder> <port>      (the app copies this to a temp file and runs it detached)
OLD="$1"; NEW="$2"; PORT="${3:-8765}"
mkdir -p "$HOME/Library/Logs"
exec >> "$HOME/Library/Logs/ClipForge-move.log" 2>&1
echo "--- $(date) moving $OLD -> $NEW"
up() { curl -s -m 1 -o /dev/null "http://localhost:$PORT/api/me"; }

# wait for the running ClipForge to stop
for i in $(seq 1 40); do up || break; sleep 0.5; done
sleep 1

start_old() { (cd "$OLD" && NO_BROWSER=1 PORT="$PORT" nohup .venv/bin/python app.py >> data/server.log 2>&1 &); }
if [ -e "$NEW" ]; then echo "target already exists"; start_old; sleep 4; open "http://localhost:$PORT"; exit 1; fi
if ! mv "$OLD" "$NEW"; then echo "move failed"; start_old; sleep 4; open "http://localhost:$PORT"; exit 1; fi

# the Python environment remembers where it was created: point its scripts at the new place
for f in "$NEW"/.venv/bin/*; do
  [ -f "$f" ] && [ ! -L "$f" ] || continue
  grep -Iq . "$f" 2>/dev/null || continue
  grep -q "$OLD/.venv" "$f" 2>/dev/null && { sed -i.bak "s#$OLD/.venv#$NEW/.venv#g" "$f"; rm -f "$f.bak"; }
done

bash "$NEW/install_app.sh" "$NEW" "$PORT"
open "$HOME/Applications/ClipForge.app"
for i in $(seq 1 90); do up && { echo "up via the app"; exit 0; }; sleep 1; done

echo "the app did not start it; starting directly"
(cd "$NEW" && NO_BROWSER=1 PORT="$PORT" nohup .venv/bin/python app.py >> data/server.log 2>&1 &)
sleep 5
open "http://localhost:$PORT"
