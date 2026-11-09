#!/bin/bash
DIR="$(cd "$(dirname "$0")" && pwd)"

# AD embeds Spark. On JDK 21+ it dies with
#   NoSuchMethodException: java.nio.DirectByteBuffer.<init>(long,int)
# so JDK 17 is pinned rather than taking whatever "java" is first on PATH.
JAVA_HOME="${JAVA_HOME:-/usr/lib/jvm/java-17-openjdk-amd64}"
JAVA_BIN="$JAVA_HOME/bin/java"
[ -x "$JAVA_BIN" ] || JAVA_BIN="$(command -v java)"

# Spark's driver otherwise binds to whatever the hostname resolves to and fails on a host
# with several interfaces.
export SPARK_LOCAL_IP="${SPARK_LOCAL_IP:-127.0.0.1}"

exec "$JAVA_BIN" \
  --add-opens=java.base/java.nio=ALL-UNNAMED \
  --add-opens=java.base/sun.nio.ch=ALL-UNNAMED \
  --add-opens=java.base/java.lang=ALL-UNNAMED \
  --add-opens=java.base/java.util=ALL-UNNAMED \
  --add-opens=java.base/java.lang.invoke=ALL-UNNAMED \
  --add-opens=java.base/java.lang.reflect=ALL-UNNAMED \
  -jar "$DIR/anomaly-detection/target/anomaly-detection-0.0.1-SNAPSHOT.jar" \
  "--spring.datasource.url=jdbc:postgresql://localhost:8432/sphinx?currentSchema=sphinx" \
  --spring.datasource.username=sphinx \
  "--spring.datasource.password=${POSTGRES_PASSWORD:?POSTGRES_PASSWORD not set - run via backend/start.sh}"
