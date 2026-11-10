#!/bin/bash
# NOTE: deliberately no `set -e`. Every numbered step below runs through
# run_step(), which gives each step its own errexit scope (see "Step framework")
# so one failing service cannot abort the remaining nine.

BACKEND_DIR="$(cd "$(dirname "$0")" && pwd)"
PENTEST_SERVER="$BACKEND_DIR/pentest/bin/server"

# The pentest Go server needs root (raw sockets for nmap/metasploit). install.sh
# grants a single-command NOPASSWD rule for exactly that binary, so probe for
# that rule rather than for blanket passwordless sudo.
if ! sudo -n -l "$PENTEST_SERVER" >/dev/null 2>&1; then
  echo "Error: no passwordless sudo rule for $PENTEST_SERVER."
  echo "       Re-run install.sh, or add to /etc/sudoers.d/$(id -un):"
  echo "         $(id -un) ALL=(root) NOPASSWD: SETENV: $PENTEST_SERVER"
  exit 1
fi

# Per-deployment credentials (DNV VULN-18127-04-002). Creates backend/.secrets.env
# on first run and exports POSTGRES_PASSWORD / REDFLAGS_POSTGRES_PASSWORD /
# MONGO_PASSWORD / MSF_DB_PASSWORD / JWT_SECRET.
# shellcheck source=gen-secrets.sh
. "$BACKEND_DIR/gen-secrets.sh"

# Fail here rather than let ten services come up with no authentication. Every
# backend refuses to start without JWT_SECRET (AUTH-CONTRACT.md), and each
# docker-compose.yml interpolates it mandatorily, so an empty value would stop
# them one by one with a less obvious message.
if [ -z "${JWT_SECRET:-}" ]; then
    echo "Error: JWT_SECRET is empty after sourcing gen-secrets.sh."
    echo "       Check $BACKEND_DIR/.secrets.env — every backend refuses to start without it."
    exit 1
fi

# The browser origin the backends accept over CORS. They used to send
# Access-Control-Allow-Origin: * alongside credentials, which is reachable from
# any page the operator happens to have open. A container cannot work out which
# address users reach the dashboard on, so it is derived here and passed through
# each compose file. SERVER_IP is install.sh's override for multi-NIC hosts.
if [ -z "${DASHBOARD_ORIGIN:-}" ]; then
    _dash_ip="${SERVER_IP:-$(hostname -I | awk '{print $1}')}"
    DASHBOARD_ORIGIN="http://${_dash_ip}:3000,http://localhost:3000"
    unset _dash_ip
fi
export DASHBOARD_ORIGIN

echo "=== SECUR-EU Backend Startup ==="
echo "Backend dir: $BACKEND_DIR"
echo ""

# ─────────────────────────────────────────────
# Step framework
# ─────────────────────────────────────────────
# This file used to run under a bare `set -e`, so the first non-zero exit from
# any step aborted the whole script. Step 9 was the worst case: SEUXDR's
# startup.sh downloads wazuh-install.sh from packages.wazuh.com, so on a host
# without outbound internet it exits non-zero, step 10 never ran, and DTM and AD
# never started — with no message saying why.
#
# Each step now runs in a subshell that has its own `set -e`: a failure inside a
# step still stops that step at the first error, but it is recorded and reported
# instead of ending the script. The final summary lists what came up, what did
# not, and exits non-zero only if an *essential* step failed.
STEP_OK=()
STEP_FAILED=()
ESSENTIAL_FAILED=0

# Steps run in subshells, so an array appended to inside one would be discarded.
# Warnings are collected in a file instead, and replayed in the final summary.
WARN_FILE="$(mktemp -t secureu-start-warnings.XXXXXX)"
trap 'rm -f "$WARN_FILE"' EXIT
warn() { echo "  WARN: $*"; printf '%s\n' "$*" >> "$WARN_FILE"; }

# mint_admin_token <secret> — a two-minute HS256 admin token for the one place
# the deployment has to call its own API: seeding the default org and group in
# step 9. Same algorithm, same claims and the same per-deployment JWT_SECRET as
# the token frontend/lib/jwt.js mints, so it is the scheme in AUTH-CONTRACT.md
# and not a back door beside it. Nothing persists it.
mint_admin_token() {
  local secret="$1" now exp header payload unsigned signature
  [ -n "$secret" ] || return 1
  now=$(date -u +%s)
  exp=$((now + 120))
  # base64url, unpadded, as JWT requires.
  b64url() { openssl base64 -A | tr '+/' '-_' | tr -d '='; }
  header=$(printf '%s' '{"alg":"HS256","typ":"JWT"}' | b64url)
  payload=$(printf '{"sub":"backend/start.sh","email":"bootstrap@secureu.local","role":"admin","iat":%d,"exp":%d}' "$now" "$exp" | b64url)
  unsigned="${header}.${payload}"
  signature=$(printf '%s' "$unsigned" | openssl dgst -binary -sha256 -hmac "$secret" | b64url)
  printf '%s.%s' "$unsigned" "$signature"
}

