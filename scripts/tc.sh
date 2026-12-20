#!/usr/bin/env bash
# Trino Console stack wrapper: core compose + every deploy/services/*.yaml
set -euo pipefail
export MSYS_NO_PATHCONV=1
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
FILES=(-f deploy/compose.yaml)
for f in deploy/services/*.yaml; do
  if [ -e "$f" ]; then FILES+=(-f "$f"); fi
done
API="${TC_API_URL:-http://localhost:8700}"
TRINO="${TC_TRINO_URL:-http://localhost:8080}"

lint_services() {
  # reject ../ paths in service files other than ../api and ../ui builds
  local bad
  bad=$(grep -nE '\.\./' deploy/services/*.yaml 2>/dev/null | grep -vE '\.\./(api|ui)(/|[^A-Za-z0-9_./-]|$)' || true)
  if [ -n "$bad" ]; then echo "services lint FAIL: ../ paths not allowed:"; echo "$bad"; return 1; fi
  echo "services lint ok"
}

wait_http() { # url, label, tries
  local i
  for ((i = 0; i < ${3:-60}; i++)); do
    curl -fsS "$1" >/dev/null 2>&1 && return 0
    sleep 2
  done
  echo "timeout waiting for $2 ($1)" >&2
  return 1
}

cmd="${1:-up}"
shift || true
case "$cmd" in
  up)
    profiles=()
    pf=()
    extra=()
    while [ $# -gt 0 ]; do
      case "$1" in
        --profile) profiles+=("$2"); pf+=(--profile "$2"); shift 2 ;;
        *) extra+=("$1"); shift ;;
      esac
    done
    if [ "${#profiles[@]}" -gt 2 ]; then
      echo "WARNING: ${#profiles[@]} optional profiles enabled (${profiles[*]}); more than 2 is heavy on a laptop" >&2
    fi
    lint_services
    # --profile is a global compose flag, so it goes before the subcommand
    docker compose "${pf[@]+"${pf[@]}"}" "${FILES[@]}" up -d --build "${extra[@]+"${extra[@]}"}"
    ;;
  down) docker compose "${FILES[@]}" down "$@" ;;
  logs) docker compose "${FILES[@]}" logs -f --tail=200 "$@" ;;
  ps)   docker compose "${FILES[@]}" ps "$@" ;;
  status)
    docker compose "${FILES[@]}" ps -a --format '{{.Service}}\t{{.State}}\t{{.Health}}' | while IFS=$'\t' read -r svc state health; do
      printf '%-20s %-10s %s\n' "$svc" "$state" "${health:--}"
    done
    ;;
  lint) lint_services ;;
  seed)
    demo=0
    [ "${1:-}" = "--demo" ] && demo=1
    wait_http "$TRINO/v1/info" trino 90
    wait_http "$API/api/v1/health" api 90
    py="${PYTHON:-python}"
    # warehouse before graph (graph views read the raw tables); helpers (common, reset) and demo_config are not seeders
    seeders=(scripts/seed/seed_warehouse.py scripts/seed/seed_graph.py)
    for s in scripts/seed/seed_*.py; do
      case " ${seeders[*]} " in *" $s "*) ;; *) [ -e "$s" ] && seeders+=("$s") ;; esac
    done
    for s in "${seeders[@]}"; do
      [ -e "$s" ] || continue
      echo "== seed: $s"; "$py" "$s"
    done
    if [ "$demo" = 1 ] && [ -f scripts/seed/demo_config.py ]; then
      echo "== seed: demo_config.py"; "$py" scripts/seed/demo_config.py
    fi
    if [ "$demo" = 1 ] && [ -f scripts/seed/demo_workflows.py ]; then
      echo "== seed: demo_workflows.py"; "$py" scripts/seed/demo_workflows.py
    fi
    if [ "$demo" = 1 ] && [ -f scripts/seed/shared_catalog.py ]; then
      echo "== seed: shared_catalog.py"; "$py" scripts/seed/shared_catalog.py
    fi
    if [ "$demo" = 1 ] && [ -f scripts/seed/demo_teams.py ]; then
      echo "== seed: demo_teams.py"; "$py" scripts/seed/demo_teams.py
    fi
    if [ "$demo" = 1 ] && [ -f scripts/seed/demo_denials.py ]; then
      echo "== seed: demo_denials.py"; "$py" scripts/seed/demo_denials.py
    fi
    if [ "$demo" = 1 ] && [ -f scripts/seed/releases.py ]; then
      echo "== seed: releases.py"; "$py" scripts/seed/releases.py
    fi
    if curl -fsS "$API/api/v1/features" 2>/dev/null | grep -q '"lineage"'; then
      curl -fsS -X POST -H "X-Console-User: ${TC_ADMIN_USER:-admin}" "$API/api/v1/lineage/rescan" >/dev/null && echo "lineage rescan triggered" || echo "lineage rescan failed (non-fatal)"
    fi
    ;;
  verify) exec bash scripts/verify.sh "$@" ;;
  sidecar-sync)
    dir="${1:-}"
    case "$dir" in
      pull|push) git subtree "$dir" --prefix=sidecar "${TC_SIDECAR_REMOTE:-../starkey}" main ;;
      *) echo "usage: tc.sh sidecar-sync pull|push (push only by the orchestrator, once per wave)" >&2; exit 2 ;;
    esac
    ;;
  trino) docker compose "${FILES[@]}" exec trino trino "$@" ;;
  psql)  docker compose "${FILES[@]}" exec postgres psql -U console -d console "$@" ;;
  test)
    (cd api && python -m pytest -q -m "not integration")
    (cd ui && npm run build)
    ;;
  *)    docker compose "${FILES[@]}" "$cmd" "$@" ;;
esac
