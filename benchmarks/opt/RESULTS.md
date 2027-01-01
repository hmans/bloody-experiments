# Bloodflow routing on a three-node cluster

32 publishers on A, 32 subscribers on B. Each pair rotates through 64 disjoint exact subjects. Each 128-byte publication produces one delivery. Two batches of 64 outstanding per publisher. Every trial checks payload padding, sequence, subscriber IDs, total delivery counts, termination markers and route counters. C has no interest in this test. Only independent churn probes should reach C.

The primary comparison uses a fresh three-process cluster, a 350 ms warm-up, a client reconnect and four seconds of timed traffic. The order changes each round. Each value is the median of three trials unless indicated. RSS sums all three brokers at each sample, including the idle R3 service in Bloodstream. CPU in cores excludes the driver. p99 starts at batch stamping and ends when the subscriber reads the final byte. Each broker runs at its own full load. The load generator and all nodes share one M4 Max using loopback. CPU contention varied significantly. Small differences between indexed versions are inconclusive.

## Exact subject comparison

| Build | M deliveries/s | Range | CPU cores | MiB | Max MiB | p99 ms |
|---|---:|---:|---:|---:|---:|---:|
| base | 0.148 | 0.138–0.158 | 1.86 | 13.5 | 13.6 | 49.266 |
| index | 7.107 | 6.085–7.251 | 1.67 | 14.7 | 15.5 | 1.342 |
| trie | 6.333 | 4.916–7.431 | 1.53 | 14.6 | 14.6 | 1.778 |
| cache | 6.558 | 6.546–6.963 | 1.59 | 14.0 | 15.8 | 1.483 |
| final | 6.812 | 6.416–7.358 | 1.65 | 15.5 | 16.0 | 1.247 |
| nats | 1.690 | 1.190–1.730 | 4.73 | 83.1 | 90.4 | 5.687 |

Index adds exact lookup and incremental exact edits. Trie adds token matching for wildcard subscriptions. Cache keeps the last route and up to 2,048 wildcard results. Final aggregates interest, preserves weighted queue rotation, rejects malformed edits and preserves prior overlap order. It uses route protocol v2, so upgrade all three nodes together. Client frames stay unchanged.

## Wildcard check

One two-second run per build with 2,048 distinct wildcard patterns. Each subscription adds a trailing star token and each published name adds a literal x token. No warm-up. These samples help distinguish matching costs and include first-use indexing.

| Build | M deliveries/s | Peak MiB | p99 ms |
|---|---:|---:|---:|
| index | 0.009 | 12.9 | 200.001 |
| trie | 3.366 | 16.1 | 5.449 |
| cache | 5.562 | 17.5 | 1.953 |
| final | 4.384 | 16.9 | 3.678 |
| nats | 1.440 | 83.9 | 8.614 |

## Data

[Interleaved trials and final paced and churn checks](comparison.csv) · [Wildcard trial](wild.csv)

See [benchmark instructions](../README.md) to compare the current server and NATS. Historical intermediate builds are excluded.