# run_step <label> <essential|optional> <function> [args...]
#
# IMPORTANT: always call this as a plain statement. Writing `if run_step ...` or
# `run_step ... || x` puts the call in a condition context, and bash then
# disables errexit *inside* the subshell too — silently defeating the whole
# point of this wrapper.
run_step() {
  local label="$1" kind="$2"; shift 2
  local rc
  # The subshell MUST be a plain statement and $? read on the next line.
  # Writing `( set -e; "$@" ) || rc=$?` puts the subshell in an `||` list, and
  # bash then suppresses errexit *inside* it — the explicit `set -e` does not
  # win that argument. Verified: with the `||` form a failing command mid-step
  # was ignored and the step reported success.
  ( set -e; "$@" )
  rc=$?
  if [ "$rc" -eq 0 ]; then
    STEP_OK+=("$label")
  else
    STEP_FAILED+=("$label (exit $rc, $kind)")
    if [ "$kind" = "essential" ]; then
      ESSENTIAL_FAILED=1
      echo "  ERROR: $label failed (exit $rc) — ESSENTIAL" >&2
    else
      echo "  ERROR: $label failed (exit $rc) — continuing with the remaining steps" >&2
    fi
  fi
  return 0
}

# Wait for a TCP listener. The infrastructure containers run with --network
# host, so their ports are the host's; bash's /dev/tcp needs no tooling inside
# the container (the confluent images ship neither nc nor a whitelisted
# zookeeper 4lw command).
wait_for_port() {
  local host="$1" port="$2" tries="${3:-30}" i
  for i in $(seq 1 "$tries"); do
    if (exec 3<>"/dev/tcp/$host/$port") >/dev/null 2>&1; then
      return 0
    fi
    sleep 1
  done
  return 1
}

# `docker compose up -d` intermittently loses a container it is in the middle of
# creating when several stacks come up at once:
#   Error response from daemon: No such container: <id>
# Reproduced on the test VM, where it left redflags-api and redflags-detector
# down; a second `up -d` completes the stack. The previous code hid this class
# of error with a blanket `|| true`, so the service stayed dead with no signal.
# Retry once, then let the step fail loudly.
compose_up() {
  local file="$1"
  if docker compose -f "$file" up -d; then
    return 0
  fi
  echo "  WARN: 'compose up -d' failed for $file — retrying once in 5s" >&2
  sleep 5
  docker compose -f "$file" up -d
}

# Containers created before this script used named volumes still keep their data
# in an anonymous volume, which `docker rm` discards. Recreating them here would
# silently destroy that data, so warn with the exact migration command instead.
check_named_volume() {
  local container="$1" expected="$2" mountpoint="$3" actual
  docker ps -a --format '{{.Names}}' | grep -q "^${container}\$" || return 0
  actual=$(docker inspect "$container" \
    --format "{{range .Mounts}}{{if eq .Destination \"$mountpoint\"}}{{.Name}}{{end}}{{end}}" 2>/dev/null)
  [ "$actual" = "$expected" ] && return 0
  warn "$container keeps $mountpoint in '${actual:-container filesystem}', not the named volume '$expected' — that data is lost on container recreate. Migrate once:"
  echo "        docker stop $container"
  # $actual is empty when the data lives in the container filesystem rather than
  # in any volume — then there is nothing to copy across.
  if [ -n "$actual" ]; then
    echo "        docker run --rm -v $actual:/from -v $expected:/to alpine sh -c 'cp -a /from/. /to/'"
  fi
  echo "        docker rm $container     # start.sh then recreates it on '$expected'"
}

# Shared docker-run options for the non-compose infrastructure containers.
# --log-opt: compose's `logging:` blocks do not cover `docker run`, and without
# these /var/lib/docker/containers/*/*-json.log grows without bound.
DOCKER_LOG_OPTS=(--log-driver json-file --log-opt max-size=20m --log-opt max-file=5)

