#!/bin/bash
# ═══════════════════════════════════════════════════════════════
# SECUR-EU Platform — Uninstall Script
# ═══════════════════════════════════════════════════════════════
#
# Usage:
#   sudo ./uninstall.sh
#
# By default removes: systemd units, all Docker containers/volumes,
# platform processes, sudoers entry, and the platform directory.
#
# Optional flags:
#   --remove-docker     Also remove Docker Engine and Docker Compose
#   --remove-java       Also remove Temurin JDK
#   --keep-dir          Keep the platform directory (files on disk)
# ═══════════════════════════════════════════════════════════════

set -euo pipefail

INSTALL_DIR="$(cd "$(dirname "$0")" && pwd)"
BACKEND_DIR="$INSTALL_DIR/backend"

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

info()  { echo -e "${GREEN}[INFO]${NC}  $1"; }
warn()  { echo -e "${YELLOW}[WARN]${NC}  $1"; }
step()  { echo -e "\n${GREEN}───${NC} $1"; }

REMOVE_DOCKER=0
REMOVE_JAVA=0
REMOVE_IMAGES=0
KEEP_DIR=0

for arg in "$@"; do
    case "$arg" in
        --remove-docker) REMOVE_DOCKER=1  ;;
        --remove-java)   REMOVE_JAVA=1    ;;
        --remove-images) REMOVE_IMAGES=1  ;;
        --keep-dir)      KEEP_DIR=1       ;;
        *) echo "Unknown option: $arg"; exit 1 ;;
    esac
done

if [ "$EUID" -ne 0 ]; then
    echo -e "${RED}[ERROR]${NC} Please run as root: sudo ./uninstall.sh"
    exit 1
fi

REAL_USER="${SUDO_USER:-$USER}"

# pentest/docker_compose.yaml uses mandatory interpolation
# (${MONGO_PASSWORD:?...}, ${MSF_DB_PASSWORD:?...}), and compose resolves the
# whole project model for every subcommand, `down` included. With these unset it
# aborted before removing anything, and the `|| true` below hid it — so
# `pentest_mongo-data` survived the uninstall and poisoned the next install:
# gen-secrets.sh mints a new MONGO_PASSWORD, but MONGO_INITDB_ROOT_PASSWORD is
# only honoured on an empty data directory, so dashboard login failed forever
# after a reinstall. Read the file directly rather than sourcing
# gen-secrets.sh, which would *create* a secrets file we are about to delete.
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

TEARDOWN_FAILED=()

echo ""
echo "═══════════════════════════════════════════════════════════"
echo "  SECUR-EU Platform Uninstaller"
echo "═══════════════════════════════════════════════════════════"
echo "  Install dir : $INSTALL_DIR"
echo "  User        : $REAL_USER"
echo "  Remove images: $([ $REMOVE_IMAGES -eq 1 ] && echo yes || echo no)"
echo "  Remove Docker: $([ $REMOVE_DOCKER -eq 1 ] && echo yes || echo no)"
echo "  Remove Java  : $([ $REMOVE_JAVA -eq 1 ] && echo yes || echo no)"
echo "  Keep dir     : $([ $KEEP_DIR -eq 1 ] && echo yes || echo no)"
echo "═══════════════════════════════════════════════════════════"
echo ""
read -r -p "This will permanently destroy all platform data. Continue? [y/N] " confirm
[[ "$confirm" =~ ^[Yy]$ ]] || { echo "Aborted."; exit 0; }

# ─────────────────────────────────────────────
# 1. Systemd services and timer
# ─────────────────────────────────────────────
step "Stopping and removing systemd units..."
for unit in secureu-backend secureu-frontend secureu-cleanup.timer secureu-cleanup; do
    systemctl stop "$unit" 2>/dev/null && info "Stopped $unit" || true
    systemctl disable "$unit" 2>/dev/null || true
done
rm -f /etc/systemd/system/secureu-backend.service \
      /etc/systemd/system/secureu-frontend.service \
      /etc/systemd/system/secureu-cleanup.service \
      /etc/systemd/system/secureu-cleanup.timer
systemctl daemon-reload
info "Systemd units removed"

# ─────────────────────────────────────────────
# 2. Running processes
# ─────────────────────────────────────────────
step "Killing platform processes..."
pkill -f "data-traffic-monitoring.*\.jar" 2>/dev/null && info "DTM stopped" || true
pkill -f "anomaly-detection.*\.jar"       2>/dev/null && info "AD stopped"  || true
pkill -f "$BACKEND_DIR/pentest/bin/server" 2>/dev/null && info "Pentest server stopped" || true

# ─────────────────────────────────────────────
# 3. Docker compose stacks (containers + volumes)
# ─────────────────────────────────────────────
step "Tearing down Docker compose stacks..."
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
    if [ -f "$compose_file" ]; then
        name="$(basename "$(dirname "$compose_file")")"
        # No 2>/dev/null and no `|| true`: a teardown step that fails must say
        # so, because what it leaves behind breaks the next install.
        if docker compose -f "$compose_file" down -v --remove-orphans; then
            info "Down: $name"
        else
            warn "FAILED to tear down $name ($compose_file)"
            TEARDOWN_FAILED+=("$name")
        fi
    fi
done

# ─────────────────────────────────────────────
# 4. Infrastructure containers (started via docker run)
# ─────────────────────────────────────────────
step "Removing infrastructure containers..."
for container in kafka-dtm zookeeper-dtm sphinx-postgres metavas-postgres; do
    if docker ps -a --format '{{.Names}}' | grep -q "^${container}\$"; then
        docker stop "$container" >/dev/null 2>&1 || true
        if docker rm -v "$container" >/dev/null; then
            info "Removed $container"
        else
            warn "FAILED to remove $container"
            TEARDOWN_FAILED+=("$container")
        fi
    fi
