#!/usr/bin/env bash
#
# End-to-end HTTP acceptance test for the cql-engine sidecar.
#
# Starts the packaged jar (building it first if needed), evaluates the sample "LumbarMriPA" CQL
# library from the task spec against each of the three sample patient bundles under testdata/,
# and asserts the required result values via python3. Mirrors src/test/java/.../AcceptanceTest.java
# but additionally exercises the real HTTP contract (POST /evaluate, GET /health).
#
# Usage: ./scripts/run_acceptance_test.sh
# Requires: a JDK 17+ `java` on PATH (or JAVA_HOME pointing at one), python3, curl.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CQL_ENGINE_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
JAR_PATH="$CQL_ENGINE_DIR/target/cql-engine.jar"
PORT=8082
BASE_URL="http://localhost:$PORT"
SERVER_LOG="$(mktemp -t cql-engine-server-log)"
SERVER_PID=""

cleanup() {
  if [ -n "$SERVER_PID" ] && kill -0 "$SERVER_PID" 2>/dev/null; then
    kill "$SERVER_PID" 2>/dev/null || true
    wait "$SERVER_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT

if [ ! -f "$JAR_PATH" ]; then
  echo "Building $JAR_PATH ..."
  (cd "$CQL_ENGINE_DIR" && mvn -q package -DskipTests)
fi

echo "Starting cql-engine on port $PORT ..."
java -jar "$JAR_PATH" > "$SERVER_LOG" 2>&1 &
SERVER_PID=$!

for i in $(seq 1 30); do
  if curl -s -m 2 "$BASE_URL/health" > /dev/null 2>&1; then
    break
  fi
  sleep 1
done

HEALTH_BODY="$(curl -s -m 5 "$BASE_URL/health")"
echo "GET /health -> $HEALTH_BODY"
echo "$HEALTH_BODY" | python3 -c "
import json, sys
body = json.load(sys.stdin)
assert body == {'status': 'ok', 'service': 'cql-engine'}, f'unexpected /health body: {body}'
print('  [OK] /health contract')
"

python3 "$SCRIPT_DIR/run_acceptance_test.py"
RESULT=$?

echo "--- server log tail ---"
tail -20 "$SERVER_LOG" || true

exit $RESULT
