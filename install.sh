#!/bin/bash
# ClipForge one-command setup for Mac. Paste this one line into Terminal and press Enter:
#   curl -fsSL https://raw.githubusercontent.com/lachiehardyy/clipforge/main/install.sh | bash
# It puts ClipForge in a normal folder (~/ClipForge) where the ClipForge app is allowed to start it,
# keeps your accounts, videos and clips, builds the app, starts it, and opens it in your browser.
# Afterwards you can close Terminal: open ClipForge with Cmd+Space, type ClipForge, Enter.
REPO="${CLIPFORGE_REPO:-lachiehardyy/clipforge}"
DEST="${CLIPFORGE_HOME:-$HOME/ClipForge}"
PORT="${PORT:-8765}"
ZIP_URL="${CLIPFORGE_ZIP:-https://github.com/$REPO/archive/refs/heads/main.zip}"
URL="http://localhost:$PORT"
up() { curl -s -m 2 -o /dev/null "$URL/api/me"; }
fail() { echo; echo "Something went wrong: $*"; echo "Take a screenshot of this Terminal window and send it to Claude."; exit 1; }
TTY=/dev/null; [ -r /dev/tty ] && TTY=/dev/tty

echo
echo "== ClipForge setup =="

# 1. stop a running ClipForge (it would be using the old folder)
if up; then
  echo "Stopping the running ClipForge..."
  curl -s -m 3 -o /dev/null -X POST -H "X-ClipForge: 1" "$URL/api/quit"
  for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16; do up || break; sleep 0.5; done
  if up && command -v lsof >/dev/null 2>&1; then kill $(lsof -ti "tcp:$PORT" -sTCP:LISTEN) 2>/dev/null; sleep 2; fi
fi

# 2. find an existing ClipForge folder to carry your data over from
OLD=""
for d in "$HOME/Downloads/ClipForge" "$HOME/Downloads/clipforge" "$HOME/Documents/ClipForge" "$HOME/Desktop/ClipForge"; do
  if [ "$d" != "$DEST" ] && [ -f "$d/app.py" ] && [ -d "$d/data" ]; then OLD="$d"; break; fi
done
[ -n "$OLD" ] && echo "Found your current ClipForge in: $OLD"

# 3. download the latest ClipForge into ~/ClipForge (your data and settings are never overwritten)
echo "Downloading the latest ClipForge..."
TMP="$(mktemp -d)" || fail "could not make a temporary folder"
curl -fL --progress-bar -o "$TMP/cf.zip" "$ZIP_URL" || fail "could not download ClipForge. Check your internet connection."
unzip -q "$TMP/cf.zip" -d "$TMP/x" || fail "could not unpack the download."
SRC="$(find "$TMP/x" -maxdepth 2 -name app.py -print -quit | xargs -I{} dirname {})"
[ -n "$SRC" ] && [ -f "$SRC/start.command" ] || fail "the download did not look like ClipForge."
mkdir -p "$DEST" || fail "could not create $DEST"
cp -R "$SRC"/. "$DEST"/ || fail "could not copy ClipForge into $DEST"
rm -rf "$TMP"

# 4. carry over your accounts, projects, clips and settings
if [ -n "$OLD" ] && [ ! -e "$DEST/data" ]; then
  echo "Moving your data (accounts, projects, clips)..."
  mv "$OLD/data" "$DEST/data" 2>/dev/null || cp -R "$OLD/data" "$DEST/data" || fail "could not move your data from $OLD"
fi
mkdir -p "$DEST/data"
chmod +x "$DEST"/*.command "$DEST"/*.sh 2>/dev/null

# 5. install Python and the components (a few minutes the first time)
cd "$DEST" || fail "cannot open $DEST"
CLIPFORGE_SETUP_ONLY=1 bash ./start.command < "$TTY" || fail "the components did not install."
[ -x "$DEST/.venv/bin/python" ] || fail "the components did not install."

# 6. build the ClipForge app (for Spotlight / Dock) pointing at this folder
APP="$(bash "$DEST/install_app.sh" "$DEST" "$PORT")"
[ -d "$APP" ] || fail "could not create the ClipForge app."

# 7. start it and open the browser
echo "Starting ClipForge..."
open "$APP" 2>/dev/null
for i in $(seq 1 90); do up && break; sleep 1; done
if ! up; then
  nohup /bin/bash "$DEST/launch.sh" "$PORT" >/dev/null 2>&1 &
  for i in $(seq 1 90); do up && break; sleep 1; done
fi
up || fail "ClipForge did not start. Details: $DEST/data/server.log"

echo
echo "=========================================================="
echo " Done. ClipForge is running and opened in your browser."
echo " You can close this Terminal window now."
echo " Next time: press Cmd+Space, type ClipForge, press Enter."
echo " In Finder, open Home > Applications to drag ClipForge to your Dock."
[ -n "$OLD" ] && echo " (Your old folder $OLD is no longer needed. Delete it once everything looks right.)"
echo "=========================================================="
