#!/bin/sh
set -eu
cd -P "$(dirname "$0")"
export PATH="$PWD/.venv/bin:$PWD/.context/.blood/bin:$PATH"
export PYTHONPATH="$PWD" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
export GEORDI_PORT="${GEORDI_PORT:-21860}"
./build.sh
node bloodychat/ui/cluster.mjs
python3 tests/embedded_failover.py
python3 bloodflow/test.py
CORE=bloodflow-small python3 bloodflow/test.py
python3 bloodychat/demo.py
python3 bloodstream/demo.py
for test in combined mesh_test routing_test split_test split_archive; do
  echo "Running $test"
  python3 "tests/$test.py"
done
(cd bloodychat/ui && node test.mjs && node test.mjs --split && node large-room.mjs)
for test in r3_test post_test s3_test group_test pipeline_test; do
  echo "Running $test"
  python3 "tests/$test.py"
done
