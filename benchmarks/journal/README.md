# A single R3 voter generation on macOS arm64

See [the four-language experiment](BINARY.md) for Odin, the binary snapshot
and transition codec, and side-by-side measurements against JSON. The current
local build also needs mise and Odin dev-2026-11a.

The durable append ranges overlap at every size. With one full device sync
per batch, these runs do not establish an append winner. Blood had the
highest median warm replay rate in all three cases. On the 6.37 MB file it
recovered 348 files/s, Rust 255 and Go 89. These results describe the three
implementations on this host. They do not predict cluster performance or
rank languages.

The [recovery follow-up](RECOVERY.md) measures where replay time goes,
including chat workloads, optimized JSON libraries and one-sided codec swaps.
The results and source counts below describe the original PR #13 checkout
at `1d87281`.

## Reproduce

Use a clone with the #15 merge commit `b0a95f7` available locally. The
build stages that commit's Blood packages and fixture server with
`git archive` to preserve the measured JSON implementation. For current
production results see [R3 cluster recovery](../../docs/BINARY-VOTES.md).

Run at repository root on Apple silicon with Xcode command line tools, Python 3,
Go 1.27.4 and Rust 1.99.0 (including Cargo). Install the pinned Blood toolchain
and leave the heavy checks and measurements local.

```sh
./setup.sh --blood-only
benchmarks/journal/build.sh --test
python3 benchmarks/journal/check.py
python3 benchmarks/journal/run.py > .context/journal.csv
benchmarks/journal/build.sh --costs
```

Use ordinary Python with assertions enabled. Keep other work off the machine
during timing. Use a disposable directory on the same local filesystem for
every writer (the scripts use `.context/journal`). The commands need no server
ports or credentials. The fault probe requires dyld interposition and the
Darwin arm64 ABI. Do not run these experimental writers on real journals.

## What runs

