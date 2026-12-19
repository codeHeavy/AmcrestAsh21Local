#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"

if [ -f "$DIR/server.pid" ] && kill -0 "$(cat "$DIR/server.pid")" 2>/dev/null; then
  echo "Amcrest Local Viewer is already running (PID $(cat "$DIR/server.pid"))."
  echo "Open: http://localhost:8090"
  exit 0
fi

nohup python3 "$DIR/server.py" --host 127.0.0.1 --port 8090 > "$DIR/server.log" 2>&1 &
echo $! > "$DIR/server.pid"
sleep 1
echo "Started Amcrest Local Viewer (PID $(cat "$DIR/server.pid"))"
echo "Open in browser: http://localhost:8090"
