#!/usr/bin/env bash
# Starkey stack wrapper: core compose + every deploy/services/*.yaml
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
FILES=(-f deploy/compose.yaml)
for f in deploy/services/*.yaml; do
  if [ -e "$f" ]; then FILES+=(-f "$f"); fi
done
cmd="${1:-up}"
shift || true
case "$cmd" in
  up)   docker compose "${FILES[@]}" up -d --build "$@" ;;
  down) docker compose "${FILES[@]}" down "$@" ;;
  logs) docker compose "${FILES[@]}" logs -f --tail=200 "$@" ;;
  ps)   docker compose "${FILES[@]}" ps "$@" ;;
  test)
    (cd api && python -m pytest -q -m "not integration")
    (cd ui && npm run build)
    ;;
  *)    docker compose "${FILES[@]}" "$cmd" "$@" ;;
esac
