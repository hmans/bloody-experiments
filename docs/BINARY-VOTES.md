# Binary voter journals in a three-process R3 cluster

**The 11.2× speedup for isolated warm journal replay did not carry over
to cluster restart.** Median time to a usable leader improved 1.20×
locally and 1.40× with synchronous object publication. Quorum restart
was 0.94× as fast. Both pairs agreed on direction in each mode. The
[isolated result](../benchmarks/journal/BINARY.md) was 53.9 to 605.2
files/s, about 17 ms saved per file at those rates. Three processes
recover concurrently. They also verify overlapping history, rebuild
indexes, sync new checkpoints and wait for an election. The first
election timer alone is 600 ms. Differences of hundreds of milliseconds
here cannot be attributed to that codec saving alone.

## Results under disk pressure

The [raw trials](../benchmarks/journal/cluster.jsonl) include all 15
completed runs of the final measurement series. Tables use the two
complete rounds in all three modes. Each cell is the median of two
runs per build, including the median of each run's nearest-rank batch
latency percentiles. Times are milliseconds from process launch.

| Mode | Codec | Load | Usable | Verified | Usable range |
|---|---|---:|---:|---:|---:|
| Filesystem | JSON | 496 | 975 | 1295 | 913–1036 |
| Filesystem | Binary | 442 | 812 | 1186 | 754–870 |
| S3 quorum | JSON | 620 | 1274 | 1639 | 1163–1385 |
| S3 quorum | Binary | 743 | 1361 | 1948 | 1171–1551 |
| S3 object | JSON | 1290 | 1891 | 2611 | 1509–2274 |
| S3 object | Binary | 700 | 1351 | 1730 | 1300–1403 |

All local starts had one voter reporting 12,288 and two reporting
12,224 before election. S3 starts reported 12,288 everywhere.
Every timed restart converged and replayed all 12,288 events exactly.

| Mode | Codec | ACK events/s | Drained events/s | Write p50 / p95 / p99 ms | Retries across both runs |
|---|---|---:|---:|---|---|
| Filesystem | JSON | 2588 | 2588 | 20.3 / 46.2 / 89.7 | 0 |
| Filesystem | Binary | 2266 | 2266 | 25.6 / 58.1 / 89.6 | 0 |
| S3 quorum | JSON | 1736 | 1736 | 29.6 / 76.4 / 148.5 | 1 unknown |
| S3 quorum | Binary | 2037 | 2036 | 28.7 / 57.3 / 92.1 | 0 |
| S3 object | JSON | 1778 | 1778 | 33.2 / 61.7 / 166.5 | 0 |
| S3 object | Binary | 890 | 890 | 37.5 / 150.0 / 562.6 | 2 unavailable, 2 unknown |

**Object writes regressed in both pairs.** Binary delivered 841–939
events/s versus 1485–2071 for JSON. The p99 includes retries and
re-election time. Treat this as a regression signal to repeat on a quiet
disk. Quorum gained 17% in median ACK rate. Filesystem lost 12% with
opposite directions in the two pairs. The same full sync, replication,
history encoding and S3 publication costs remain. These small samples
do not establish a general write speedup or isolate the cause of the
object slowdown.

| Mode | Codec | Journal MB/voter | Peak RSS MiB publish / restart | Peak slots behind | Max lag ms | Drain ms |
|---|---|---:|---|---:|---:|---:|
| Filesystem | JSON | 5.55 | 6.6 / 16.9 | — | — | — |
| Filesystem | Binary | 4.89 | 6.4 / 15.7 | — | — | — |
| S3 quorum | JSON | 5.56 | 6.0 / 15.7 | 1 | 24.3 | 1.7 |
| S3 quorum | Binary | 4.89 | 6.0 / 14.3 | 1 | 43.2 | 0.9 |
| S3 object | JSON | 5.55 | 5.8 / 15.0 | 0 | 0 | 0 |
| S3 object | Binary | 4.92 | 5.5 / 14.1 | 0 | 0 | 0 |

Journal size uses the middle of three file lengths after the crash.
RSS uses the largest per-process high water mark in each phase from
`wait4`. Restart includes verification. Binary saved about 12% of
journal bytes. Retries can add extra frames.

**Host limits.** The 926 GiB volume was nearly full. The driver sampled
1.18–1.85 GiB available after each publishing phase in the two complete
rounds. Before the next quorum binary trial, free space fell below
500 MiB and the driver stopped. The partial third round is excluded
from both sides. Local rates there were 957 and 1378 events/s, and the
unpaired JSON quorum load took 2549 ms. We did not run the optional
constrained link profiles on this volume.

