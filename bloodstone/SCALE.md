# Checkpoint recovery at 10 million aggregates

On an Apple M4 Max running macOS 27.3.1, the median of five fresh-process
fast opens was **18 ms**. Full recovery took **226.132 s**. The BST1 file
was **101,314,526,670 logical bytes** and **41,955,540,992 allocated
bytes** on local APFS. Only the extension's zero payloads were sparse.
Filesystem caches were left warm. This is a startup measurement for a
trusted immutable prefix. It does not measure a cold scan of 100 GB of
allocated media.

## Reproduce

After [workspace setup](README.md#try-it), run this opt-in experiment
from the repository root on macOS with APFS and at least 90 GiB free.

```sh
python3 bloodstone/scale.py
```

[The runner](scale.py) builds both programs with Blood 0.0.30 in release
mode, uses a temporary directory under `.context`, checks for at least
48 GiB free every 128 extension frames and removes the fixture on exit.
The run started with 107 GiB free. A fully allocated 100 GB file would
have left about 14 GiB free. The local run used the same steps in stages
while developing the runner. No large fixtures or benchmarks run in CI.

## Construction and verification

1. A [dedicated Blood fixture writer](../cli/stonefixture.blood) builds
   BST1 independently. Each stream has a unique key and a 4,000-byte
   payload filled with its stream number modulo 251. It computes the
   actual CRC32C checksums and backward links. It writes in roughly 1 MiB
   blocks and stable-syncs the completed file. It also prepares the headers
   and metadata for phase two. Both steps together took 36.45 s. This
   special-purpose builder bypasses commit checks and per-group syncs.
   Its time is separate from application write performance.
2. The fully written journal was 41,306,666,670 bytes. Full open took
   213.784 s. Replay compared all ten million keys, events, payloads,
   positions and revisions in 31.933 s. The driver checked 256 sampled
   loads, revisions and original retry receipts. Load p50/p99 was
   24.787/88.055 ms. Process peak RSS was 34.86 MiB.
3. The runner appends 60,000 transactions, each with a one-million-byte
   zero payload, to the last 60,000 streams in reverse order. It retains
   each header and all metadata. Darwin F_PUNCHHOLE releases aligned
   interior pages of the zero payloads. The extension took 26.81 s
   including final F_FULLFSYNC. Every logical byte belongs to a valid
   transaction. Full recovery checks the CRCs, links, expected revisions
   and uniqueness of keys before publishing the first checkpoint.
4. The [release driver](../cli/stonehistory.blood) measures the calls to
   open and checkpoint with a monotonic clock, including stable syncs.
   Each fast process asserts it restored position 10,060,000. The runner
   checks that verification leaves the journal length unchanged. Peak
   process RSS comes from wait4 and excludes filesystem cache.

## Recovery

| Process | Open time | Peak RSS MiB |
|---|---:|---:|
| Full recovery and publication | 226.132 s | 42.97 |
| Fast, no suffix, five processes | 37, 18, 18, 18, 15 ms | 37.86 max |
| Fast, then concurrent writes | 13 ms | 43.44 |
| Fast, 18,432 new transactions | 129 ms | 41.12 |

The 34,603,096-byte sidecar took 31 ms to publish after full recovery.
It stores 33 MiB of fixed indexes and 88 bytes of metadata and checksum.
Startup depends on suffix length and collision chains. Publishing the
first large checkpoint on a store grown from empty can additionally
require a full index rebuild. See [the trust and failure model](README.md#checkpoints).

The last process validated the suffix, then replayed every transaction.
Comparing the ten million original records took 34.653 s. For 256 sampled
untouched streams, load p50/p99 was 25.888/67.400 ms. It verified all
60,000 zero payloads and sampled their revisions and retries. It checked
each new write's key, position, event, revision and retry receipt, then
the final revisions and original seed receipts for the 256 updated streams.
It reached EOF after 10,078,432 transactions. Verification left the length
unchanged at 101,318,195,662 bytes.

## Concurrent writes

64 native writers each waited for their previous acknowledgement. Each
case used 64 different existing streams immediately before the sparse
extension's streams. A preflight checked their initial revisions. The
queue allowed 64 requests and 8 MiB of encoded data. Each request added
one event with 64 payload bytes. The local cases ran first. The delayed
cases added a 20 ms sleep before every real stable sync. This models flush
latency only. It leaves reads and other filesystem operations local.

| Extra delay | Group limit | Commits | Commits/s | p50 ms | p99 ms | Groups / syncs |
|---|---:|---:|---:|---:|---:|---:|
| None | 1 | 1024 | 275.2 | 223.307 | 339.511 | 1024 / 1024 |
| None | 64 | 8192 | 7048.5 | 4.724 | 96.663 | 131 / 131 |
| 20 ms | 1 | 1024 | 36.8 | 1729.695 | 1879.029 | 1024 / 1024 |
| 20 ms | 64 | 8192 | 1857.2 | 29.199 | 94.264 | 129 / 129 |

Throughput covers the interval from start gate release to owner shutdown.
Nearest-rank latencies cover submission through response, including byte
admission, queueing and sync. Construction is outside the latency timer.
Each case ran once. Grouped cases used more commits to sample more flushes.
The trials have unequal durations and background load was uncontrolled.
Use the [earlier matched-count experiments](HISTORY.md) for additional
context. Peak writer RSS was below 64 MiB with these requests. Producer
buffers and allocator overhead can exceed that target with other inputs.
