#!/usr/bin/env bash
# Trino Console verify: one command for the orchestrator. Usage: scripts/verify.sh [--integration] [--acceptance] [--json] [--skip-ui] [--skip-api]
# --acceptance (opt-in) adds step 8: the live wishlist acceptance suite (api/tests_acceptance, marker 'acceptance').
# Exit non-zero on any failure. Set VERIFY_STEPS="1 2 6" to run only some steps.
set -e
export MSYS_NO_PATHCONV=1
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
API="${TC_API_URL:-http://localhost:8700}"
TRINO_CONTAINER="${TC_TRINO_CONTAINER:-trino-console-trino-1}"
PY="${PYTHON:-python}"
[ -x api/.venv/Scripts/python.exe ] && PY="api/.venv/Scripts/python.exe"
[ -x api/.venv/bin/python ] && PY="api/.venv/bin/python"
INTEGRATION=0; ACCEPTANCE=0; JSON=0
for a in "$@"; do
  case "$a" in
    --integration) INTEGRATION=1 ;;
    --acceptance) ACCEPTANCE=1 ;;
    --json) JSON=1 ;;
  esac
done
STEPS=" ${VERIFY_STEPS:-1 2 3 4 5 6 7 8} "
RESULTS=()
FAILED=0

record() { # name status detail
  RESULTS+=("$1|$2|$3")
  [ "$2" = FAIL ] && FAILED=$((FAILED + 1))
  [ "$JSON" = 1 ] || echo "$2 $1${3:+  ($3)}"
}
want() { case "$STEPS" in *" $1 "*) return 0 ;; *) return 1 ;; esac; }
step() { # name, command...  (runs in subshell, output captured)
  local name="$1"; shift
  local out
  if out=$("$@" 2>&1); then record "$name" PASS ""; else record "$name" FAIL "$(printf '%s' "$out" | tail -n 5 | tr '\n' ' ' | cut -c1-300)"; fi
}

