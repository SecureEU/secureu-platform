#!/bin/bash
DIR="$(cd "$(dirname "$0")" && pwd)"

# The --add-opens flags below only exist on a modular JVM, and DTM is only ever validated on
# JDK 17 (AD, which shares this tree, breaks outright on 21+), so pin JDK 17 explicitly
# instead of taking whatever "java" happens to be first on PATH.
JAVA_HOME="${JAVA_HOME:-/usr/lib/jvm/java-17-openjdk-amd64}"
JAVA_BIN="$JAVA_HOME/bin/java"
[ -x "$JAVA_BIN" ] || JAVA_BIN="$(command -v java)"

# AUTH-CONTRACT.md: DTM must not start without the signing secret, or every route it
# serves would be unauthenticated. Checked here as well as in the application so the
# failure is immediate and readable instead of a stack trace in the log. Passed through
# the environment rather than on the command line, so it does not show up in "ps".
: "${JWT_SECRET:?JWT_SECRET not set - run via backend/start.sh}"
export JWT_SECRET

exec "$JAVA_BIN" \
  --add-opens=java.base/java.nio=ALL-UNNAMED \
  --add-opens=java.base/sun.nio.ch=ALL-UNNAMED \
  --add-opens=java.base/java.lang=ALL-UNNAMED \
  --add-opens=java.base/java.util=ALL-UNNAMED \
  --add-opens=java.base/java.lang.invoke=ALL-UNNAMED \
  --add-opens=java.base/java.lang.reflect=ALL-UNNAMED \
  -jar "$DIR/data-traffic-monitoring/target/data-traffic-monitoring-0.0.1-SNAPSHOT.jar" \
  "--spring.datasource.url=jdbc:postgresql://localhost:8432/sphinx?currentSchema=sphinx" \
  --spring.datasource.username=sphinx \
  "--spring.datasource.password=${POSTGRES_PASSWORD:?POSTGRES_PASSWORD not set - run via backend/start.sh}" \
  --dtm.tool.logstash.skipLocal=true
