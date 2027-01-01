# Bloodflow integration with Bloodstream

These measurements predate the rename. The original logs use Core for
Bloodflow and Streams for Bloodstream.

Apple Silicon, macOS arm64, Blood 0.0.30. All sockets use loopback.
See [how to run the benchmarks](../../docs/BLOODFLOW.md#verification).

## Executable sizes in bytes

| Build | Streams alone | Combined | Added | Standalone Bloodflow at integration |
| --- | ---: | ---: | ---: | ---: |
| Release | 1,463,972 | 1,513,786 | 49,814 (3.4%) | 319,224 |
| Release with size optimization and full LTO | 787,146 | 820,443 | 33,297 (4.2%) | 186,590 |

The two Streams baselines were built before integration. All release
comparisons use the same compiler and flags. The smaller build adds
`--opt z --lto full`. Original standalone Core was 286,072 bytes in
release mode and 170,014 bytes with size optimization. The rebuilt
standalone shares the mesh-capable code but runs without peers.

## Verified throughput

Full measurements. Each case has three fresh server or
cluster starts with rotated case order. Each start warms up for one second
and measures three one-second samples. The table shows the median and
range across the three start medians, in millions per second.

| Case | Publications/s | Range | Deliveries/s |
| --- | ---: | ---: | ---: |
| Original standalone | 20.82 | 18.28–21.02 | 20.82 |
| Current standalone | 18.99 | 14.61–20.11 | 18.99 |
| Combined, single server | 18.74 | 11.93–19.66 | 18.74 |
| R3, local subscriber only | 18.61 | 18.28–19.53 | 18.61 |
| R3, one remote subscriber | 15.36 | 10.67–15.46 | 15.36 |
| R3, one subscriber on every node | 6.87 | 6.65–7.27 | 20.61 |

The combined median is 98.7% of the rebuilt standalone median and 90.0%
of the original. Variation makes a precise estimate of overhead difficult.
The Python client sends blocks of 3,566 messages with 128-byte payloads
on one hot subject and reads all output before the next block. Timing
includes byte verification. A final barrier checks for extra deliveries.
Per-link counters must match the number of messages sent to each interested
peer. The delta must be zero for each other peer. These are closed-loop
rates with one client thread and a high route-cache hit rate. Different
subjects, independent hosts and unbounded senders can give different results.

## Failure and load tests

The full suite covered the existing recovery, pipeline,
browser and R3 tests. The focused rerun after the withdrawal
and buffer fixes covered both standalone builds, the combined broker,
remote-only queues, freezing both link directions, interest changes during
an outage and a forced WAL error. The I/O failure in that log is expected.
A fatal Core worker error was not injected.

Route overflow was exercised separately by suspending a
subscriber node, publishing 5.5 MiB and confirming the route closed before
the heartbeat deadline. On resume the route exchanged current interest
and a second subscriber received exactly one new message. Run from
the repository root with `python3 -B tests/overflow.py`.

Each mixed workload starts with 200 sequential one-record durable commits,
then continues writing during three 20-second routed Core samples plus
warm-up. Both runs kept the same ballot, acknowledged every write and
ended with all nodes at the same head. Timing includes shared host and
Python driver contention.

| Core source | Core median M/s | Durable writes under load | Idle p50 / p99 ms | Loaded p50 / p99 ms |
| --- | ---: | ---: | ---: | ---: |
| Leader | 17.19 | 4,842 | 12.21 / 39.93 | 11.90 / 38.06 |
| Follower | 16.10 | 4,757 | 12.33 / 39.63 | 11.91 / 38.87 |

The leader-source stress run preceded the two routing fixes. The follower
run and the three-cluster throughput comparison used the final binaries.
