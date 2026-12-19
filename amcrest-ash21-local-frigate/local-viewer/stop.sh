#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"

if [ -f "$DIR/server.pid" ]; then
  PID="$(cat "$DIR/server.pid")"
  if kill -0 "$PID" 2>/dev/null; then
    kill "$PID"
    echo "Stopped Amcrest Local Viewer (PID $PID)."
  fi
  rm -f "$DIR/server.pid"
else
  echo "No running server.pid found."
fi