The [#15 implementation](https://github.com/hmans/bloody-experiments/blob/b0a95f7/bloodstream/votes.blood) stores one
R3V3 snapshot and up to 256 R3D3 transitions for voter 1, all within 8 MiB.
The Blood driver runs inside a temporary copy of the package so it can call
private functions. The build extracts `persist` from the current checkout,
renames the copy and makes its rotation branch fail. This keeps the actual
serializer, frame, write loop and stable sync. The original functions stay
intact for package tests and server verification. No product sources change.

* **Append** starts from a file initialized by production `replace_vote` in
  a separate process. All writers consume the same typed batches, decoded
  before the loop. Each iteration accepts one batch at ballot 3, certifying
  the preceding batch. The timer includes preparing that vote, opening
  `r3.json` read/write without creation or symlink following, getting its
  size, encoding the delta as JSON, framing, positional writes to completion,
  one full stable sync and close. Close errors are ignored as in production.
  The little-endian header holds magic, u64 offset, u64 body length, CRC32C
  of the body and CRC32C of the preceding 24 bytes. The tip is a synthetic
  increasing test value. The benchmark supplies the certified slot count.
* **Replay** opens and reads the whole bounded regular file without following
  symlinks, validates framing and both checksums, decodes JSON, applies the
  voting rules and re-encodes each certified batch into the recovered suffix.
  Blood calls production `read_votes`. The timer ends with the recovered vote
  and separate tip available. A fresh process replays the file 100 times
  immediately after append. This measures warm file-cache recovery. It omits
  index rebuild, checkpoint, rotation and the rest of `restore_r3`.
* These are sequential operations on one initialized voter. No client,
  replication, network, quorum ring or pack writes run in either timer.
  Inputs are deterministic room subjects and JSON message strings padded
  with ASCII text. The message strings are prepared in advance. All three
  implementations encode and decode the **journal JSON** inside the timers.
  Blood uses derived JSON, Go uses encoding/json/v2 and Rust uses serde_json.
  Buffer ownership, allocator, JSON and CRC implementations differ. The
  comparators cover the current typed format and generated workload. They
  do not implement legacy logs or promise identical parser behavior on
  arbitrary out-of-schema JSON.

## Evidence and limits

[check.py](check.py) independently builds frames in Python, compares the
entire file, cross-reads every writer with all three readers and runs the
server's `verify-local` on a copy. Tests include HTML-sensitive characters
and Unicode, missing fields, repaired checksums over invalid transitions,
learn, a stale ballot, header/body corruption, every cut of a snapshot and
final delta, file and frame bounds, transition limits and symlinks. A torn
last frame leaves the preceding vote intact. A complete invalid frame fails.
A fresh snapshot is mandatory. The writers assume a single fresh generation
per process and never resume an existing partial one.

The untimed probe observes pwrite, F_FULLFSYNC and close on the same descriptor,
rejects barrier or plain fsync in the trace and also forces 32-byte short
writes. Injecting EIO at full sync must fail the process with no timings and
no second append. The bytes may still be visible. Go directly requests
F_FULLFSYNC via x/sys/unix and Rust uses libc so neither can silently fall back.
This checks OS calls and error propagation. It cannot certify hardware behavior
on power loss. Timed runs use no instrumentation beyond clocks and
`/usr/bin/time -l`. Each timed file is compared byte for byte with the first
Blood file of its size. The writer's reader and production reader must recover
the exact ordered suffix, open accept, ballot, slot and separate tip.

## Results on 2027-01-02

Apple M4 Max, macOS 27.3.1 (26C91), internal APFS SSD on a busy development
machine with about 34 GiB free. Blood 0.0.30 (#76630ce8, --release), Go
1.27.4 (darwin/arm64 v8.0, default optimized build), rustc 1.99.0 (b940084d7,
Cargo release), Python 3.14.7. Dependency versions are locked alongside the
sources. No CPU pinning, cache eviction or device isolation.

| Case | Appends | Messages per batch | Payload bytes each | Final journal bytes |
|---|---:|---:|---:|---:|
| 0 | 192 | 1 | 96 | 45,007 |
| 1 | 128 | 8 | 1,024 | 1,111,716 |
| 2 | 48 | 32 | 4,096 | 6,373,673 |

[All runs](results.csv) include six serial permutations per size, each build
twice in each position. The tables show medians of six run-level values
and the throughput range. Throughput divides the count by elapsed time for
the whole loop including work between samples, excluding startup, input
decode and printing. One operation is a durable batch or a whole replay.
Latencies use nearest ranks within each run. With 48 appends p99 is the
maximum. Peak RSS covers the entire process including loading input and
runtime overhead. The benchmark checks file and state after timing.

### Append

| Case | Build | ops/s | min–max ops/s | p50 ms | p95 ms | p99 ms | peak MiB |
|---|---|---:|---:|---:|---:|---:|---:|
| 0 | Blood | 210.7 | 194.2–277.3 | 4.412 | 6.922 | 11.332 | 1.9 |
| 0 | Go | 214.8 | 50.5–240.8 | 4.351 | 6.824 | 8.892 | 5.7 |
| 0 | Rust | 205.8 | 176.9–239.7 | 4.430 | 7.487 | 11.052 | 2.0 |
| 1 | Blood | 154.1 | 120.6–217.1 | 5.349 | 13.150 | 26.045 | 4.9 |
| 1 | Go | 142.2 | 127.7–196.8 | 5.796 | 12.614 | 17.776 | 11.6 |
| 1 | Rust | 154.7 | 41.9–213.7 | 5.977 | 11.750 | 15.550 | 4.1 |
| 2 | Blood | 165.3 | 45.0–222.4 | 5.176 | 11.701 | 22.457 | 17.1 |
| 2 | Go | 192.4 | 102.5–226.8 | 4.776 | 8.310 | 12.863 | 25.0 |
| 2 | Rust | 185.7 | 106.2–201.6 | 4.934 | 8.117 | 16.845 | 15.0 |

### Replay

| Case | Build | ops/s | min–max ops/s | p50 ms | p95 ms | p99 ms | peak MiB |
|---|---|---:|---:|---:|---:|---:|---:|
| 0 | Blood | 8644.0 | 7645.2–9466.4 | 0.106 | 0.150 | 0.179 | 2.1 |
| 0 | Go | 3861.6 | 2357.1–4472.8 | 0.218 | 0.422 | 0.631 | 11.5 |
| 0 | Rust | 6468.6 | 5450.7–7421.1 | 0.134 | 0.220 | 0.284 | 2.3 |
| 1 | Blood | 1173.6 | 818.6–1354.4 | 0.732 | 1.543 | 1.837 | 6.6 |
| 1 | Go | 242.9 | 122.6–341.5 | 3.349 | 6.458 | 9.227 | 16.1 |
| 1 | Rust | 910.2 | 602.3–1073.0 | 0.951 | 1.742 | 2.122 | 7.8 |
| 2 | Blood | 347.9 | 273.5–368.7 | 2.809 | 3.243 | 3.700 | 24.4 |
| 2 | Go | 88.6 | 75.4–94.0 | 11.028 | 12.964 | 14.842 | 40.9 |
| 2 | Rust | 254.6 | 238.0–276.3 | 3.705 | 4.693 | 5.598 | 25.2 |

### Scatter and limitations

All measured runs completed. No slow runs were discarded. One small Go run,
one medium Rust run and one large Blood run fell to 50.5, 41.9 and 45.0
appends/s respectively, with p99 latencies of 421, 304 and 383 ms. The
timers cannot attribute those stalls to a particular layer. Replay also
varied, especially in the middle case. Six permutations balance position
within a case but cannot control background I/O or time trends across sizes.
The regular payload shape, allocation patterns and JSON libraries can all
affect the replay result. No CPU-only speedup is inferred.

### Build diagnostics

One wall-clock observation in seconds per command, with downloaded dependencies.
The edit changes the verification command string in a disposable copy.
Binary sizes are bytes on disk with each toolchain's default release symbols.

| Build | Binary | Fresh check | Edited check | Fresh build | Edited build |
|---|---:|---:|---:|---:|---:|
| Blood | 351,810 | 10.750 | 0.373 | 1.609 | 2.119 |
| Go | 3,799,634 | 8.579 | 0.141 | 7.090 | 0.413 |
| Rust | 622,784 | 9.073 | 0.303 | 10.641 | 0.970 |

Do not compare these as cold compiler timings. Each check/build uses a fresh
source directory. Go has an empty GOCACHE and Rust an empty target directory
for each pair. Blood refused a private store inside the checkout, so its
normal shared cache could reuse prior work, including the preceding check.
The checks also differ. Blood checks both packages, Go runs vet and Rust
runs cargo check. The Blood driver has 43 lines plus the reused production
code in [votes.blood](../../bloodstream/votes.blood) and related types.
Go and Rust have 211 and 205 lines including types, validation and the driver.
All write one frame per append and scan once on replay. The full journal and
reconstructed suffix both fit in memory. Those source counts exclude
libraries, generated code and the common harness.
