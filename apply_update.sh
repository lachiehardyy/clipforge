#!/bin/bash
# Applies a ClipForge update zip on top of this folder. Your data/ and .venv/ are never touched.
# Used automatically when ClipForge starts with a zip in the Update folder, or run by hand:
#   bash apply_update.sh /path/to/ClipForge.zip
{
cd "$(dirname "$0")" || exit 1
ZIP="$1"
[ -z "$ZIP" ] && ZIP="$(ls -t Update/*.zip 2>/dev/null | head -1)"
if [ -z "$ZIP" ] || [ ! -f "$ZIP" ]; then echo "No update zip found."; exit 2; fi

TMP="$(mktemp -d)"
unzip -q "$ZIP" -d "$TMP" || { echo "Could not open $ZIP"; exit 1; }
APP_PY="$(find "$TMP" -name app.py -not -path '*/.venv/*' | head -1)"
if [ -z "$APP_PY" ]; then echo "That zip doesn't look like ClipForge."; rm -rf "$TMP"; exit 1; fi
SRC="$(dirname "$APP_PY")"

OLD_REQ="$(cksum < requirements.txt 2>/dev/null)"
(cd "$SRC" && tar cf - --exclude=./data --exclude=./.venv --exclude=./Update .) | tar xf - || { echo "Copy failed."; exit 1; }
NEW_REQ="$(cksum < requirements.txt)"
if [ "$OLD_REQ" != "$NEW_REQ" ]; then
  echo "New components needed; installing..."
  if [ -x .venv/bin/pip ]; then .venv/bin/pip install -r requirements.txt
  elif [ -x .venv/bin/python ]; then PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH" uv pip install --python .venv/bin/python -r requirements.txt
  fi
fi

mkdir -p Update/applied
case "$ZIP" in Update/*) mv "$ZIP" "Update/applied/$(date +%Y%m%d-%H%M%S).zip" ;; esac
rm -rf "$TMP"
# refresh the Mac app so launcher/icon changes take effect
[ "$(uname)" = "Darwin" ] && bash ./install_app.sh "$(pwd)" "${PORT:-8765}" >/dev/null 2>&1
echo "Updated."
exit 0
}