During development a checkpoint ACK assertion failed without logging
the response. Four isolated checkpoint runs passed, including #15,
and the test now captures the ACK and voter states on failure. An
earlier integration run lost a publisher connection in the fairness
test. A preliminary #15 timing attempt lost a voter connection before
completing a trial. One upgrade replay assertion lacked response status.
The upgrade test now waits for convergence and checks leader status,
head and exact records. The final complete integration, quorum fault and
upgrade tests passed. The earlier failures remain unexplained. No pilot
timings enter the tables.

## What changed

Every voter uses the [#15 binary layout](../benchmarks/journal/BINARY.md#wire-contract)
for snapshots, transitions and recovered `r3.batch` records in memory.
The only live file is still `r3.json`. Its first four bytes are now
`R3VB`. Appends use `R3DB`. The client and public Blood APIs are unchanged.
Subjects and application payloads are UTF-8 strings. The codec copies their
bytes without interpreting event JSON. Same-ballot comparisons check every
ordered subject and payload. The same transition rules apply during JSON
upgrades and binary replay. See [upgrade and rollback](R3.md#stable-votes-and-checkpoints).

The wire protocol for clients and peers, JSON envelopes and manifests,
catalogs and the canonical write arrays inside history slots stay JSON.
The latter include local packs, quorum ring extents, loose S3 objects
and S3 packs. Existing compressed framing and binary directories and
indexes stay intact. Changing those slot bytes would also change CRC
chains, quorum anchors, immutable object keys and pack references.
That requires a separate migration and a way to verify overlaps across
formats. Recovery compares decoded batches at these boundaries.
Peer admission and recovery enforce the same subject and 900,000-byte
history bounds. For batches above 150,000 binary bytes they encode JSON
to check the exact limit. For smaller batches even six bytes per byte
fit, including the JSON syntax covered by the binary length fields.

## Method

The [opt-in driver](../tests/voter_cluster.py) uses the
[original seeded rich chat generator](../benchmarks/journal/recovery.py).
One publisher sends 192 sequential compare-and-append requests for
`room.>`, each containing 64 events. This gives 12,288 distinct positions
across 37 rooms in a single journal generation, with normal local
checkpoints and loose S3 history. The publisher pre-encodes the requests
and opens a fresh loopback connection per batch. Latency spans connection
through reply, including retries. Throughput counts acknowledged events.
Each trial uses three fresh voter directories, three release processes
and stable syncs on one Apple M4 Max running macOS 27.3.1. The host was
shared. The driver defaults to four pairs per profile with alternating JSON-first and
binary-first order. No sync probe or artificial disk delay was used.

Both S3 policies use the [loopback store](../tests/s3_link.py) with
conditional object writes and a fresh in-memory bucket per trial.
The link profiles add 2 ms per request with seeded ±0.5 ms jitter and
32 MiB/s shared across transfers. Catalog PUT application time determines
publication. Peak lag counts the largest acknowledged but unpublished
prefix gap at an ACK. Lag time is the longest positive interval from an
ACK to its publication. Drain ends when the final slot is published.
Quorum can ACK before publication. Object waits for publication.

After drain and convergence, the driver sends SIGKILL to all three,
waits for exit and checks each journal's size and format. The restart
clock starts immediately before launching the three processes.

* **Load** ends on the last startup banner, after recovery, index rebuild,
  checkpoint and worker setup. Each banner precedes that voter's election
  timer. An earlier voter can already be waiting for election. A banner
  can be one batch short while an accept is pending.
* **Usable** requires exactly one leader, all three at head 12,288 with
  next slot 193, and a successful leader info call. The driver polls
  with a 5 ms sleep between rounds.
* **Verified** includes replay through that leader and comparison of
  every sequence, subject and payload with the input in order.

These are warm filesystem restarts with retained voter disks. The S3
cases include cold history reads from the simulator. They do not measure
bucket-only restore, power loss, remote AWS performance or an undrained
quorum crash. The upgrade test separately blocks publication in quorum
mode. There is no estimate of concurrent publisher saturation here.

## Reproduce

Use the repository setup and build the UI assets first. Keep the #15 merge
commit available in Git. From the repository root run the following.

```sh
set -eu
export PATH="$PWD/.context/.blood/bin:$PATH"
(cd bloodychat/ui && npm run build)
src=$(mktemp -d "$PWD/.context/base.XXXXXXXX")
git archive b0a95f7821222707ebe7f22a14f4e9f57580bd88 | tar -xf - -C "$src"
cp bloodychat/assets.blood "$src/bloodychat/"
(cd "$src" && blood build bloodstreamcli.server.main --release -o ../base)
blood build bloodstreamcli.server.main --release -o .context/candidate
python3 -B tests/voter_upgrade.py .context/base .context/candidate
python3 -B tests/voter_cluster.py .context/base .context/candidate --rounds 2 --profiles local quorum object > .context/cluster.jsonl
```

Keep assertions enabled. Use five free ports above `GEORDI_PORT`.
The [isolated benchmark](../benchmarks/journal/README.md) stages the
#15 server and private codec independently. Both benchmarks stay outside CI.