# ─────────────────────────────────────────────
# 1. Infrastructure (Kafka, Zookeeper, Postgres)
# ─────────────────────────────────────────────
step_infrastructure() {
  echo "[1/10] Starting infrastructure..."

  # Named volumes, not the anonymous ones Docker creates from the images'
  # declared VOLUMEs. cp-zookeeper declares /var/lib/zookeeper/{data,log},
  # cp-kafka /var/lib/kafka/data and postgres /var/lib/postgresql/data. Without
  # an explicit -v, every `docker run` got a *fresh* anonymous volume, so
  # stop.sh's `docker rm` meant the sphinx database was recreated empty on each
  # restart — DTM re-ran Liquibase against a blank schema (which looks like a
  # clean start) and every DTM instance, port catalogue entry, process filter,
  # AD threshold and Grafana config was gone. It also leaked one orphaned
  # Postgres data volume per restart.
  check_named_volume zookeeper-dtm  zookeeper-dtm-data /var/lib/zookeeper/data
  check_named_volume kafka-dtm      kafka-dtm-data     /var/lib/kafka/data
  check_named_volume sphinx-postgres sphinx-pgdata     /var/lib/postgresql/data
  if grep -q 'kafka-dtm\|zookeeper-dtm' "$WARN_FILE" 2>/dev/null; then
    warn "kafka-dtm and zookeeper-dtm must be migrated TOGETHER: Kafka's data dir records the cluster ID Zookeeper issued it, so a fresh Zookeeper volume beside a copied Kafka one crash-loops with \"Cluster ID doesn't match\". Either copy both volumes or 'docker rm' both and let them form a new cluster (the DTM feed is a live pipeline, not a store)."
  fi

  # Zookeeper (needed by Kafka)
  if ! docker ps --format '{{.Names}}' | grep -q '^zookeeper-dtm$'; then
    docker start zookeeper-dtm 2>/dev/null || \
    docker run -d --name zookeeper-dtm \
      --restart unless-stopped \
      --network host \
      "${DOCKER_LOG_OPTS[@]}" \
      -v zookeeper-dtm-data:/var/lib/zookeeper/data \
      -v zookeeper-dtm-log:/var/lib/zookeeper/log \
      -e ZOOKEEPER_CLIENT_PORT=2181 \
      -e ZOOKEEPER_TICK_TIME=2000 \
      confluentinc/cp-zookeeper:7.5.5
    echo "  Zookeeper started"
  else
    echo "  Zookeeper already running"
  fi

  # Readiness gate, not a flat `sleep 3`. Kafka is configured with
  # KAFKA_ZOOKEEPER_CONNECT=localhost:2181 and dies immediately if Zookeeper is
  # not accepting connections yet; it only ever recovered because
  # `--restart unless-stopped` retried the crash loop until Zookeeper caught up.
  if wait_for_port 127.0.0.1 2181 30; then
    echo "  Zookeeper is accepting connections on 2181"
  else
    warn "Zookeeper did not open port 2181 within 30s — Kafka will crash-loop until it does"
  fi

  # Kafka (needed by DTM pipeline and SQS logstash)
  if ! docker ps --format '{{.Names}}' | grep -q '^kafka-dtm$'; then
    docker start kafka-dtm 2>/dev/null || \
    docker run -d --name kafka-dtm \
      --restart unless-stopped \
      --network host \
      "${DOCKER_LOG_OPTS[@]}" \
      --memory 2g \
      -v kafka-dtm-data:/var/lib/kafka/data \
      -e KAFKA_BROKER_ID=1 \
      -e KAFKA_ZOOKEEPER_CONNECT=localhost:2181 \
      -e KAFKA_ADVERTISED_LISTENERS=PLAINTEXT://localhost:9092 \
      -e KAFKA_OFFSETS_TOPIC_REPLICATION_FACTOR=1 \
      confluentinc/cp-kafka:7.5.5
    echo "  Kafka started"
  else
    echo "  Kafka already running"
  fi

  # Both Logstash pipelines publish to localhost:9092, so a broker that never
  # came up silently drops the whole DTM feed. Report it rather than assume.
  # Non-fatal: the dashboard and the DTM/AD apps still work without the feed,
  # and `--restart unless-stopped` keeps retrying.
  if wait_for_port 127.0.0.1 9092 60; then
    echo "  Kafka broker is accepting connections on 9092"
  else
    warn "Kafka did not open port 9092 within 60s — the DTM/SQS Logstash pipelines will not deliver. Check: docker logs kafka-dtm"
  fi

  # Sphinx Postgres (needed by DTM & AD Java apps)
  if ! docker ps --format '{{.Names}}' | grep -q '^sphinx-postgres$'; then
    docker start sphinx-postgres 2>/dev/null || \
    docker run -d --name sphinx-postgres \
      --restart unless-stopped \
      "${DOCKER_LOG_OPTS[@]}" \
      --memory 1g \
      -v sphinx-pgdata:/var/lib/postgresql/data \
      -p 127.0.0.1:8432:5432 \
      -e POSTGRES_USER=sphinx \
      -e POSTGRES_PASSWORD="$POSTGRES_PASSWORD" \
      -e POSTGRES_DB=sphinx \
      postgres:15-alpine
    echo "  Sphinx Postgres started"
  else
    echo "  Sphinx Postgres already running"
  fi

  # Wait for Postgres to accept connections, then create the sphinx schema.
  # On a fresh image pull this can take 5-15s, well past the old fixed sleep.
  # This now runs whether or not the container was just created, because a
  # container restored with `docker start` also needs a moment before the DTM
  # and AD apps can connect.
  local ready=0 i
  for i in $(seq 1 30); do
    if docker exec sphinx-postgres pg_isready -U sphinx -d sphinx >/dev/null 2>&1; then
      ready=1
      break
    fi
    sleep 1
  done
  if [ "$ready" -ne 1 ]; then
    echo "  ERROR: sphinx-postgres never became ready — DTM and AD cannot start" >&2
    return 1
  fi

  # The DTM/AD Liquibase migrations expect schema "sphinx" to exist. Retry the
  # CREATE SCHEMA a few times in case the user/db are still being initialized
  # right after pg_isready returns ready.
  for i in $(seq 1 10); do
    if docker exec sphinx-postgres psql -U sphinx -d sphinx -c "CREATE SCHEMA IF NOT EXISTS sphinx;" >/dev/null 2>&1; then
      echo "  Sphinx schema initialized"
      return 0
    fi
    sleep 2
  done
  echo "  ERROR: failed to create sphinx schema after 10 attempts" >&2
  return 1
}

