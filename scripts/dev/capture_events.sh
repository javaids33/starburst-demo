#!/usr/bin/env bash
# Capture real Trino HTTP-event-listener payloads while the console api is down.
#
# Starts a throwaway python container on the compose network (trino-console_default) with the
# network alias `api`, so Trino's listener (http://api:8700/api/v1/events/trino) posts to
# scripts/dev/event_sink.py, which appends each body to a jsonl file.
#
# Usage: scripts/dev/capture_events.sh start [out.jsonl]   # default ./events.jsonl
#        scripts/dev/capture_events.sh stop
# Do not run while the real api container is up (alias clash). Never touches shared containers.
set -euo pipefail
NAME=console-event-sink
NET=${CONSOLE_NETWORK:-trino-console_default}
winpath() { (cd "$1" && (pwd -W 2>/dev/null || pwd)); }
HERE="$(winpath "$(dirname "$0")")"
case "${1:-start}" in
  start)
    OUT="${2:-events.jsonl}"
    OUTDIR="$(winpath "$(dirname "$OUT")")"
    : > "$OUT"
    MSYS_NO_PATHCONV=1 docker run -d --rm --name "$NAME" --network "$NET" --network-alias api \
      -v "$HERE:/sink:ro" -v "$OUTDIR:/out" -e SINK_FILE="/out/$(basename "$OUT")" \
      python:3.12-slim python /sink/event_sink.py
    echo "sink running; events -> $OUT"
    ;;
  stop)
    docker rm -f "$NAME"
    ;;
esac
