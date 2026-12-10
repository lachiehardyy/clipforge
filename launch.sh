#!/bin/bash
# Started (in the background) by the ClipForge app. Starts ClipForge if it isn't running, then opens it in the browser.
# The logic lives here, not in the app, so it can be fixed by an in-app update.
mkdir -p "$HOME/Library/Logs" 2>/dev/null
exec >> "$HOME/Library/Logs/ClipForge-launcher.log" 2>&1
echo "--- $(date) launching"
APPDIR="$(cd "$(dirname "$0")" && pwd)"
PORT="${1:-8765}"
URL="http://localhost:$PORT"
up() { curl -s -m 2 -o /dev/null "$URL/api/me"; }

if up; then open "$URL"; exit 0; fi

# an update that was downloaded but not applied yet (e.g. the last update was interrupted): apply it first,
# while nothing is running, so it can never stop a server that has just started
mkdir -p "$APPDIR/data" 2>/dev/null
[ -f "$APPDIR/check_update.sh" ] && bash "$APPDIR/check_update.sh" "$PORT" >> "$APPDIR/data/update.log" 2>&1

if [ ! -x "$APPDIR/.venv/bin/python" ]; then
  osascript -e 'display dialog "ClipForge cannot find its folder. If you moved it, open Terminal and run start.command from the new location once." buttons {"OK"} with icon caution' >/dev/null 2>&1
  exit 1
fi
mkdir -p "$APPDIR/data"
cd "$APPDIR" || exit 1
NO_BROWSER=1 PORT="$PORT" nohup "$APPDIR/.venv/bin/python" app.py >> data/server.log 2>&1 &
disown 2>/dev/null
for i in $(seq 1 120); do up && break; sleep 0.5; done
if up; then
  open "$URL"
else
  osascript -e 'display dialog "ClipForge did not start. Details are in the ClipForge folder, data/server.log." buttons {"OK"} with icon caution' >/dev/null 2>&1
fi
