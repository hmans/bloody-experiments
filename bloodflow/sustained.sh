#!/bin/sh
set -eu
cd -P "$(dirname "$0")"
for round in 1 2 3; do
  for bin in bloodflow bloodflow-small; do
    echo "$round $bin"
    CORE="$bin" python3 -Bu bench.py --long
  done
done