# ─────────────────────────────────────────────
# 2. DTM Monitoring Pipeline (Suricata → Logstash → Kafka)
# ─────────────────────────────────────────────
step_monitoring() {
  echo "[2/10] Starting DTM monitoring pipeline..."
  echo "  Capture interface: ${CAPTURE_INTERFACE:-<auto>}"
  compose_up "$BACKEND_DIR/dtmad/monitoring/docker-compose.yml"
}

# ─────────────────────────────────────────────
# 3. SQS Backend (OpenSearch + Logstash bridge + FastAPI)
# ─────────────────────────────────────────────
step_sqs() {
  echo "[3/10] Starting SQS (Botnet Detection) backend..."
  compose_up "$BACKEND_DIR/sqs/docker-compose.yml"
}

# ─────────────────────────────────────────────
# 4. Dark Web Backend
# ─────────────────────────────────────────────
step_darkweb() {
  echo "[4/10] Starting Dark Web backend..."
  compose_up "$BACKEND_DIR/darkweb/docker-compose.yml"
}

# ─────────────────────────────────────────────
# 5. Pentest Backend (MongoDB + Postgres + Go server)
# ─────────────────────────────────────────────
step_pentest_db() {
  echo "[5/10] Starting Pentest databases..."
  compose_up "$BACKEND_DIR/pentest/docker_compose.yaml"

  # meta-vas exploitation database. Nothing used to create this, so a fresh
  # install had no metavas-postgres to connect to and every exploitation scan
  # failed; it only worked where someone had started it by hand. It lives here
  # rather than in the compose file because compose refuses to adopt a container
  # or network it did not create, which would break every host that already has
  # one. The password is the literal the runner falls back to when the pentest
  # server runs on the host (metavas/metasploit/metasploitScanner.go).
  docker network inspect pentest-lab >/dev/null 2>&1 || docker network create pentest-lab
  check_named_volume metavas-postgres metavas-pgdata /var/lib/postgresql/data
  if ! docker ps --format '{{.Names}}' | grep -q '^metavas-postgres$'; then
    docker start metavas-postgres 2>/dev/null || \
    docker run -d --name metavas-postgres \
      --restart unless-stopped \
      --network pentest-lab \
      "${DOCKER_LOG_OPTS[@]}" \
      --memory 1g \
      -v metavas-pgdata:/var/lib/postgresql/data \
      -e POSTGRES_PASSWORD=1234 \
      postgres:15-alpine
    echo "  meta-vas Postgres started"
  fi
}

step_pentest_images() {
  echo "[5/10] Building/pulling pentest scan images..."
  # Build nmap-bash image if not present
  if ! docker image inspect nmap-bash:latest > /dev/null 2>&1; then
    echo "  Building nmap-bash image..."
    docker build -t nmap-bash "$BACKEND_DIR/pentest/nmap-docker"
  else
    echo "  nmap-bash image already exists"
  fi
  # Pull ZAP and Metasploit images if not present
  for img in zaproxy/zap-stable:latest metasploitframework/metasploit-framework:latest; do
    if ! docker image inspect "$img" > /dev/null 2>&1; then
      echo "  Pulling $img..."
      docker pull "$img"
    else
      echo "  $img already exists"
    fi
  done
}

step_pentest_server() {
  echo "[5/10] Starting Pentest Go server (requires sudo)..."
  cd "$BACKEND_DIR/pentest"
  # `nohup sudo ...` rather than `sudo ... nohup ...`: sudo must see the server
  # binary as its command so the single-command sudoers rule matches (with
  # `sudo -E nohup`, the command sudo checks is /usr/bin/nohup).
  nohup sudo -E "$PENTEST_SERVER" < /dev/null > server_run.log 2>&1 &
  local pid=$!
  cd "$BACKEND_DIR"
  echo "  Pentest server PID: $pid"
}

