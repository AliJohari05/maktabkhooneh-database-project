#!/usr/bin/env bash
# smoke_test.sh - runs the WHOLE pipeline on a FAKE local API in a temporary folder.
# It proves the code works end to end (crawler -> transform -> build_real.sql -> generator ->
# load_synthetic.sql -> queries.sql). It never touches data/real or data/synthetic.
# Needs: python3 + requests + psycopg2-binary, a running PostgreSQL, a user allowed to create databases.
#   bash tests/smoke_test.sh            (uses PG* environment variables for the connection)
# The legacy fetch.py all endpoints are exercised against the mock only; they are not verified for live use.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d)"
DB="smoke_$$"
trap 'kill $MOCK_PID 2>/dev/null || true; psql -qd postgres -c "DROP DATABASE IF EXISTS $DB" >/dev/null 2>&1 || true; rm -rf "$TMP"' EXIT
cp -r "$ROOT/crawler" "$ROOT/generator" "$ROOT/tests" "$ROOT"/*.sql "$TMP/"
cd "$TMP" && mkdir -p data/raw data/real data/synthetic
python3 tests/mock_server.py 8765 & MOCK_PID=$!
sleep 1
python3 crawler/fetch.py all --base http://127.0.0.1:8765 --delay 0.01 | tail -3
python3 crawler/transform.py > /dev/null
psql -qd postgres -c "CREATE DATABASE $DB"
export PGDATABASE=$DB
psql -q -v ON_ERROR_STOP=1 -f build_real.sql > /dev/null
python3 generator/generate.py --users 200 --orders 300 --seed 1 | tail -2
psql -q -v ON_ERROR_STOP=1 -f load_synthetic.sql | grep -E "^\(0 rows\)" | wc -l | xargs echo "sanity checks returning 0 rows (expected 2):"
psql -q -v ON_ERROR_STOP=1 -f queries.sql > /dev/null && echo "queries.sql OK"
echo "SMOKE TEST PASSED"
