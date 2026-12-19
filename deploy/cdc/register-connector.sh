#!/usr/bin/env bash
# Register (create or update) a Debezium connector through the Kafka Connect REST API.
# Usage: register-connector.sh [template.json] [name]   env: CONNECT_URL (default http://localhost:8083)
# Idempotent: PUT /connectors/<name>/config creates or updates.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
TEMPLATE="${1:-$HERE/connector-template.json}"
command -v cygpath >/dev/null 2>&1 && TEMPLATE_PY="$(cygpath -w "$TEMPLATE")" || TEMPLATE_PY="$TEMPLATE"
CONNECT_URL="${CONNECT_URL:-http://localhost:8083}"
command -v python >/dev/null 2>&1 && PY=python || PY=python3
NAME="${2:-$("$PY" -c 'import json,sys;print(json.load(open(sys.argv[1]))["name"])' "$TEMPLATE_PY")}"
CONFIG="$("$PY" -c 'import json,sys;print(json.dumps(json.load(open(sys.argv[1]))["config"]))' "$TEMPLATE_PY")"
for _ in $(seq 1 60); do
  curl -fsS "$CONNECT_URL/connectors" >/dev/null 2>&1 && break
  sleep 2
done
curl -fsS -X PUT -H 'Content-Type: application/json' --data "$CONFIG" "$CONNECT_URL/connectors/$NAME/config"
echo
echo "registered connector $NAME at $CONNECT_URL"
