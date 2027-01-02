# Aggregate reads and automatic checkpoints at 10 million streams

On this run a random single-event aggregate took **0.292 ms median,
1.502 ms p99** to load from the indexed prefix. The highest process
RSS was **46.30 MiB**, including 64 writers and automatic checkpoints.
Read [the operating instructions](README.md#aggregate-lookup-pages)
before enabling the index. It trades a blocking build and additional
disk space for fewer journal reads.

## Reproduce

After [setup](README.md#try-it), run on macOS with APFS and at least
90 GiB free under `.context`. This is a local release experiment outside CI.

```sh
python3 bloodstone/scale.py --lookup
```

The [runner](scale.py) uses the [same two-phase fixture](SCALE.md) on an
Apple M4 Max running macOS 27.3.1 with Blood 0.0.30. It requires 48 GiB
of remaining space while extending and before indexing. We ran the steps
in stages during development. The journal held 10 million 4,000-byte
seed payloads and 60,000 updates with one-million-byte zero payloads.
It occupied 41,955,540,992 allocated bytes for 101,314,526,670 logical
bytes. Only the extension's zero payloads were sparse. Full open validated
the journal before the first checkpoint. The runner removes its fixture.

## Index cost and limits

| Phase | Wall time | Peak process RSS |
|---|---:|---:|
| Full open, then initial checkpoint | 263.979 s + 0.511 s | 43.19 MiB |
| Index build including BSC2 checkpoint | 141.916 s | 40.70 MiB |
| Paired reads | 136.63 s | 39.42 MiB |
| Independent indexed reads | 14.45 s | 37.70 MiB |
| Concurrent writes including automatic checkpoints | — | 46.30 MiB |
| Reopen and verify updates | — | 35.70 MiB |

Each process reports peak RSS via wait4. Filesystem cache is outside this
metric. These workloads stayed under 64 MiB. The limit is a measurement
target, not a hard cap on caller buffers or returned histories.

The owner scans BST1 sequentially and writes one 16-byte entry per
expectation to a fixed bucket page. It holds a 512 KiB directory and
streams entries instead of retaining a table of ten million names.
The page file is 256 MiB (65,536 × 4 KiB). For prefixes smaller than
16 MiB, pages have eight slots and the file is 8 MiB. BSC2 adds 524,296
bytes to the checkpoint, bringing it to 35,127,392 bytes here. Allow
space for a second page file and checkpoint during replacement.

Each large page holds up to 256 expectations, including repeated
occurrences of a hot ID. Overflow disables skipping for that bucket.
An occupied page must match its checkpoint CRC and contain the cursor
link. The reader checks candidate frames and full IDs. Newer links
outside the indexed prefix are still walked even when the checkpoint
itself advances. Long suffixes, large histories and skew can all make
individual reads slower. No automatic publication rebuilds pages.

## Reads

The [Blood driver](../cli/stonehistory.blood) generated 1,024 distinct
IDs per case with a deterministic pseudo-random sequence. It alternated
which path ran first on each ID. The exhaustive path follows every
original bucket link, including after revision one. The optimized path
uses Bloom misses, lookup pages and the revision-zero stopping rule.
Both timed `load_all` through return. The driver checked complete events,
payloads, positions, revisions and empty misses outside the timer.

| Case | Exhaustive p50 / p99 ms | Optimized p50 / p99 ms |
|---|---:|---:|
| One seed event | 34.667 / 167.265 | 0.323 / 6.436 |
| Absent ID | 37.239 / 294.574 | 0.009875 / 3.510 |
| Seed plus one 1 MB update | 26.370 / 156.608 | 0.765 / 7.167 |

A separate fresh process used a different seed and 4,096 distinct IDs
per case, with no preceding exhaustive lookup for each request.

| Case | Optimized p50 ms | Optimized p99 ms |
|---|---:|---:|
| One seed event | 0.292 | 1.502 |
| Absent ID | 0.000417 | 0.000916 |
| Seed plus one 1 MB update | 1.587 | 19.398 |

Caches were left enabled and host load varied. The earlier 25.888 /
67.400 ms result used 256 regularly spaced IDs. The paired measurements
are a more direct comparison. Neither sample represents a cold device.

## Automatic publication under load

Four sequential cases each wrote 16,384 new transactions across 64
native writers with a 64-slot, 8 MiB queue. Each writer added 256
64-byte events to its own existing stream, one outstanding at a time.
Each case used 64 untouched streams and started with an untimed manual
checkpoint. The enabled cases used a deliberately short 2,048-event
threshold with the byte trigger disabled. Groups finish before the
threshold check. Both enabled cases published seven times.

| Extra journal delay | Automatic | Commits/s | p50 ms | p99 ms | Max ms | Journal syncs |
|---|---|---:|---:|---:|---:|---:|
| None | Off | 4136.8 | 5.507 | 229.530 | 269.425 | 274 |
| None | On | 3669.3 | 5.936 | 132.344 | 275.060 | 286 |
| 20 ms | Off | 2015.3 | 29.302 | 66.417 | 79.894 | 259 |
| 20 ms | On | 1921.8 | 28.961 | 89.112 | 116.330 | 258 |

Request latency includes admission, queueing, real journal sync,
any due checkpoint and receipt delivery. Throughput spans gate release
to owner shutdown. The 20 ms delay applies only to each real group
journal sync. Checkpoint file and directory syncs remain local.

| Extra journal delay | Owner pause p50 ms | p99 ms | Max ms |
|---|---:|---:|---:|
| None | 67.517 | 133.649 | 133.649 |
| 20 ms | 43.915 | 50.661 | 50.661 |

The observer times publication after the journal sync. The driver checks
that each timed attempt succeeded. With seven observations per case,
nearest-rank p99 equals the maximum. These are single trials. The lower
local request p99 with publication enabled does not establish a latency
benefit. See [failure handling](README.md#automatic-publication-and-failure-handling)
for the difference between a deferred checkpoint and a failed owner.

A fresh process restored position 10,123,506 and checked the remaining
2,030 transactions in **14 ms** including open and sync. It loaded each
of the 256 updated streams (257 events each) at 0.499 / 0.840 ms p50/p99.
The driver checked seed and update content, positions, revision order,
final revisions and all 65,536 update retry receipts. Verification left
the 101,327,605,710-byte journal unchanged.
