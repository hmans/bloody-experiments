# Measurements and drivers

The committed measurements came from earlier local runs. They include
historical builds for context. The drivers run the current sources.
Compare measurements on the same host under similar load.

- [Blood, Go and Rust on the R3 voter journal](journal/README.md)
- [Standalone Bloodflow](../bloodflow/RESULTS.md) and [combined server](joined/RESULTS.md)
- [Group commits](group/RESULTS.md) and [persistent publishers](pipeline/RESULTS.md)
- [Three-node mesh](mesh/RESULTS.md) and [routing optimizations](opt/RESULTS.md)

From the repository root, run setup and build as described in the
[README](../README.md). Run each experiment separately. Leave ten
consecutive loopback ports free starting at GEORDI_PORT (default 21860).

```sh
python3 bloodflow/bench.py
python3 tests/mesh_bench.py
python3 tests/group_bench.py 1 4 8
python3 tests/pipeline_bench.py 1x128
```

## Native load generators

The mesh drivers read macOS process counters. They need a C++17 compiler
and nats-server on PATH (tested with 2.14.3). The smoke run exercises
exact subjects. The last two commands compare the combined server
with NATS on exact and wildcard subscriptions. Run from the repository root.

```sh
./benchmarks/build.sh
python3 -Bu benchmarks/mesh/trials.py --smoke
python3 -Bu benchmarks/opt/compare.py > .context/comparison.csv
python3 -Bu benchmarks/opt/wildbench.py > .context/wild.csv
```

The [full mesh procedure](mesh/method.md) regenerates the tracked CSV
files and report in place. Use a disposable checkout to preserve the
original measurements.
