#!/bin/sh
# One-shot: register the two backends in the gateway (idempotent: POST is an upsert on the name).
set -e
GW=http://gateway:8080
i=0
until curl -fsS "$GW/api/public/backends" >/dev/null 2>&1; do
  i=$((i+1)); [ $i -gt 60 ] && echo "gateway not reachable" && exit 1; sleep 2
done
add() {
  curl -fsS -X POST "$GW/entity?entityType=GATEWAY_BACKEND" -H 'Content-Type: application/json' -d "$1" >/dev/null
  echo "registered $2"
}
add '{"name":"trino","proxyTo":"http://trino:8080","externalUrl":"http://localhost:8090","active":true,"routingGroup":"adhoc"}' trino
add '{"name":"trino-prod","proxyTo":"http://trino-prod:8080","externalUrl":"http://localhost:8090","active":true,"routingGroup":"dashboards"}' trino-prod
