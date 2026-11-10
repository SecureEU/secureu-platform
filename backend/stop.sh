#!/bin/bash

BACKEND_DIR="$(cd "$(dirname "$0")" && pwd)"
echo "=== SECUR-EU Backend Shutdown ==="

FAILED=()

# ─────────────────────────────────────────────
# Credentials needed only to RESOLVE the compose files
# ─────────────────────────────────────────────
# pentest/docker_compose.yaml uses mandatory interpolation
# (${MONGO_PASSWORD:?...}, ${MSF_DB_PASSWORD:?...}), and compose builds the full
# project model for *every* subcommand — `stop`, `down` and `ps` included. With
# these unset, compose aborted before stopping anything, and the old
# `2>/dev/null` hid the error: `systemctl stop secureu-backend` reported success
# while secureu-mongodb, secureu-mongo-express and pentest-postgres (all
# `restart: always`) stayed up, leaving 27017 bound with live dashboard
# credentials.
#
# We read .secrets.env directly rather than sourcing gen-secrets.sh: that script
# *creates* a secrets file when none exists, which a teardown path must never
# do. The placeholders below only have to satisfy interpolation — compose does
# not use them to stop a container.
if [ -f "$BACKEND_DIR/.secrets.env" ]; then
    set -a
    # shellcheck disable=SC1091
    . "$BACKEND_DIR/.secrets.env"
    set +a
fi
export MONGO_PASSWORD="${MONGO_PASSWORD:-unset-for-teardown}"
export MSF_DB_PASSWORD="${MSF_DB_PASSWORD:-unset-for-teardown}"
export POSTGRES_PASSWORD="${POSTGRES_PASSWORD:-unset-for-teardown}"
export REDFLAGS_POSTGRES_PASSWORD="${REDFLAGS_POSTGRES_PASSWORD:-unset-for-teardown}"
# Same reason: all five Python backends now interpolate ${JWT_SECRET:?...}, so
# without a placeholder compose would abort before stopping or removing any of
# them. A teardown never authenticates anything, so the value is irrelevant.
export JWT_SECRET="${JWT_SECRET:-unset-for-teardown}"

# Stop Java apps
echo "Stopping DTM & AD Java apps..."
pkill -f "data-traffic-monitoring-0.0.1-SNAPSHOT.jar" 2>/dev/null && echo "  DTM stopped" || echo "  DTM not running"
pkill -f "anomaly-detection-0.0.1-SNAPSHOT.jar" 2>/dev/null && echo "  AD stopped" || echo "  AD not running"

# Stop Pentest Go server
echo "Stopping Pentest server..."
sudo pkill -f "bin/server" 2>/dev/null && echo "  Pentest server stopped" || echo "  Pentest server not running"

# Stop Docker compose services.
# NOTE: `compose stop` instead of `compose down` so containers (and any state
# that lives inside the container's filesystem, like Wazuh in seuxdr-manager)
# survive a `systemctl restart secureu-backend`. With `down`, the container
# is removed, /var/ossec is wiped, and the next start triggers a ~10-minute
# Wazuh re-install (which is also flaky). To fully tear down the platform,
# use `docker compose down` directly or the documented uninstall path.
#
# Errors are NOT swallowed: a teardown step that fails has to say so, otherwise
# `systemctl stop` claims success over containers that are still serving.
echo "Stopping Docker services..."
for compose_file in \
    "$BACKEND_DIR/pentest/docker_compose.yaml" \
    "$BACKEND_DIR/sslchecker/docker-compose.yml" \
    "$BACKEND_DIR/vsp/docker-compose.yml" \
    "$BACKEND_DIR/darkweb/docker-compose.yml" \
    "$BACKEND_DIR/redflags/docker-compose.yml" \
    "$BACKEND_DIR/seuxdr/docker-compose.yml" \
    "$BACKEND_DIR/sqs/docker-compose.yml" \
    "$BACKEND_DIR/dtmad/monitoring/docker-compose.yml"
