# R3 durability policies

Choose a policy when creating a cluster. Both use a fixed group of three
trusted loopback processes. Both require two stable accepts. The same
compare-and-append, subject revisions and replay order apply to both.

| S3 policy | Successful commit | All voter disks lost |
|---|---|---|
| Object (default) | Also verified the object and published the catalog | Recover every ACK |
| Quorum (opt-in) | Two stable accepts, asynchronous publication | Recover only the catalog prefix. Acknowledged events after it can disappear |

See [object setup](S3.md) for storage requirements and recovery. See
[local R3](R3.md) for the shared journal. Use a fresh, exclusive prefix
for quorum. Quorum has no in-place conversion or packing. Use the same build
and compression format on all three voters. Quorum uses catalog version 4,
a persistent vote flag and a distinct peer group per epoch and policy.
The wrong startup, packing or restore mode fails.

## Run and recover

Replace ROOT with an empty directory, A,B,C with ordered loopback ports,
and PREFIX with the full object store URL. Run initialization once. Run the
three voters in separate terminals. For normal restarts keep the directories
and repeat only the voter commands.

```bash
bin/bloodstream-server init-quorum ROOT A,B,C PREFIX
bin/bloodstream-server r3-quorum ROOT/A A A,B,C PREFIX
bin/bloodstream-server r3-quorum ROOT/B B A,B,C PREFIX
bin/bloodstream-server r3-quorum ROOT/C C A,B,C PREFIX
```

A successful S3-backed commit returns its event `head`, `durability`
and `epoch`. Poll the leader with the length-prefixed v1 request
`{"v":1,"op":"status"}`. Compare the epoch and policy first. The
`archived` event sequence must reach the commit head before that ACK
is safe against total disk loss. `archived_slot` counts published groups.
`slot` is the next group. An observation can lag publication, especially
on a follower. A stale report cannot certify a different epoch. To drain,
stop producers, resolve unknown writes, and wait for `archived == head`
on the current leader. Treat any epoch change as a recovery boundary.

After catastrophic loss, **stop all voters, clients and automatic restarts**.
Fence the old installation. Restore only into a new empty directory and
only if you accept losing unarchived ACKs. Never initialize a replacement
disk for a live group.

```bash
bin/bloodstream-server restore-quorum NEW_ROOT A,B,C PREFIX
```

Use the voter commands with NEW_ROOT. Rebuild projections and reconcile
external effects before resuming writes. A sequence may now name different
data. Restore reserves all three ports while it validates the chain and
conditionally installs a fresh random epoch. Each voter reserves its port
before reading the catalog. This excludes running and starting voters on
the same loopback host. Old workers cannot publish across the conditional
swap. **A disconnected majority cannot detect a remote restore**. Separate
hosts or network namespaces require external fencing. The prototype has
no distributed lease, authentication, TLS or protection against deliberate
bucket rollback. Use disposable data only.

## Bounds and failure behavior

