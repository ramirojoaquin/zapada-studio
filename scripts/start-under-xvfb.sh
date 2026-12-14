#!/bin/sh
# Starts the installed Zapada Studio for real (the xcb platform of Qt, a virtual X server) for a few seconds and fails
# on a missing library or Qt platform plugin, or when the app ends by itself. Run inside a container that has the
# package installed and Xvfb (the release workflow does):
#
#   scripts/start-under-xvfb.sh
set -u

LOG=$(mktemp)
Xvfb :99 -screen 0 1280x800x24 >/dev/null 2>&1 &
XVFB=$!
sleep 2
export DISPLAY=:99 QT_QPA_PLATFORM=xcb HOME=$(mktemp -d)
zapada-studio >"$LOG" 2>&1 &
APP=$!
sleep 12
if kill -0 "$APP" 2>/dev/null; then ALIVE=1; else ALIVE=0; fi
kill "$APP" 2>/dev/null
kill "$XVFB" 2>/dev/null
cat "$LOG"
if grep -Eqi 'error while loading shared libraries|cannot open shared object|could not load the Qt platform plugin|no Qt platform plugin|libxcb[^ ]* not found|not found \(required' "$LOG"; then
    echo "start-under-xvfb: a library is missing" >&2
    exit 1
fi
if [ "$ALIVE" != 1 ]; then
    echo "start-under-xvfb: the app ended by itself" >&2
    exit 1
fi
echo "start-under-xvfb: the app ran 12 s under Xvfb"
