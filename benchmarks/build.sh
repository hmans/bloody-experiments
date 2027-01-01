#!/bin/sh
set -eu
cd -P "$(dirname "$0")"
for src in mesh/load mesh/paced opt/wild; do
  "${CXX:-c++}" -O3 -std=c++17 -pthread "$src.cc" -o "$src"
done
