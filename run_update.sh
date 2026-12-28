#!/bin/bash
# Started (detached) by the app when an update is installed, by itself or with "Update now": applies the downloaded
# update, then starts ClipForge again. If the new version doesn't start, the old one is put back.
{
cd "$(dirname "$0")" || exit 1
PORT="${1:-8765}"; URL="http://localhost:$PORT"
WAIT="${START_WAIT:-600}"        # seconds a start may take (a big update of the database can take minutes)
BACKUP=Update/previous.tar
mkdir -p data Update
log() { echo "$(date '+%Y-%m-%d %H:%M:%S') $*" >> data/update.log; }
# ClipForge keeps a Mac on its charger awake, but it is closed during an update: this does it until the update is done
command -v caffeinate >/dev/null 2>&1 && { caffeinate -i -s -w $$ >/dev/null 2>&1 & }
answers() { curl -s -m 3 -o /dev/null "$URL/api/me"; }

start() {
  NO_BROWSER=1 PORT="$PORT" nohup ./.venv/bin/python app.py >> data/server.log 2>&1 &
  PID=$!
}
# 0 = ClipForge is running, 1 = it stopped or never answered
started() {
  local spent=0 last=$SECONDS step
  while [ $spent -lt $WAIT ]; do
    step=$((SECONDS - last)); last=$SECONDS
    [ $step -gt 5 ] && step=5           # the Mac slept in between: that time doesn't count
    spent=$((spent + step))
    answers && return 0
    if ! kill -0 "$PID" 2>/dev/null; then answers; return $?; fi
    sleep 1
  done
  answers; [ $? -ne 7 ] && return 0       # it holds the port and is only slow to answer
  kill "$PID" 2>/dev/null; sleep 2; kill -9 "$PID" 2>/dev/null
  return 1
}

sleep 0.5
OLD="$(head -1 VERSION 2>/dev/null)"
rm -f "$BACKUP"
tar cf "$BACKUP" --exclude=./data --exclude=./.venv --exclude=./Update --exclude=./.git --exclude=./frontend/node_modules . \
  2>> data/update.log || rm -f "$BACKUP"
bash ./check_update.sh "$PORT" >> data/update.log 2>&1
NEW="$(head -1 VERSION 2>/dev/null)"
start
if started; then
  [ "$OLD" = "$NEW" ] || log "Now running version $NEW (was $OLD)."
elif [ -f "$BACKUP" ]; then
  log "Version $NEW did not start. Putting version $OLD back."
  tar xf "$BACKUP" >> data/update.log 2>&1
  [ "$OLD" = "$NEW" ] || echo "$NEW" > data/bad_version
  mkdir -p Update/applied; mv Update/*.zip Update/applied/ 2>/dev/null
  start
fi
exit 0
}
