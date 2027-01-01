#!/usr/bin/env bash
# Functions are invoked by name from the group list.
# shellcheck disable=SC2329
# Use the executables produced by build.sh. Run serially on a developer machine.
set -eu
cd -P "$(dirname "$0")/.."
export PATH="$PWD/.venv/bin:$PWD/.context/.blood/bin:$PATH"
export PYTHONPATH="$PWD" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
export GEORDI_PORT="${GEORDI_PORT:-21860}"

brokers() {
  python3 bloodflow/test.py
  CORE=bloodflow-small python3 bloodflow/test.py
  python3 tests/combined.py
  python3 tests/mesh_test.py
  python3 tests/routing_test.py
  python3 tests/overflow.py
  python3 tests/split_archive.py
}

chat() {
  python3 bloodychat/demo.py
  python3 tests/split_test.py
  (cd bloodychat/ui && node test.mjs && node test.mjs --split && node large-room.mjs)
}

replication() {
  python3 tests/r3_test.py
  python3 tests/group_test.py
}

storage() {
  python3 tests/s3_test.py
}

publishers() {
  python3 tests/post_test.py
  python3 tests/pipeline_test.py
}

archive() {
  python3 bloodstream/demo.py
}

groups=(brokers chat replication storage publishers archive)
if [ "${1:-}" != --parallel ]; then
  for group in "${groups[@]}"; do
    echo "Running $group"
    "$group"
  done
  exit 0
fi

# Each suite uses offsets 0 through 8 and creates its own temporary data.
# Keep output together and propagate any failure after all children finish.
logs=$(mktemp -d .context/integration.XXXXXX)
trap 'rm -rf "$logs"' EXIT
port=$GEORDI_PORT
pids=()
for group in "${groups[@]}"; do
  echo "Starting $group at port $port"
  (export GEORDI_PORT="$port"; time "$group") > "$logs/$group.log" 2>&1 &
  pids+=("$!")
  port=$((port + 10))
done

status=0
for i in "${!groups[@]}"; do
  group=${groups[$i]}
  if ! wait "${pids[$i]}"; then
    echo "$group failed" >&2
    status=1
  fi
  echo "=== $group ==="
  cat "$logs/$group.log"
done
exit "$status"