# ─────────────────────────────────────────────
# 6. SSL Checker Backend
# ─────────────────────────────────────────────
step_sslchecker() {
  echo "[6/10] Starting SSL Checker backend..."
  # sslchecker/docker-compose.yml joins redflags_redflags_network as `external` so
  # the AI overview can reach redflags-ollama. That network is created by Red Flags,
  # which starts two steps later (8/10), so on a first install it does not exist yet
  # and compose aborts with "declared as external, but could not be found".
  # Pre-create it here, the same way pentest-lab is handled above, so the two
  # stacks are independent of start order and of Red Flags succeeding at all.
  # The labels are not decoration: compose refuses a network it did not create
  # ("found but has incorrect label com.docker.compose.network"), so creating a
  # bare network here would fix SSL Checker and break Red Flags instead.
  docker network inspect redflags_redflags_network >/dev/null 2>&1 || \
    docker network create \
      --label com.docker.compose.network=redflags_network \
      --label com.docker.compose.project=redflags \
      redflags_redflags_network
  compose_up "$BACKEND_DIR/sslchecker/docker-compose.yml"
}

# ─────────────────────────────────────────────
# 7. VSP Backend (Vulnerability Score Prediction)
# ─────────────────────────────────────────────
step_vsp() {
  echo "[7/10] Starting VSP backend..."
  compose_up "$BACKEND_DIR/vsp/docker-compose.yml"
}

# ─────────────────────────────────────────────
# 8. Red Flags Backend (Log Anomaly Detection)
# ─────────────────────────────────────────────
step_redflags() {
  echo "[8/10] Starting Red Flags backend..."

  # redflags/.env is no longer tracked (it used to ship a hardcoded Postgres
  # password). Seed it from the template the same way install.sh seeds
  # pentest/.env, so a fresh clone is not missing every non-secret setting.
  local rf_env="$BACKEND_DIR/redflags/.env"
  if [ ! -f "$rf_env" ] && [ -f "$rf_env.example" ]; then
    cp "$rf_env.example" "$rf_env"
    echo "  Created $rf_env from .env.example"
  fi

  # redflags/docker-compose.yml mounts monitoring_suricata-logs as an external
  # volume, and only dtmad/monitoring/docker-compose.yml creates it. That
  # dependency was expressed nowhere: it worked only because step 2 happens to
  # run before step 8, and if the volume was missing compose aborted and took
  # the entire Red Flags stack down with no signal.
  if ! docker volume inspect monitoring_suricata-logs >/dev/null 2>&1; then
    echo "  ERROR: external volume 'monitoring_suricata-logs' does not exist." >&2
    echo "  ERROR: it is created by dtmad/monitoring/docker-compose.yml (step 2/10)," >&2
    echo "  ERROR: which must have failed. Red Flags cannot start without it." >&2
    return 1
  fi

  compose_up "$BACKEND_DIR/redflags/docker-compose.yml"
}

