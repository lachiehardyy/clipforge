#!/bin/bash
# ClipForge launcher for Mac (and Linux).
# Easiest way: open Terminal, type "bash " and drag this file into the window, then press Enter.
cd "$(dirname "$0")" || exit 1

pause_exit() { echo; read -r -p "Press Enter to close this window"; exit 1; }

# Find a Python between 3.10 and 3.13 that is already on this Mac.
find_py() {
  for p in python3.12 python3.11 python3.13 python3.10 python3; do
    cand="$(command -v "$p" 2>/dev/null)" || continue
    # Apple's /usr/bin/python3 is only a stub until developer tools are installed; running it pops up an install prompt.
    if [ "$(uname)" = "Darwin" ] && [ "$cand" = "/usr/bin/python3" ] && ! xcode-select -p >/dev/null 2>&1; then continue; fi
    if "$p" -c 'import sys; sys.exit(0 if (3,10) <= sys.version_info[:2] < (3,14) else 1)' >/dev/null 2>&1; then
      echo "$p"; return
    fi
  done
}

if [ ! -x .venv/bin/python ]; then
  rm -rf .venv
  PY="$(find_py)"
  if [ -n "$PY" ]; then
    echo "Setting up ClipForge for the first time (a few minutes)..."
    "$PY" -m venv .venv || { echo "Could not create the environment."; pause_exit; }
  else
    echo "Setting up ClipForge for the first time (a few minutes)."
    echo "This Mac has no suitable Python, so a private copy will be downloaded just for ClipForge."
    export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
    if ! command -v uv >/dev/null 2>&1; then
      curl -LsSf https://astral.sh/uv/install.sh | sh || { echo "Could not download the Python helper. Check your internet connection."; pause_exit; }
      export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
    fi
    uv venv --python 3.12 .venv || { echo "Could not set up Python."; pause_exit; }
  fi
fi

if [ ! -f .venv/installed.flag ]; then
  echo "Installing components. Keep this window open..."
  if [ -x .venv/bin/pip ]; then
    .venv/bin/pip install --upgrade pip >/dev/null 2>&1
    .venv/bin/pip install -r requirements.txt || { echo "Install failed. Check your internet connection and run this again."; pause_exit; }
  else
    export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
    uv pip install --python .venv/bin/python -r requirements.txt || { echo "Install failed. Check your internet connection and run this again."; pause_exit; }
  fi
  touch .venv/installed.flag
fi

# One-time: put a normal ClipForge app in ~/Applications so Terminal is never needed again.
if [ "$(uname)" = "Darwin" ] && [ ! -d "$HOME/Applications/ClipForge.app" ]; then
  APP_PATH="$(bash ./install_app.sh "$(pwd)" "${PORT:-8765}")"
  if [ -d "$APP_PATH" ]; then
    echo
    echo "================================================================"
    echo " ClipForge is now installed as an app."
    echo " From now on: press Cmd+Space, type ClipForge, press Enter."
    echo " (A Finder window will show it. Drag it to your Dock if you like.)"
    echo "================================================================"
    echo
    [ -z "$CLIPFORGE_SETUP_ONLY" ] && open -R "$APP_PATH" 2>/dev/null
  fi
fi

[ -n "$CLIPFORGE_SETUP_ONLY" ] && exit 0   # used by install.sh: set up only, don't start here

# apply an update that was downloaded but not finished (nothing is running yet)
mkdir -p data
[ -f ./check_update.sh ] && bash ./check_update.sh "${PORT:-8765}" >> data/update.log 2>&1
exec .venv/bin/python app.py
