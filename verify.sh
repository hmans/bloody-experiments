#!/bin/sh
set -eu
cd -P "$(dirname "$0")"
./build.sh
exec ./tests/integration.sh