# ─────────────────────────────────────────────
# 9. SEUXDR (Host-Based Intrusion Detection)
# ─────────────────────────────────────────────
step_seuxdr() {
  echo "[9/10] Starting SEUXDR backend..."
  local SEUXDR_DIR="$BACKEND_DIR/seuxdr"

  # Auto-detect local IP
  # Honor SERVER_IP override (set by install.sh for multi-NIC hosts where
  # `hostname -I` would pick the NAT/internal address instead of the host-only
  # adapter operators actually expose).
  local LOCAL_IP="${SERVER_IP:-$(hostname -I | awk '{print $1}')}"
  echo "  Detected local IP: $LOCAL_IP"

  # manager.yaml and localhost.ext are generated, not tracked. They used to be
  # git-tracked files that this script `sed -i`'d on every start, which left the
  # worktree permanently dirty and made `git pull` conflict on every upgrade.
  # The *.example files are tracked; these two are gitignored. The bind-mount
  # path in docker-compose.yml is unchanged on purpose — pointing it somewhere
  # else would force a seuxdr-manager recreate and a full Wazuh re-install.
  local f
  for f in manager/manager.yaml localhost.ext; do
    if [ ! -f "$SEUXDR_DIR/$f" ]; then
      cp "$SEUXDR_DIR/$f.example" "$SEUXDR_DIR/$f"
      echo "  Generated $f from $f.example"
    fi
  done

  # Replace IP in the generated config files
  sed -i "s|^domain:.*|domain: \"$LOCAL_IP\"|" "$SEUXDR_DIR/manager/manager.yaml"
  # Replace non-0.0.0.0 IPs in IP_ADDRESSES arrays
  sed -i "/IP_ADDRESSES/,/expiration_date/{s|\"[1-9][0-9]*\.[0-9]*\.[0-9]*\.[0-9]*\"|\"$LOCAL_IP\"|g}" "$SEUXDR_DIR/manager/manager.yaml"
  # Also patch the running container's copy (no-op if container not running yet; bind mount handles future recreates)
  docker exec seuxdr-manager sh -c "
    sed -i 's|^domain:.*|domain: \"$LOCAL_IP\"|' /seuxdr/manager/manager.yaml
    sed -i '/IP_ADDRESSES/,/expiration_date/{s|\"[1-9][0-9]*\.[0-9]*\.[0-9]*\.[0-9]*\"|\"$LOCAL_IP\"|g}' /seuxdr/manager/manager.yaml
  " 2>/dev/null || true
  sed -i "s|IP\.1 = .*|IP.1 = $LOCAL_IP|" "$SEUXDR_DIR/localhost.ext"

  # If the mTLS server cert doesn't contain LOCAL_IP, delete it so the manager
  # regenerates it with the correct IP on next startup (avoids agent TLS errors).
  local MTLS_CERT="$SEUXDR_DIR/manager/certs/server-cert.pem"
  if [ -f "$MTLS_CERT" ]; then
    if ! openssl x509 -in "$MTLS_CERT" -noout -text 2>/dev/null | grep -q "IP Address:$LOCAL_IP"; then
      echo "  mTLS cert IP mismatch — deleting to force regeneration with IP $LOCAL_IP"
      rm -f "$SEUXDR_DIR/manager/certs/server-ca-crt.pem" \
            "$SEUXDR_DIR/manager/certs/server-ca-key.pem" \
            "$SEUXDR_DIR/manager/certs/server-cert.pem" \
            "$SEUXDR_DIR/manager/certs/server-cert-key.pem"
      # Also clear stale DB rows so the manager regenerates without error
      docker exec seuxdr-manager python3 -c "
import sqlite3, os
db = '/seuxdr/manager/storage/manager.db'
if os.path.exists(db):
    conn = sqlite3.connect(db)
    conn.execute('DELETE FROM cas')
    conn.execute('DELETE FROM server_certs')
    conn.execute('DELETE FROM group_certificates')
    conn.execute('DELETE FROM executables')
    conn.commit()
    conn.close()
" 2>/dev/null || true
    fi
  fi

  # First-run: generate certs if they don't exist
  if [ ! -f "$SEUXDR_DIR/manager/certs/server.crt" ]; then
    echo "  First run — generating certificates..."
    cd "$SEUXDR_DIR"
    bash gen-certs.sh
    cd "$BACKEND_DIR"
    echo "  Certificates generated"
  fi

  # NOTE: --build is intentionally omitted. Re-building forces a container
  # recreate, which wipes /var/ossec and triggers a full Wazuh re-install on
  # every restart (~10 min, and flaky). On subsequent restarts the existing
  # image+container are reused, /var/ossec persists in the container's
  # filesystem, and Wazuh services just restart against existing state (~30s).
  # When SEUXDR source changes, rebuild explicitly:
  #   docker compose -f .../docker-compose.yml up -d --build seuxdr-manager
  compose_up "$SEUXDR_DIR/docker-compose.yml"

  # First-run: initialize Wazuh + Go server inside the container
  if ! docker exec seuxdr-manager systemctl is-enabled seuxdr.service > /dev/null 2>&1; then
    echo "  First run — initializing SEUXDR (this takes several minutes)..."
    # startup.sh downloads and runs wazuh-install.sh. A host without access to
    # packages.wazuh.com fails here; that is reported as a step-9 failure and no
    # longer aborts step 10.
    # -e NAME with no value: docker reads it from this shell's environment, so
    # the secret never appears in a process listing. gen-secrets.sh exports
    # JWT_SECRET; DASHBOARD_ORIGIN is exported at the top of this script.
    docker exec -e JWT_SECRET -e AUTH_ENFORCED -e DASHBOARD_ORIGIN \
      seuxdr-manager /usr/local/bin/startup.sh TEST
    echo "  SEUXDR initialization complete"
  fi

  # Re-deliver the auth settings on every start (AUTH-CONTRACT.md). On a first
  # install startup.sh above has already written them; this covers the existing
  # installs that never run startup.sh again, and a rotated JWT_SECRET.
  #
  # NOT via an `environment:` block in docker-compose.yml: changing that service
  # definition makes `docker compose up -d` RECREATE seuxdr-manager, and
  # /var/ossec is deliberately not volumed, so every start would pay the
  # ~10-minute Wazuh re-install (see the warning in docker-compose.yml). The
  # manager runs under systemd inside the container with
  # `EnvironmentFile=-/seuxdr/manager/.env` (seuxdr/startup.sh), which is the
  # channel INDEXER_USERNAME/INDEXER_PASSWORD already use.
  #
  # `-e NAME` with no value: docker reads it from this shell's environment, so
  # the secret never appears in a process listing.
  echo "  Delivering auth settings to seuxdr-manager..."
  if ! docker exec -e JWT_SECRET -e AUTH_ENFORCED -e DASHBOARD_ORIGIN \
      seuxdr-manager sh -c '
        set -e
        f=/seuxdr/manager/.env
        touch "$f"
        chmod 600 "$f"
        tmp=$(mktemp)
        grep -vE "^(JWT_SECRET|AUTH_ENFORCED|DASHBOARD_ORIGIN)=" "$f" > "$tmp" || true
        printf "JWT_SECRET=%s\nAUTH_ENFORCED=%s\nDASHBOARD_ORIGIN=%s\n" \
          "${JWT_SECRET:?JWT_SECRET not passed into the container}" \
          "${AUTH_ENFORCED:-true}" \
          "${DASHBOARD_ORIGIN:-http://localhost:3000}" >> "$tmp"
        cat "$tmp" > "$f"
        rm -f "$tmp"
        # A manager that crash-looped on a missing secret can hit the unit start
        # limit, after which `restart` is refused until the failure is cleared.
        systemctl reset-failed seuxdr.service 2>/dev/null || true
        systemctl restart seuxdr.service
      '; then
    echo "  ERROR: could not write the auth settings into seuxdr-manager; the manager will refuse to start" >&2
    return 1
  fi

  # Verify SEUXDR manager is ready (use localhost — LOCAL_IP may not be routable to the container port at boot)
  echo "  Waiting for SEUXDR manager to start..."
  local i ready=0
  for i in $(seq 1 60); do
    if curl -sk --max-time 5 "https://localhost:8443/api/status" 2>/dev/null | grep -q '"message"'; then
      echo "  SEUXDR manager is ready"
      ready=1
      break
    fi
    sleep 3
  done
  if [ "$ready" -ne 1 ]; then
    echo "  ERROR: SEUXDR manager API never answered on https://localhost:8443" >&2
    return 1
  fi

  # Seed default org and group on first run (idempotent — skipped if any org exists)
  #
  # /api/orgs now needs a token and /api/create/{org,group} need an admin one,
  # so the seeding mints its own: the same HS256 JWT the dashboard uses, signed
  # with the same JWT_SECRET, valid for two minutes. This is not a second
  # credential type - it is the deployment acting as the administrator it is.
  local SEED_TOKEN
  SEED_TOKEN=$(mint_admin_token "$JWT_SECRET") || {
    warn "could not mint a bootstrap token; skipping the default org/group seeding"
    return 0
  }

  local ORG_COUNT ORG_RESP ORG_ID
  ORG_COUNT=$(curl -sk --max-time 10 -X POST "https://localhost:8443/api/orgs" \
    -H "Authorization: Bearer $SEED_TOKEN" 2>/dev/null \
    | python3 -c "import sys,json; print(len(json.load(sys.stdin)))" 2>/dev/null || echo "0")
  if [ "${ORG_COUNT:-0}" -eq 0 ] 2>/dev/null; then
    ORG_RESP=$(curl -sk --max-time 10 -X POST "https://localhost:8443/api/create/org" \
      -H "Authorization: Bearer $SEED_TOKEN" \
      -H "Content-Type: application/json" \
      -d '{"name":"Default Organization","code":"DEFAULT"}')
    ORG_ID=$(echo "$ORG_RESP" | python3 -c "import sys,json; print(json.load(sys.stdin)['id'])" 2>/dev/null)
    if [ -n "$ORG_ID" ]; then
      curl -sk --max-time 10 -X POST "https://localhost:8443/api/create/group" \
        -H "Authorization: Bearer $SEED_TOKEN" \
        -H "Content-Type: application/json" \
        -d "{\"name\":\"Default Group\",\"org_id\":$ORG_ID}" > /dev/null
      echo "  Seeded default org 'Default Organization' and group 'Default Group' (org_id=$ORG_ID)"
    fi
  fi
}

