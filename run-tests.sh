#!/bin/bash
# Run every test suite in the repo and report honestly which ones pass.
#
# Deliberately NOT `set -e`: the point is to run all of them and summarise, not
# to stop at the first failure. The exit code is non-zero if any REQUIRED suite
# fails; suites known to need infrastructure are reported separately so a green
# run means something.
#
#   ./run-tests.sh            # everything that can run without the platform up
#   ./run-tests.sh --all      # also the suites needing Postgres/HBase/OpenSearch

ROOT="$(cd "$(dirname "$0")" && pwd)"
RUN_ALL=0
[ "$1" = "--all" ] && RUN_ALL=1

pass=(); fail=(); skip=()

run() {              # run <name> <dir> <command...>
  local name="$1" dir="$2"; shift 2
  printf '\n=== %s ===\n' "$name"
  if [ ! -d "$ROOT/$dir" ]; then
    skip+=("$name (no $dir)"); echo "  skipped: $dir not present"; return
  fi
  if ( cd "$ROOT/$dir" && "$@" ); then
    pass+=("$name")
  else
    fail+=("$name")
  fi
}

# --- Go -------------------------------------------------------------------
run "pentest (go)" "backend/pentest" bash -c 'go build ./... && go vet ./... && go test ./...'
run "seuxdr manager (go)" "backend/seuxdr/manager" bash -c 'go build ./... && go test -p 1 ./...'

# --- Python ---------------------------------------------------------------
# Each service keeps its own tests/ and requirements-dev.txt; conftest.py does
# the sys.path insert, so these run from the service directory with no
# pytest.ini and no installed package.
run "sslchecker (pytest)" "backend/sslchecker" python3 -m pytest tests/ -q
run "vsp (pytest)"        "backend/vsp"        python3 -m pytest -q
run "sqs (pytest)"        "backend/sqs"        python3 -m pytest tests/ -q
run "redflags (pytest)"   "backend/redflags/api" python3 -m pytest tests/ -q
run "darkweb (pytest)"    "backend/darkweb"    python3 -m pytest tests/ -q

# --- Java -----------------------------------------------------------------
# sphinx-common MUST be installed first. Without it both modules compile against
# whatever jar is already in ~/.m2 and silently test the OLD behaviour - which is
# exactly how a change to FormatHelper once "passed" 18 tests without being
# compiled in. Requires JDK 17 (Spark fails on 21) and SPARK_LOCAL_IP.
export SPARK_LOCAL_IP="${SPARK_LOCAL_IP:-127.0.0.1}"
run "sphinx-common (install)" "backend/dtmad/sphinx-common" mvn -q install -DskipTests
run "data-traffic-monitoring" "backend/dtmad/data-traffic-monitoring" mvn -q test

# anomaly-detection loads a full Spring context: 13 of its 18 tests error out in
# Liquibase without Postgres on :8432 and HBase. That is pre-existing, not a
# regression - but it means the module cannot pass here, so it is not counted as
# required unless --all was asked for.
if [ "$RUN_ALL" = "1" ]; then
  run "anomaly-detection" "backend/dtmad/anomaly-detection" mvn -q test
else
  skip+=("anomaly-detection (needs Postgres:8432 + HBase; use --all)")
fi

# --- Frontend --------------------------------------------------------------
# test:unit is node:test with no browser. test:e2e:hermetic stubs every backend
# route and seeds its own auth, so neither needs the platform running;
# playwright.config.js starts `next dev` itself.
run "frontend (unit)" "frontend" npm run --silent test:unit
run "frontend (e2e hermetic)" "frontend" npm run --silent test:e2e:hermetic
if [ "$RUN_ALL" = "1" ]; then
  # These assert against live backends and need the platform up.
  run "frontend (e2e full)" "frontend" npm run --silent test:e2e
else
  skip+=("frontend e2e full (needs the platform running; use --all)")
fi

# --- Summary ---------------------------------------------------------------
printf '\n========================================\n'
printf 'PASSED  (%d)\n' "${#pass[@]}";  for s in "${pass[@]}"; do printf '  + %s\n' "$s"; done
if [ "${#skip[@]}" -gt 0 ]; then
  printf 'SKIPPED (%d)\n' "${#skip[@]}"; for s in "${skip[@]}"; do printf '  - %s\n' "$s"; done
fi
if [ "${#fail[@]}" -gt 0 ]; then
  printf 'FAILED  (%d)\n' "${#fail[@]}"; for s in "${fail[@]}"; do printf '  ! %s\n' "$s"; done
  printf '========================================\n'
  exit 1
fi
printf '========================================\n'
exit 0
