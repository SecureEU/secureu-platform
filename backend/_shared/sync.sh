#!/bin/bash
# Copy the canonical platform_auth.py into every Python service.
#
# The five services are five independent Docker images, each with its own build
# context, so a module outside that context cannot be COPYd in. Vendoring keeps
# one implementation in five places; each service's tests assert its copy still
# hashes equal to the canonical file, so a copy that drifts fails the build.
#
#   backend/_shared/sync.sh        # after editing platform_auth.py
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
BACKEND="$(dirname "$HERE")"
for target in sslchecker vsp sqs darkweb redflags/api; do
    cp "$HERE/platform_auth.py" "$BACKEND/$target/platform_auth.py"
    echo "  synced $target/platform_auth.py"
done
