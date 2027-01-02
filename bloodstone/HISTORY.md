# Bloodstone with a ten-gigabyte history

These measurements predate [checkpoints and byte admission](SCALE.md).
Run from the repository root after [setup](README.md#try-it).

```sh
python3 bloodstone/history.py
```

This opt-in experiment needs at least 12 GiB free under `.context`.
The [runner](history.py) builds [the Blood driver](../cli/stonehistory.blood)
in release mode, uses a temporary directory, and removes the journal on
exit. CI only runs small tests.

## Fixture and verification

Apple M4 Max, macOS 27.3.1, local disk, Blood 0.0.30. The builder starts
with an empty store and submits 15,625 groups of 64 through `commit_group`.
Each of 1,000,000 distinct streams gets one BST1 transaction with a unique
key, an expected revision of zero and a 10,000-byte payload filled with
the stream number modulo 251. Each group gets a real stable sync. The
builder checks every receipt. The file is 10,127,666,670 bytes (decimal GB).
There is no sparse padding or precomputed index.

Separate processes build, verify, benchmark, reopen and verify again.
Each open includes full recovery, file sync and directory sync. Verification
streams the original million records and compares positions, revisions,
keys and complete events. It samples 256 untouched streams across the
history, times `load_all`, checks revisions and retries each original key.
Final verification also replays all 12,288 updates in journal order, checks
each writer's sequence and final revision, retries every update and the
original commands on updated streams, and checks EOF and unchanged length.
No verification work is included in commit timings.

## Writer workload

The same owner serves 1, 8 or 64 native writer threads. Each writer updates
its own existing stream with one 64-byte event per transaction and waits for
a reply before sending again. A 64-slot queue fits one request per writer.
Each case uses a fresh set of streams among the oldest 768. The cases run
on the same open store, local first, then delayed, increasing writer count,
limit 1 before 64. Each case commits 1,024 new transactions. Group size 1
uses the same queue and stable sync path. Limit 64 drains immediately
available requests. Every reported group performed a stable sync.

The delayed run sleeps for 20 ms immediately before **each real stable
sync**. This models extra flush latency only. Scheduler delay can exceed
20 ms. It does not model slow reads, bandwidth limits or network filesystem
semantics. The system cache was left enabled. There was no cache eviction
or exclusive control of background load.

Throughput uses elapsed wall time from opening the start gate to owner
shutdown after the last client releases its handle. Per-request latency
starts before `submit` and ends after the response. It includes validation,
admission, queueing, I/O, sync and reply scheduling. Request construction
is outside that interval. Percentiles use nearest ranks. Peak RSS comes
from `wait4` per process and includes threads and sample storage. The
writer peak covers all twelve cases. Filesystem cache is outside this
process metric. These are single runs. In particular, 64 writers issue
only 16 requests each, so a single long flush can dominate p99.

## Results with 64 queue slots

| Extra delay | Writers | Limit | Commits/s | p50 ms | p99 ms | Groups / syncs |
|---|---:|---:|---:|---:|---:|---:|
| None | 1 | 1 | 204.4 | 4.372 | 10.730 | 1024 / 1024 |
| None | 1 | 64 | 191.1 | 4.505 | 13.900 | 1024 / 1024 |
| None | 8 | 1 | 227.2 | 31.964 | 115.753 | 1024 / 1024 |
| None | 8 | 64 | 1915.7 | 4.065 | 8.266 | 132 / 132 |
| None | 64 | 1 | 246.2 | 248.237 | 420.889 | 1024 / 1024 |
| None | 64 | 64 | 10686.5 | 4.984 | 11.982 | 18 / 18 |
| 20 ms | 1 | 1 | 34.3 | 28.136 | 47.846 | 1024 / 1024 |
| 20 ms | 1 | 64 | 33.6 | 27.627 | 61.009 | 1024 / 1024 |
| 20 ms | 8 | 1 | 35.3 | 214.078 | 586.214 | 1024 / 1024 |
| 20 ms | 8 | 64 | 259.7 | 27.552 | 59.470 | 142 / 142 |
| 20 ms | 64 | 1 | 32.8 | 1826.849 | 3342.985 | 1024 / 1024 |
| 20 ms | 64 | 64 | 423.1 | 64.124 | 500.712 | 18 / 18 |

Building the seed fixture took 165.40 s after open. Allocation was
10,133,663,744 bytes. This includes real writes and stable syncs during
construction. Other local tests overlapped part of fixture creation.
They finished before the timed writer cases.

| Process | Open s | Seed replay s | Sample load p50 / p99 ms | Peak RSS MiB |
|---|---:|---:|---:|---:|
| Build | 0.033 | — | — | 7.80 |
| Initial verification | 18.544 | 6.079 | 2.270 / 7.895 | 6.84 |
| Writers | 14.959 | — | — | 11.14 |
| Reopen only | 19.505 | — | — | 6.86 |
| Final verification | 24.978 | 9.035 | 2.801 / 7.713 | 6.84 |

## Sustained delayed writes

After verification, a fresh process opened the same journal in 28.368 s.
Three more trials each used 64 writers, 64 slots, a group limit of 64
and 20 ms of added latency per stable sync. Each trial used 64 untouched
streams in the range 768–959. Each writer issued 128 commands, giving
8,192 commits per trial. Peak writer RSS was **11.70 MiB** across all
three trials, below the 64 MiB target for this payload and concurrency.

| Trial | Commits/s | p50 ms | p99 ms | Groups / syncs |
|---|---:|---:|---:|---:|
| 1 | 1502.4 | 31.838 | 110.854 | 147 / 147 |
| 2 | 1512.8 | 31.615 | 163.997 | 156 / 156 |
| 3 | 1733.1 | 30.578 | 86.712 | 140 / 140 |

Use the longer trials to estimate sustained grouped throughput. The
423.1/s and 1437.0/s results each cover only 1,024 requests and fewer
than 20 syncs. They cannot establish a causal effect of queue capacity.
The longer trials have no matching long ungrouped control.

A final process reopened the 10,134,556,246-byte journal in 26.949 s.
It replayed and compared the seed history in 7.315 s, then checked all
36,864 updates, including retries, revisions and EOF. It verified
1,036,864 transactions in total. Sample load p50/p99 was 3.157/16.125 ms.
Peak RSS was 6.88 MiB. Verification left the length unchanged.

## Queue sensitivity

An earlier run used 32 slots for 64 writers, the library default. The
same 10,127,666,670-byte seed history was generated separately and passed
full verification after all twelve cases. The benchmark preflight that
checks untouched revisions was added after this run. All groups performed
a sync. Smaller queues allow blocked producers to compete for admission,
so the long tails include possible starvation. Machine load and cache
state also varied between runs.

| Extra delay | Limit | Commits/s | p50 ms | p99 ms | Groups / syncs |
|---|---:|---:|---:|---:|---:|
| None | 1 | 121.9 | 212.157 | 3939.396 | 1024 / 1024 |
| None | 64 | 2538.5 | 7.999 | 273.412 | 16 / 16 |
| 20 ms | 1 | 34.8 | 930.222 | 17318.950 | 1024 / 1024 |
| 20 ms | 64 | 1437.0 | 31.634 | 156.013 | 19 / 19 |

At the time of this experiment, admission was limited by slot count only.
The 32-slot run built the fixture in 97.95 s, recovered in 11.15 s and
replayed the seed history with comparison in 7.74 s. Its writer peak was
10.86 MiB. A slot bounds request count. With maximum-size requests, 64
slots can retain about 64 MiB of encoded bodies alone, versus 32 MiB at
the default. Add 5 MiB for indexes, allocation overhead, in-flight work,
thread stacks and any producer-held buffers. There is no 64 MiB hard cap.
Long chains and saturated Bloom filters can still increase recovery cost.