# ─────────────────────────────────────────────
# 10. DTM & AD Java Apps
# ─────────────────────────────────────────────
step_dtmad() {
  echo "[10/10] Starting DTM & AD Java applications..."

  # Data Traffic Monitoring (port 8087) — must start first (owns Liquibase migrations)
  nohup "$BACKEND_DIR/dtmad/start-dtm.sh" > "$BACKEND_DIR/dtmad/dtm.log" 2>&1 &
  echo "  DTM started (port 8087), PID: $!"

  # Wait for DTM to finish Liquibase migrations before starting AD (they share the same DB schema)
  echo "  Waiting for DTM to be ready..."
  local i
  for i in $(seq 1 30); do
    if curl -sf http://localhost:8087/sphinx/dtm/actuator/health > /dev/null 2>&1; then
      echo "  DTM is ready"
      break
    fi
    sleep 2
  done
  if ! curl -sf http://localhost:8087/sphinx/dtm/actuator/health > /dev/null 2>&1; then
    # Not fatal for this step: AD can still come up, and DTM may simply still be
    # running migrations. Surfaced in the summary so it is not invisible.
    warn "DTM did not answer /actuator/health within 60s — check $BACKEND_DIR/dtmad/dtm.log"
  fi

  # Default 'local' DTM instance is now seeded by DefaultInstanceInitializer
  # (CommandLineRunner) inside the DTM Spring Boot app on startup. No HTTP curl
  # needed — the JSON POST path returns 415 Unsupported Media Type for reasons we
  # haven't fully root-caused, so we sidestep it with a JPA insert at boot.

  # Anomaly Detection (port 5001)
  nohup "$BACKEND_DIR/dtmad/start-ad.sh" > "$BACKEND_DIR/dtmad/ad.log" 2>&1 &
  echo "  AD started (port 5001), PID: $!"
}

