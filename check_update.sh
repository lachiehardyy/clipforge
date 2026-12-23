#!/bin/bash
# Called by the ClipForge app every time it opens. If a newer ClipForge zip is sitting in the Update folder
# (applied silently) or in your Downloads folder (you are asked first), it is applied before ClipForge starts.
{
cd "$(dirname "$0")" || exit 0
PORT="${1:-8765}"; URL="http://localhost:$PORT"
num() { tr -dc '0-9' | cut -c1-12; }
CUR="$(head -1 VERSION 2>/dev/null | num)"; CUR="${CUR:-0}"
DECLINED="$(cat data/declined_version 2>/dev/null | num)"; DECLINED="${DECLINED:-0}"
zipver() { unzip -p "$1" '*/VERSION' 2>/dev/null | head -1 | num; }

BEST=""; BESTV="$CUR"; SRC=""
consider() {
  [ -f "$1" ] || return
  v="$(zipver "$1")"; [ -n "$v" ] || return
  if [ "$v" -gt "$BESTV" ]; then BEST="$1"; BESTV="$v"; SRC="$2"; fi
}
for z in Update/*.zip; do consider "$z" drop; done
# (an update ClipForge installs by itself never asks anything, so it leaves Downloads alone)
[ -n "$CLIPFORGE_AUTO" ] || for z in "$HOME"/Downloads/ClipForge*.zip; do consider "$z" downloads; done
[ -n "$BEST" ] || exit 0

if [ "$SRC" = downloads ]; then
  [ "$BESTV" -gt "$DECLINED" ] || exit 0
  ans="$(osascript -e 'button returned of (display dialog "A newer version of ClipForge was found in your Downloads folder. Update now? Your accounts, videos and clips are not affected." buttons {"Not now","Update"} default button "Update" with title "ClipForge")' 2>/dev/null)"
  if [ "$ans" != "Update" ]; then echo "$BESTV" > data/declined_version; exit 0; fi
fi

# stop the running app so files can be replaced; the launcher starts it again afterwards
if curl -s -m 2 -o /dev/null "$URL/api/me"; then
  curl -s -m 3 -o /dev/null -X POST -H "X-ClipForge: 1" "$URL/api/quit"
  for i in $(seq 1 20); do curl -s -m 1 -o /dev/null "$URL/api/me" || break; sleep 0.5; done
fi
bash ./apply_update.sh "$BEST"
exit 0
}