* Each voter has a 64 MiB ring of 64 fixed extents in `chosen`. Each holds
  one complete compressed group with its sequence and preceding checksum.
  The normal group limit is 256 KiB with a single request up to 900,000
  encoded batch bytes. The [voter journal](R3.md#stable-votes-and-checkpoints)
  stores each normal accept once. A later transition certifies the prior
  chosen group. Prepare resolves the final open accept. The ring provides
  compressed copies for replay and upload without another sync per group.
* Before replacing the journal, sync the ring if it holds any unpublished
  part of the new snapshot. A crash before replacement leaves the old
  journal. A crash after replacement leaves a durable ring or catalog
  covering its anchor. On restart, verify the catalog and any ring links
  up to the snapshot checksum. Check overlapping journal groups against
  the catalog, rebuild later certified extents and verify the resulting tip.
  Only then rotate. Unreferenced extents cannot certify a group.
* One worker reads one chosen group at a time. It checks the epoch and
  chain, conditionally creates the object, verifies its bytes and advances
  the head by ETag. On an uncertain result it reads the catalog again.
  A higher matching tip covers the prefix. Peers exchange the confirmed
  watermark. No voter reuses an extent before publication. A pending
  disk or integrity failure stops that voter. HTTP failures retry with
  a pause and can leave the cluster at capacity.
* At 64 outstanding groups a client receives `backpressure` before a
  vote. Retry with backoff and the same expected revision. This applies
  to individual and pipelined requests. A missing reply still has an
  unknown outcome. Reconcile it before retrying. Elections and repair
  continue. The bound is in groups and bytes. **Age is unbounded during
  an outage**.
* Running voters can serve the ring without S3. Cold reads, repair beyond
  the ring and startup require the bucket. Startup validates the generation,
  walks the archived chain, checks the local overlap or tail and rebuilds
  the indexes. A restart during a write outage requires working GETs.
* The in-memory subject roots are bounded to 16,384 buckets. The disposable
  indexes still need **44 bytes per group and 292 bytes per distinct
  subject** on each disk. Exact lookup walks a hash chain. Wildcards may
  scan every subject. Startup cost grows with history. Quorum currently
  creates one loose object per group. No claim of unlimited local capacity.
* Stable vote writes, rotation syncs and random index I/O remain on the voter
  path. Slow volumes can exceed the 100 ms peer deadline or trigger
  elections. A network filesystem must honor locking, positional writes,
  atomic replacement and stable sync. Three directories on one shared
  volume are one failure domain. RSS measurements below are observations
  for the stated workload, not a process limit for arbitrary client counts.

## Reproduce

After [setup](S3-LINK.md), build the server in release mode. Run each
command separately from the repository root. CI runs the simulated
failures. The release trials below used the previous journal. See
[voter log trials](VOTER-LOG.md) for current results.

```sh
.context/.blood/bin/blood build bloodstreamcli.server.main --release -o bin/bloodstream-server
```

```sh
python3 -B tests/quorum_test.py
```

```sh
python3 -B tests/s3_durability.py bin/bloodstream-server --writes 32
```

```sh
python3 -B tests/s3_durability.py bin/bloodstream-server --writes 192
```

## Paired release results

Blood 0.0.30 release, macOS arm64, loopback, two writers on distinct
subjects. The [PR #9 link simulator](S3-LINK.md) ran with delay and bandwidth
limits off, then with 5 ± 2 ms per request and 16 MiB/s shared. Seeds 37
and 38 reverse order. Each write contains five 65,536-byte deterministic
hex payloads and exceeds the grouping threshold. One write is one slot.
Both policies use the same binary and no packing. Host load varied.
These are short paired observations, especially noisy at p99.

* Rates count events/s through the last client ACK and through the last
  catalog application including drain. Latencies are nearest-rank ms per
  write, including retry waits. Clients retry backpressure after 5 ms.
  Each retry is counted. Unknown commits resolve by subject revision.
* The simulator records the instant each conditional catalog PUT takes
  effect. A client ACK certifies its prefix. Lag is acknowledged events
  ahead of publication, their uncompressed payload MiB and the age in ms
  of the oldest such ACK. Peak takes each maximum independently, including
  drain. End is the last client completion. Age rounds to 0.0 for very
  recent ACKs. Drain is ms from that completion to publication, floored
  at zero. This excludes the last response trip and progress polling.
* O is object, Q is quorum. RSS is the largest voter peak in MiB from
  wait4. Every run checked contiguous ACKs, catalog history, object counts
  and RSS below 64 MiB. No unresolved writes.

| Writes | Link | Seed | Policy | ACK/s | Drained/s | p50 / p95 / p99 | Peak events / MiB / ms | End events / MiB / ms | Drain ms | RSS | Retry counts |
|---:|---|---:|---|---:|---:|---|---|---|---:|---:|---|
| 32 | off | 37 | O | 193.6 | 193.6 | 32.7 / 145.6 / 155.4 | 0 / 0 / 0.0 | 0 / 0 / 0.0 | 0 | 9.61 | 0 |
| 32 | off | 37 | Q | 99.1 | 99.0 | 99.6 / 147.1 / 147.4 | 5 / 0.3125 / 34.2 | 5 / 0.3125 / 0.0 | 2.7 | 9.31 | 0 |
| 32 | off | 38 | Q | 122.2 | 121.9 | 61.6 / 376.8 / 385.5 | 5 / 0.3125 / 20.0 | 5 / 0.3125 / 0.0 | 2.8 | 9.47 | 0 |
| 32 | off | 38 | O | 298.1 | 298.1 | 31.6 / 51.8 / 55.3 | 0 / 0 / 0.0 | 0 / 0 / 0.0 | 0 | 8.12 | 0 |
| 32 | slow | 37 | O | 76.6 | 76.6 | 129.2 / 143.4 / 143.6 | 0 / 0 / 0.0 | 0 / 0 / 0.0 | 0 | 9.94 | 0 |
| 32 | slow | 37 | Q | 160.2 | 82.3 | 60.0 / 73.7 / 76.2 | 95 / 5.9375 / 944.8 | 95 / 5.9375 / 560.5 | 944.8 | 9.58 | 0 |
| 32 | slow | 38 | Q | 169.9 | 84.5 | 57.3 / 69.7 / 70.3 | 95 / 5.9375 / 950.9 | 95 / 5.9375 / 516.2 | 950.9 | 9.38 | 0 |
| 32 | slow | 38 | O | 77.0 | 77.0 | 128.9 / 139.8 / 140.3 | 0 / 0 / 0.0 | 0 / 0 / 0.0 | 0 | 9.8 | 0 |
| 192 | off | 37 | O | 111.2 | 111.2 | 58.1 / 217.7 / 847.0 | 0 / 0 / 0.0 | 0 / 0 / 0.0 | 0 | 10.17 | unknown 1, resolved 1, unavailable 1 |
| 192 | off | 37 | Q | 165.4 | 164.8 | 58.5 / 76.3 / 88.8 | 5 / 0.3125 / 31.5 | 5 / 0.3125 / 0.0 | 21.5 | 10.7 | 0 |
| 192 | off | 38 | Q | 160.7 | 160.5 | 61.8 / 79.1 / 94.7 | 5 / 0.3125 / 40.5 | 5 / 0.3125 / 0.3 | 8.2 | 11.47 | 0 |
| 192 | off | 38 | O | 265.1 | 265.1 | 35.6 / 51.9 / 69.0 | 0 / 0 / 0.0 | 0 / 0 / 0.0 | 0 | 10.58 | 0 |
| 192 | slow | 37 | O | 62.9 | 62.9 | 144.7 / 251.2 / 310.1 | 0 / 0 / 0.0 | 0 / 0 / 0.0 | 0 | 10.72 | 0 |
| 192 | slow | 37 | Q | 126.6 | 88.2 | 60.9 / 195.2 / 361.0 | 320 / 20 / 3317.3 | 320 / 20 / 3249.4 | 3307.9 | 12.16 | backpressure 499 |
| 192 | slow | 38 | Q | 129.7 | 89.7 | 56.8 / 188.4 / 313.2 | 320 / 20 / 3314.3 | 320 / 20 / 3287.2 | 3294.7 | 12.83 | backpressure 533 |
| 192 | slow | 38 | O | 76.6 | 76.6 | 129.3 / 144.1 / 151.6 | 0 / 0 / 0.0 | 0 / 0 / 0.0 | 0 | 9.67 | 0 |

**Constrained bursts** reached 160–170 events/s with quorum versus
77 with object. Median latency fell from 129 ms to 57–60 ms. The two
quorum runs left 95 events to publish and needed another 0.95 s.

**Sustained capacity** depends on publication. Both longer constrained
quorum runs filled the ring and ended 320 events (20 MiB) behind.
Counting the 3.3 s drain reduced 127–130 ACKed events/s to 88–90
published events/s. This is a finite-run estimate, not a steady-state
guarantee. The 313–361 ms p99 exceeded the object runs. Reducing
client backoff or adding buffer space cannot fix a sustained deficit.
With the simulator off, quorum was slower in both bursts and results
for longer runs were mixed. In this earlier build, every voter compressed
and synced the chosen group in addition to the vote.

### Historical sensitivity to stable write latency (R3V2)

To reproduce the older experiment, use a scratch copy of `8d60b69`. Add
`std.sys.Clock.sleep(.{ ns: 5000000 })` immediately after `persist` in
`accept_value` and after `sync` in `save_chosen`. Add `std.sys.Clock` to
the needs of those functions and `promote`. Repeat the 32-write command
with that binary. Both policies pay the delay on accepts. Quorum also
pays it on chosen extents. This isolates added wait time at those two
points only. It omits network filesystem metadata, throughput, contention,
correlated failures and index latency. There is no delay switch in the
shipped server.

| Writes | Link | Seed | Policy | ACK/s | Drained/s | p50 / p95 / p99 | Peak events / MiB / ms | End events / MiB / ms | Drain ms | RSS | Retry counts |
|---:|---|---:|---|---:|---:|---|---|---|---:|---:|---|
| 32 | off | 37 | O | 228.2 | 228.2 | 39.2 / 59.8 / 61.1 | 0 / 0 / 0.0 | 0 / 0 / 0.0 | 0 | 9.41 | 0 |
| 32 | off | 37 | Q | 107.3 | 107.1 | 91.9 / 143.3 / 163.5 | 5 / 0.3125 / 71.0 | 5 / 0.3125 / 0.0 | 2.6 | 10.73 | 0 |
| 32 | off | 38 | Q | 111.1 | 110.9 | 85.6 / 114.1 / 121.3 | 5 / 0.3125 / 36.3 | 5 / 0.3125 / 0.0 | 2.8 | 10.91 | 0 |
| 32 | off | 38 | O | 244.1 | 244.1 | 38.1 / 53.4 / 53.6 | 0 / 0 / 0.0 | 0 / 0 / 0.0 | 0 | 8.55 | 0 |
| 32 | slow | 37 | O | 69.3 | 69.3 | 138.8 / 194.7 / 205.3 | 0 / 0 / 0.0 | 0 / 0 / 0.0 | 0 | 9.67 | 0 |
| 32 | slow | 37 | Q | 110.6 | 68.5 | 91.9 / 120.3 / 137.7 | 80 / 5 / 893.0 | 80 / 5 / 722.0 | 888.0 | 10.69 | 0 |
| 32 | slow | 38 | Q | 102.9 | 69.1 | 94.0 / 135.1 / 135.2 | 80 / 5 / 758.7 | 80 / 5 / 675.7 | 758.7 | 11.33 | 0 |
| 32 | slow | 38 | O | 71.1 | 71.1 | 137.2 / 178.3 / 190.1 | 0 / 0 / 0.0 | 0 / 0 / 0.0 | 0 | 8.75 | 0 |

With the constrained link, quorum median latency rose to 92–94 ms
and the ACK rate fell to 103–111 events/s. Including drain, the two
policies were close at 68–71 events/s.

## What to try next

First measure a sequential, segmented voter log. Store the accepted
value once, group stable writes, and let the next vote certify the
previous chosen boundary. Reclaim a segment only when the catalog and
a durable ballot checkpoint cover it. This can remove duplicate syncs
and shift compression off the vote path. Test each crash boundary before
relying on it. Separately, publish multiple complete groups per immutable
object to amortize verification and CAS. Bound the flush age as well as
the bytes, then measure the extra recovery window. For history beyond
local disk capacity, move immutable index pages to object storage with
a bounded local cache. Measure cold subject checks and replay before
choosing a cache size.