do
    name="$(basename "$(dirname "$compose_file")")"
    if [ ! -f "$compose_file" ]; then
        echo "  SKIP $name (no $compose_file)"
        continue
    fi
    if docker compose -f "$compose_file" stop; then
        echo "  Stopped $name"
    else
        echo "  ERROR: failed to stop $name ($compose_file)" >&2
        FAILED+=("$name")
    fi
done

# Infrastructure containers started via `docker run` (not compose).
#
# `docker stop` only — NOT `docker rm`. These three now keep their data in named
# volumes (sphinx-pgdata, kafka-dtm-data, zookeeper-dtm-data/-log), so removing
# the container would no longer destroy the data, but keeping it lets start.sh's
# `docker start <name>` fast path reuse it instead of recreating from scratch.
# (The previous comment here claimed "their named volumes persist their data
# across restart". There were no named volumes: every `docker run` got a fresh
# ANONYMOUS volume, so the `docker rm` below wiped the sphinx database on every
# single restart and leaked one orphaned Postgres volume each time. That wrong
# comment is why it went unnoticed.)
echo "Stopping infrastructure..."
for container in kafka-dtm zookeeper-dtm sphinx-postgres; do
    if ! docker ps -a --format '{{.Names}}' | grep -q "^${container}\$"; then
        echo "  SKIP $container (not present)"
    elif docker stop "$container" >/dev/null; then
        echo "  Stopped $container"
    else
        echo "  ERROR: failed to stop $container" >&2
        FAILED+=("$container")
    fi
done

# ─────────────────────────────────────────────
# Verify the outcome, not just the return codes
# ─────────────────────────────────────────────
# The exit code is decided by what is still SERVING, not by whether a compose
# command returned non-zero: a stack that was never created also errors, and
# that must not fail `systemctl restart`. A container still up after teardown is
# the actual defect, and it is what `systemctl stop` must not report success for.
STILL_UP=()
UNVERIFIED=()
for compose_file in \
    "$BACKEND_DIR/pentest/docker_compose.yaml" \
    "$BACKEND_DIR/sslchecker/docker-compose.yml" \
    "$BACKEND_DIR/vsp/docker-compose.yml" \
    "$BACKEND_DIR/darkweb/docker-compose.yml" \
    "$BACKEND_DIR/redflags/docker-compose.yml" \
    "$BACKEND_DIR/seuxdr/docker-compose.yml" \
    "$BACKEND_DIR/sqs/docker-compose.yml" \
    "$BACKEND_DIR/dtmad/monitoring/docker-compose.yml"
do
    [ -f "$compose_file" ] || continue
    name="$(basename "$(dirname "$compose_file")")"
    # No 2>/dev/null here either: if `ps` cannot resolve the project model, an
    # empty result would otherwise read as "nothing left running" — the exact
    # false all-clear this check exists to prevent.
    if ! ps_out=$(docker compose -f "$compose_file" ps --status running --format '{{.Name}}'); then
        echo "  ERROR: cannot query $name — unable to confirm it stopped" >&2
        UNVERIFIED+=("$name")
        continue
    fi
    while IFS= read -r running; do
        [ -n "$running" ] && STILL_UP+=("$running")
    done <<< "$ps_out"
done
for container in kafka-dtm zookeeper-dtm sphinx-postgres; do
    docker ps --format '{{.Names}}' | grep -q "^${container}\$" && STILL_UP+=("$container")
done

echo ""
if [ "${#STILL_UP[@]}" -gt 0 ] || [ "${#UNVERIFIED[@]}" -gt 0 ]; then
    [ "${#STILL_UP[@]}" -gt 0 ]    && echo "=== Shutdown INCOMPLETE — still running: ${STILL_UP[*]} ==="
    [ "${#UNVERIFIED[@]}" -gt 0 ]  && echo "=== Shutdown UNVERIFIED for: ${UNVERIFIED[*]} ==="
    [ "${#FAILED[@]}" -gt 0 ]      && echo "    teardown errors reported for: ${FAILED[*]}"
    exit 1
fi
if [ "${#FAILED[@]}" -gt 0 ]; then
    echo "=== All backends stopped (teardown errors on ${FAILED[*]} — nothing left running) ==="
    exit 0
fi
echo "=== All backends stopped ==="