# ─────────────────────────────────────────────
# Run the steps
# ─────────────────────────────────────────────

# Suricata's af-packet does not accept "any" — pick the host's default-route
# interface so it can sniff. Tshark accepts real interface names too, so the
# same env var works for both. Allow override via CAPTURE_INTERFACE.
# Computed out here (not inside step 2) because it is exported for compose.
if [ -z "${CAPTURE_INTERFACE:-}" ]; then
    CAPTURE_INTERFACE=$(ip -4 route show default 2>/dev/null | awk '{print $5; exit}')
    [ -z "$CAPTURE_INTERFACE" ] && CAPTURE_INTERFACE=$(ip -o link show | awk -F': ' '$2!~/lo|docker|br-/ {print $2; exit}')
fi
export CAPTURE_INTERFACE

# Essential = the platform is not usable without it, so the unit should report
# failure. Everything else is a single tool backend: it is reported as failed in
# the summary, but the other nine steps (and the exit code) are unaffected.
run_step "1/10  Infrastructure (Zookeeper, Kafka, Postgres)" essential step_infrastructure
echo ""
run_step "2/10  DTM monitoring pipeline"                     optional  step_monitoring
echo ""
run_step "3/10  SQS backend"                                 optional  step_sqs
echo ""
run_step "4/10  Dark Web backend"                            optional  step_darkweb
echo ""
run_step "5/10  Pentest databases"                           optional  step_pentest_db
run_step "5/10  Pentest scan images"                         optional  step_pentest_images
run_step "5/10  Pentest Go server"                           optional  step_pentest_server
echo ""
run_step "6/10  SSL Checker backend"                         optional  step_sslchecker
echo ""
run_step "7/10  VSP backend"                                 optional  step_vsp
echo ""
run_step "8/10  Red Flags backend"                           optional  step_redflags
echo ""
run_step "9/10  SEUXDR backend"                              optional  step_seuxdr
echo ""
run_step "10/10 DTM & AD Java applications"                  essential step_dtmad

# ─────────────────────────────────────────────
# Summary
# ─────────────────────────────────────────────
echo ""
echo "═══════════════════════════════════════════════════════════"
echo "  Startup summary"
echo "═══════════════════════════════════════════════════════════"
for s in "${STEP_OK[@]}"; do echo "  OK      $s"; done
for s in "${STEP_FAILED[@]}"; do echo "  FAILED  $s"; done
if [ -s "$WARN_FILE" ]; then
  echo ""
  echo "  Warnings:"
  while IFS= read -r w; do echo "    - $w"; done < "$WARN_FILE"
fi
echo "═══════════════════════════════════════════════════════════"
echo ""
echo "Services:"
echo "  SSL Checker Backend             : http://localhost:5000"
echo "  VSP Backend (Score Prediction) : http://localhost:5002"
echo "  SQS Backend (Botnet Detection) : http://localhost:8000"
echo "  Dark Web Backend               : http://localhost:8001"
echo "  Red Flags Backend              : http://localhost:8002"
echo "  Pentest Backend                 : http://localhost:3001"
echo "  DTM Backend                     : http://localhost:8087/sphinx/dtm"
echo "  AD Backend                      : http://localhost:5001/sphinx/ad"
echo "  OpenSearch                      : http://localhost:9200"
echo "  Kafka                           : localhost:9092"
echo "  MongoDB (Pentest)               : localhost:27017"
echo "  Mongo Express                   : http://localhost:8083"
echo "  SEUXDR Manager API              : https://localhost:8443"
echo "  (SEUXDR Frontend is served by the Next.js dashboard)"
echo "  Sphinx Postgres                 : localhost:8432"
echo ""

if [ "$ESSENTIAL_FAILED" -eq 1 ]; then
  echo "=== Backend startup FAILED (an essential step did not come up) ==="
  exit 1
fi
if [ "${#STEP_FAILED[@]}" -gt 0 ]; then
  echo "=== Backend started with ${#STEP_FAILED[@]} failed service(s) — see the summary above ==="
else
  echo "=== All backends started ==="
fi
exit 0