done

# ─────────────────────────────────────────────
# 4b. Named volumes created outside compose
# ─────────────────────────────────────────────
# `docker rm -v` below only discards ANONYMOUS volumes, so the named volumes
# start.sh creates for the infrastructure containers would otherwise survive an
# uninstall — and a stale sphinx-pgdata is the same class of bug as a stale
# mongo-data: the next install mints a fresh POSTGRES_PASSWORD, Postgres ignores
# it on a non-empty data directory, and DTM/AD can never authenticate.
step "Removing infrastructure volumes..."
for volume in sphinx-pgdata kafka-dtm-data zookeeper-dtm-data zookeeper-dtm-log metavas-pgdata; do
    if docker volume inspect "$volume" >/dev/null 2>&1; then
        if docker volume rm "$volume" >/dev/null; then
            info "Removed volume $volume"
        else
            warn "FAILED to remove volume $volume (is a container still using it?)"
            TEARDOWN_FAILED+=("volume:$volume")
        fi
    fi
done

# ─────────────────────────────────────────────
# 5. Docker images (opt-in)
# ─────────────────────────────────────────────
if [ "$REMOVE_IMAGES" -eq 1 ]; then
    step "Pruning Docker images..."
    docker image prune -a -f 2>/dev/null && info "Docker images pruned" || true
fi

# ─────────────────────────────────────────────
# 6. Sudoers entry
# ─────────────────────────────────────────────
step "Removing sudoers entry..."
if [ -f "/etc/sudoers.d/$REAL_USER" ]; then
    rm -f "/etc/sudoers.d/$REAL_USER"
    info "Removed /etc/sudoers.d/$REAL_USER"
else
    warn "No sudoers entry found for $REAL_USER — skipping"
fi

# ─────────────────────────────────────────────
# 7. Platform directory
# ─────────────────────────────────────────────
if [ "$KEEP_DIR" -eq 0 ]; then
    step "Removing platform directory..."
    # Run from parent so we're not deleting our cwd
    PARENT="$(dirname "$INSTALL_DIR")"
    BASENAME="$(basename "$INSTALL_DIR")"
    cd "$PARENT"
    rm -rf "$BASENAME"
    info "Removed $INSTALL_DIR"
else
    info "Keeping platform directory (--keep-dir)"
fi

# ─────────────────────────────────────────────
# 8. Optional: remove Docker Engine
# ─────────────────────────────────────────────
if [ "$REMOVE_DOCKER" -eq 1 ]; then
    step "Removing Docker Engine..."
    apt-get remove -y docker-ce docker-ce-cli containerd.io docker-compose-plugin 2>/dev/null || true
    rm -f /etc/apt/sources.list.d/docker.list /etc/apt/keyrings/docker.asc
    apt-get autoremove -y 2>/dev/null || true
    info "Docker removed"
fi

# ─────────────────────────────────────────────
# 9. Optional: remove Temurin JDK
# ─────────────────────────────────────────────
if [ "$REMOVE_JAVA" -eq 1 ]; then
    step "Removing Temurin JDK..."
    apt-get remove -y "temurin-*-jdk" 2>/dev/null || true
    rm -f /etc/apt/sources.list.d/adoptium.list /etc/apt/keyrings/adoptium.gpg
    apt-get autoremove -y 2>/dev/null || true
    info "Java removed"
fi

# ─────────────────────────────────────────────
# 10. Verify, then report
# ─────────────────────────────────────────────
# Every release before this one left pentest_mongo-data behind (see above), so
# check for it by name rather than assume.
LEFTOVER=$(docker volume ls -q 2>/dev/null | grep -E '^(pentest_|redflags_|sqs_|seuxdr_|sslchecker_|monitoring_)' || true)
if [ -n "$LEFTOVER" ]; then
    warn "Platform volumes still present after teardown:"
    echo "$LEFTOVER" | sed 's/^/        /'
    warn "A leftover pentest_mongo-data makes the NEXT install's dashboard login fail."
    warn "Remove with: docker volume rm $(echo "$LEFTOVER" | tr '\n' ' ')"
    TEARDOWN_FAILED+=("leftover-volumes")
fi

# Releases before this one gave sphinx-postgres/kafka/zookeeper a fresh
# ANONYMOUS volume on every start, so a long-lived host has one orphan per
# restart. They are not removed automatically because nothing here can tell
# them apart from an unrelated project's dangling volume.
DANGLING=$(docker volume ls -qf dangling=true 2>/dev/null | wc -l)
if [ "${DANGLING:-0}" -gt 0 ]; then
    warn "$DANGLING dangling Docker volume(s) remain (orphaned Postgres data from"
    warn "pre-named-volume releases). Review and reclaim with: docker volume prune"
fi

echo ""
echo "═══════════════════════════════════════════════════════════"
if [ "${#TEARDOWN_FAILED[@]}" -gt 0 ]; then
    echo -e "  ${YELLOW}SECUR-EU Platform uninstalled WITH ERRORS${NC}"
    echo "  Unresolved: ${TEARDOWN_FAILED[*]}"
    echo "═══════════════════════════════════════════════════════════"
    echo ""
    exit 1
fi
echo -e "  ${GREEN}SECUR-EU Platform uninstalled successfully${NC}"
echo "═══════════════════════════════════════════════════════════"
echo ""
