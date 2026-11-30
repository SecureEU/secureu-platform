#!/bin/bash
# Host firewall hardening — DNV finding VULN-18127-04-001 (exposed backend services).
#
# Why this exists: several components run with `network_mode: host`
# (sqs-logstash, dtm-logstash, dtm-suricata, dtm-tshark) or `--network host`
# (kafka-dtm, zookeeper-dtm). Host networking BYPASSES docker port publishing,
# so their listeners (Logstash API 9600/9601, Kafka 9092, Zookeeper 2181) are
# reachable on every interface and cannot be limited with a "127.0.0.1:" bind.
# A default-deny host firewall is the only way to close them without
# re-architecting those stacks onto bridge networks.
#
# Default-deny inbound, with an explicit allowlist of the ports end users and
# SEUXDR agents genuinely need.
#
# WHAT THIS DOES AND DOES NOT CLOSE
#   Closes:      host-networked listeners — Kafka 9092, Zookeeper 2181,
#                Logstash APIs 9600/9601, Suricata/tshark. These sit in the
#                INPUT chain, which is where ufw's default-deny applies, and
#                they are the ports this finding is actually about.
#   Already shut: ports published as "127.0.0.1:<port>:..." (OpenSearch 9200,
#                MongoDB 27017, mongo-express 8083, Postgres 8432, Red Flags
#                Postgres 5433, Ollama 11434). The bind address closes those,
#                not ufw.
#   Does NOT close: ports a container publishes on 0.0.0.0. Docker inserts its
#                own DNAT/FORWARD rules ahead of ufw's chains, so ufw rules do
#                not filter them. Those have to be fixed with a loopback bind
#                in the compose file (or a DOCKER-USER rule), which is why the
#                module APIs below are allowed rather than blocked.
#
# Also note: this script begins with `ufw --force reset`, so it REPLACES any
# existing policy. install.sh therefore skips it when ufw is already active.
#
# Usage:
#   sudo ./harden-firewall.sh              # show what would change (dry run)
#   sudo ./harden-firewall.sh --apply      # apply the rules
#   sudo SSH_PORT=2222 ./harden-firewall.sh --apply
#
# Override the allowlist if your deployment differs:
#   sudo ALLOW_TCP="22 3000 8443 8081" ./harden-firewall.sh --apply

set -euo pipefail

SSH_PORT="${SSH_PORT:-22}"

# Ports that must stay reachable:
#   $SSH_PORT administration
#   3000      dashboard (Next.js) - the only user-facing service by design
#   8443      SEUXDR manager API  - agents + dashboard
#   8081      SEUXDR registration - agents
#   3001 8000 8001 8002 5000 5002 - module APIs called DIRECTLY by the browser
#             via NEXT_PUBLIC_*_API_URL. Drop these from the list once the
#             dashboard is migrated to the server-side /proxy/* rewrites that
#             already exist in frontend/next.config.mjs, which is the proper
#             long-term fix for this finding.
ALLOW_TCP="${ALLOW_TCP:-$SSH_PORT 3000 8443 8081 3001 8000 8001 8002 5000 5002}"

# Deliberately NOT in the allowlist:
#   8087 DTM, 5001 AD        - reached only through the Next.js server-side
#                              rewrites in frontend/next.config.mjs, so they
#                              never need to be open (see install.sh's .env).
#   5433 Red Flags Postgres  - published on 127.0.0.1 only, see above.
#   9092 Kafka, 2181 Zookeeper, 9600/9601 Logstash - host-networked; these are
#                              the ports ufw genuinely closes here.
#   9200 OpenSearch, 27017 MongoDB, 8083 mongo-express, 8432 Postgres,
#   11434 Ollama, 55000 Wazuh API - loopback-published already.

APPLY=0
[ "${1:-}" = "--apply" ] && APPLY=1

[ "$(id -u)" -eq 0 ] || { echo "ERROR: run as root: sudo $0 [--apply]"; exit 1; }
command -v ufw >/dev/null || { echo "ERROR: ufw not installed. Install with: apt-get install -y ufw"; exit 1; }

echo "=== SECUR-EU firewall hardening ==="
echo "Policy : deny inbound, allow outbound"
echo "Allow  : ${ALLOW_TCP// /, } (tcp)"
echo "Closed : every other HOST listener, including 9092 2181 9600 9601"
echo "Note   : container ports published on 0.0.0.0 bypass ufw (Docker's own"
echo "         iptables rules run first) — those are closed by a loopback bind"
echo "         in the compose file, not by this script."
echo

if [ "$APPLY" -eq 0 ]; then
    echo "Dry run — no changes made. Re-run with --apply to enforce."
    echo "Current status:"; ufw status verbose 2>/dev/null | sed 's/^/  /' || true
    exit 0
fi

# Order matters: allow SSH BEFORE enabling, or an active session can be cut off.
ufw --force reset >/dev/null
ufw default deny incoming >/dev/null
ufw default allow outgoing >/dev/null
for p in $ALLOW_TCP; do
    ufw allow "${p}/tcp" >/dev/null
    echo "  allowed ${p}/tcp"
done
ufw --force enable >/dev/null

echo
echo "=== Active rules ==="
ufw status verbose | sed 's/^/  /'
echo
echo "Verify from another host that the host-networked ports are refused, e.g.:"
echo "  nc -z -w3 <this-host> 9092 && echo STILL OPEN || echo closed"
echo "  nc -z -w3 <this-host> 2181 && echo STILL OPEN || echo closed"
echo "  nc -z -w3 <this-host> 9600 && echo STILL OPEN || echo closed"