s1() { # core services healthy
  local bad
  bad=$(docker compose -f deploy/compose.yaml ps --format '{{.Service}} {{.State}} {{.Health}}' | grep -v '^minio-init\|^trino-init' | grep -vE ' running healthy$|^[a-z-]+ running $' || true)
  [ -z "$bad" ] || { echo "$bad"; return 1; }
  docker compose -f deploy/compose.yaml ps --format '{{.Service}}' | grep -q '^trino$'
}
s2() {
  curl -fsS "$API/api/v1/health" >/dev/null
  curl -fsS "$API/api/v1/features" | "$PY" -c '
import json,sys
d=json.load(sys.stdin)
items=d["items"] if isinstance(d,dict) else d
bad=[f.get("id") for f in items if f.get("status") in ("failed","error") or f.get("failed")]
sys.exit("failed features: %s" % bad if bad else 0)'
}
s3() {
  (cd api && "${PY_ABS}" -m ruff check . && "${PY_ABS}" -m pytest -q -m "not integration")
}
s4() {
  cd ui
  [ -d node_modules ] || npm ci
  npm run typecheck && npm run lint && npm test --if-present && npm run build
}
s5() {
  docker exec "$TRINO_CONTAINER" trino --user console-health --source console-healthcheck --execute "SELECT 1" | grep -q 1
}
s6() { "$PY" - "$(cd "$ROOT" && (pwd -W 2>/dev/null || pwd))" <<'PYEOF'
#!/usr/bin/env python3
"""Contract lint (verify.sh step 6). Static checks over api/ and ui/ feature dirs."""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
API_FEATURES = ROOT / "api" / "console_api" / "features"
UI_FEATURES = ROOT / "ui" / "src" / "features"
API_CORE_DOC = ROOT / "docs" / "features" / "api_core.md"

errors: list[str] = []


def err(msg: str) -> None:
    errors.append(msg)


def feature_dirs(base: Path) -> list[Path]:
    if not base.is_dir():
        return []
    return sorted(p for p in base.iterdir() if p.is_dir() and not p.name.startswith(("_", ".")))


def registry_index() -> str:
    if not API_CORE_DOC.is_file():
        return ""
    text = API_CORE_DOC.read_text(encoding="utf-8")
    m = re.search(r"Registry index(.*?)(?=\n#{1,3} |\Z)", text, re.S | re.I)
    return m.group(1) if m else text


def check_api() -> None:
    index = registry_index()
    for d in feature_dirs(API_FEATURES):
        fid = d.name
        init = d / "__init__.py"
        if not init.is_file() or not re.search(r"\bFEATURE\b", init.read_text(encoding="utf-8")):
            err(f"api/{fid}: __init__.py must define FEATURE")
            continue
        init_txt = init.read_text(encoding="utf-8")
        if not (d / "tests").is_dir():
            err(f"api/{fid}: missing tests/")
        elif not list((d / "tests").glob("test_*.py")):
            err(f"api/{fid}: tests/ has no test_*.py")
        if not re.search(r"router\s*=\s*None", init_txt) and not (d / "router.py").is_file():
            err(f"api/{fid}: missing router.py (FEATURE.router is not None)")
        mig = d / "migrations"
        if mig.is_dir():
            for sql in sorted(mig.glob("*.sql")):
                for m in re.finditer(
                    r"create\s+(?:or\s+replace\s+)?(?:table|view|materialized\s+view)\s+(?:if\s+not\s+exists\s+)?([\w.\"]+)",
                    sql.read_text(encoding="utf-8"),
                    re.I,
                ):
                    name = m.group(1).replace('"', "").lower()
                    if name.startswith("console_public."):
                        continue
                    # trino_rg: fixed schema owned by Trino's DB resource-group manager (resource_groups spec)
                    if fid == "resource_groups" and name.startswith("trino_rg."):
                        continue
                    name = name.split(".")[-1]
                    if not (name == fid or name.startswith(fid + "_")):
                        err(f"api/{fid}: {sql.name}: '{name}' must start with '{fid}_' or live in console_public")
        for py in d.rglob("*.py"):
            if "tests" in py.parts:
                continue
            for m in re.finditer(r"registry\.register\(\s*[\"']([\w.:-]+)[\"']", py.read_text(encoding="utf-8")):
                if index and m.group(1) not in index:
                    err(f"api/{fid}: registry name '{m.group(1)}' not in api_core.md Registry index")
        if re.search(r"[\"']Admin[\"']", init_txt):
            rtxt = (d / "router.py").read_text(encoding="utf-8") if (d / "router.py").is_file() else ""
            if "require_admin" not in rtxt:
                err(f"api/{fid}: admin feature must import require_admin")


def check_ui() -> None:
    for d in feature_dirs(UI_FEATURES):
        if not (d / "index.tsx").is_file():
            err(f"ui/{d.name}: missing index.tsx")


def main() -> int:
    check_api()
    check_ui()
    for e in errors:
        print("FAIL", e)
    if not errors:
        print("contract lint ok")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
PYEOF
}
s7() {
  "$PY" scripts/smoke.py && (cd api && "${PY_ABS}" -m pytest -q -m integration)
}
s8() { # live wishlist acceptance suite; evidence dir: CONSOLE_ACCEPTANCE_EVIDENCE_DIR (see tests_acceptance/conftest.py)
  (cd api && "${PY_ABS}" -m pytest -q -m acceptance tests_acceptance)
}
PY_ABS="$(cd "$(dirname "$PY")" 2>/dev/null && pwd)/$(basename "$PY")"
case "$PY" in */*) ;; *) PY_ABS="$PY" ;; esac
[ "$PY_ABS" = "$PY" ] || PY_ABS="$ROOT/$PY"

want 1 && step "1 compose core healthy" s1
want 2 && step "2 api health + features" s2
want 3 && step "3 api ruff + pytest" s3
want 4 && step "4 ui typecheck/lint/test/build" s4
want 5 && step "5 trino select 1" s5
want 6 && step "6 contract lint" s6
if want 7 && [ "$INTEGRATION" = 1 ]; then step "7 integration" s7; fi
if want 8 && [ "$ACCEPTANCE" = 1 ]; then step "8 acceptance" s8; fi

if [ "$JSON" = 1 ]; then
  printf '%s\n' "${RESULTS[@]}" | "$PY" -c '
import json,sys
r=[l.rstrip("\n").split("|",2) for l in sys.stdin if l.strip()]
out=[{"step":a,"status":b,"detail":c} for a,b,c in r]
print(json.dumps({"ok":all(x["status"]=="PASS" for x in out),"steps":out}))'
fi
[ "$FAILED" = 0 ]
