#!/bin/bash
# Started (in the background) by the ClipForge app. Starts ClipForge if it isn't running, then opens it in the browser.
# The logic lives here, not in the app, so it can be fixed by an in-app update.
mkdir -p "$HOME/Library/Logs" 2>/dev/null
exec >> "$HOME/Library/Logs/ClipForge-launcher.log" 2>&1
echo "--- $(date) launching"
APPDIR="$(cd "$(dirname "$0")" && pwd)"
PORT="${1:-8765}"
URL="http://localhost:$PORT"
# 0 = answering, 1 = something holds the port but is busy (still starting, or working hard), 2 = nothing there
state() {
  curl -s -m 3 -o /dev/null "$URL/api/me"; rc=$?
  if [ $rc -eq 0 ]; then return 0; fi
  if [ $rc -eq 7 ]; then return 2; fi   # connection refused: not running
  return 1
}
up() { state; }
# wait up to $1 seconds for ClipForge to answer
wait_up() { local end=$((SECONDS + $1)); while [ $SECONDS -lt $end ]; do up && return 0; sleep 1; done; return 1; }

state; st=$?
if [ $st -eq 0 ]; then open "$URL"; exit 0; fi
if [ $st -eq 1 ]; then
  # already running but busy (e.g. just updated and still starting): never start a second copy, just wait for it
  echo "already running but busy; waiting"
  wait_up 180
  open "$URL"
  exit 0
fi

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
if wait_up 180; then
  open "$URL"
else
  state; st=$?
  if [ $st -eq 1 ]; then
    # it is running, just slow to answer: open the page anyway, it loads as soon as ClipForge is ready
    open "$URL"
  else
    osascript -e 'display dialog "ClipForge did not start. Details are in the ClipForge folder, data/server.log." buttons {"OK"} with icon caution' >/dev/null 2>&1
  fi
fi
