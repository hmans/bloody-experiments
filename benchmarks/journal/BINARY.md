# Binary voter journals on Apple silicon

**Binary changed warm replay substantially. Durable append still took
about 4 ms per batch with a full device sync.** On rich chat, Blood
went from behind both Rust JSON readers to first in all ten binary
rounds. Go and Odin finished close to each other. Their ranges overlap.

| Rich chat | JSON files/s | Optimized JSON files/s | Binary files/s | Binary p50 ms | Binary peak MiB |
|---|---:|---:|---:|---:|---:|
| Blood | 53.9 | — | 605.2 | 1.520 | 12.2 |
| Rust | 86.0 | 126.0 | 287.6 | 3.312 | 12.4 |
| Go | 42.8 | 56.3 | 208.6 | 4.597 | 30.4 |
| Odin | 35.1 | — | 204.0 | 4.696 | 16.0 |

* **Rich chat.** Binary saved 11.8% on disk. Median replay throughput
  increased 11.2× for Blood, 3.3× for Rust, 4.9× for Go and 5.8× for
  Odin relative to their default JSON paths. Against the optimized
  JSON medians the gains were 2.3× for Rust and 3.7× for Go. This fits
  [the earlier profile](RECOVERY.md), where Blood spent much of the
  time decoding and re-escaping rich text.
* **App.** Binary saved 26.3%. Blood and Odin replayed at median rates
  of 24,173 and 19,386 files/s, ahead of Rust at 13,855 and Go at
  10,110. These are small absolute gaps. One Blood process fell to
  1,101 files/s. It led the binary group in seven rounds.
* **Padded.** The binary file was only 0.7% smaller. Even here, median
  throughput improved 2.6–4.1× over default JSON. File size alone cannot
  explain that gain. Blood led in six rounds and its p50 of 1.095 ms
  was close to Rust's 1.121 ms. Go and Odin took 2.567 and 2.979 ms.
* **Durability.** Rich chat binary medians spanned 226–233 batches/s.
  Every implementation's append range overlaps the others in all three
  workloads. These runs do not establish an append winner. With no
  unsynced control they cannot attribute a precise fraction to sync.

See the [full results](#full-results) for first calls, latency tails,
ranges, RSS and file sizes. These comparisons cover one implementation
per binary path on one busy Mac.

## What changed

This is a local benchmark in a disposable directory. The product at #15 used JSON. See the
[production follow-up](../../docs/BINARY-VOTES.md) for the R3 rollout. The experiment keeps the R3 vote and
durability rules but uses a separate file, `r3.bin`. It changes **both**
the journal codec and the recovered representation of a certified batch.
Each implementation decodes all writes into owned fields, then builds
a new binary batch for each certified or learned suffix record. Event
payloads remain opaque UTF-8 strings. No code in the timed binary path
parses, escapes or generates JSON, including when it compares two accepts.

The [PR #14 workloads](RECOVERY.md#workloads) are unchanged. The SHA-256 digest
of each JSON file matches [PR #14](recovery.csv). App has 192 mostly
single-event batches and 200 facts. Chat has 192 batches of 64 multilingual
events with quotes, metadata and attachments. Padded has 48 batches of
32 mostly ASCII messages of 4,096 bytes. The earlier flat case matched
escaped lengths, which would give it larger binary payloads than chat.
We use padded as the low-escaping control.

### Wire contract

One snapshot, then up to 256 transitions. Unsigned integers are little
endian with no padding. The maximum file size is 8 MiB.

| Item | Fields in order |
|---|---|
| Frame | Four magic bytes, u64 frame offset, u64 body length, u32 body CRC32C, u32 CRC32C of the preceding 24 bytes, body |
| Blob | u32 byte length, bytes |
| Text | Blob containing valid UTF-8 |
| Vector | u32 count, elements |
| Write | Text subject, Text payload |
| Batch | Vector of Write |
| Record | u64 sequence, Text subject, Blob payload |
| Snapshot `R3VB` | u8 quorum (0 or 1), u32 tip, Text group, Text epoch, u64 id, u64 promised, u64 accepted, u64 slot, Batch value, Vector of Record suffix, u64 base |
| Transition `R3DB` | u64 promised, u64 through, u32 tip, Batch accept, Batch learn |

A new suffix record has subject `r3.batch` and the encoded Batch as its
payload. A snapshot preserves existing record payloads as bytes. The
decoder consumes exactly one body, checks lengths against remaining
bytes and limits each vector to 65,536 entries and the number of minimum
size elements that fit. It rejects arithmetic overflow, an invalid
header, a zero or impossible size, the wrong kind or offset, a bad
checksum and a malformed complete body. A short final header or an
incomplete body behind an otherwise valid header ends replay at the
previous frame. A complete snapshot is mandatory.

The transition rules follow [advance_vote](../../bloodstream/votes.blood).
A higher promise retains the open accept. Repeating an accept at the same
ballot requires the same value. Certification consumes the open value at
the matching slot and ballot. A learn can supply the next value, including
after certification in the same delta. The vote retains the snapshot tip.
Replay also returns the last transition tip. The benchmark supplies the
through count, accepts at ballot 3 and uses synthetic increasing tips.
It stops at a generation boundary. There is no rotation, replication,
index rebuild, application projection or crash simulation.

## Reproduce

Run on macOS arm64 with the Xcode command line tools, mise, Go 1.27.4,
Rust 1.99.0 with Cargo, and Python 3.14.7 with assertions enabled.
The build pins Blood 0.0.30 and runs
`mise x odin@dev-2026-11a -- odin build` with `-o:speed -microarch:native`.
It uses Blood release, Go's normal optimized build and Cargo release
with the locked dependencies. No build disables bounds checks. The probes depend on Darwin dyld interposition. Run these
commands at repository root on a local disk. Keep other work off the
host if possible. These checks and measurements stay outside CI.

```sh
./setup.sh --blood-only
benchmarks/journal/build.sh --recovery
python3 benchmarks/journal/check_binary.py
python3 benchmarks/journal/compare.py > .context/comparison.csv
python3 benchmarks/journal/report.py < .context/comparison.csv
python3 benchmarks/journal/allocations.py > .context/allocations.csv
```

[The independent Python encoder](oracle.py) builds every expected byte
including both checksums using a table generated from the reflected
Castagnoli polynomial. It derives the expected suffix and open accept
directly from the input. [The checks](check_binary.py) compare the
snapshot and complete journals from every binary writer with the oracle
and read every writer with every reader. They compare the re-encoded
vote and separate tip, including nonempty snapshots and learn, promise
and conflict cases. The JSON matrix includes the optimized variants and
a separate production server verifies each writer's test file. The
original JSON server cannot consume binary files.

The [probe](probe.c) traces positional writes, full vs barrier sync,
ordinary fsync and close. Checks cap writes at 32 bytes, inject EIO after
a partial write and fail a full sync after the bytes have landed. A
failed operation must stop the writer. Tests also cut every byte of a
snapshot and a final transition, damage checksums, recompute checksums
over malformed bodies, and exercise symlinks, size limits and transition
counts. These are compatibility tests for the specified schema. The JSON
libraries differ outside that schema, for example on duplicate keys
and unknown fields. Odin uses the strict core JSON tokenizer, checks
escapes before unquoting, and emits compact strings directly. It accepts
literal schema keys. Only the staged Blood benchmark adds overflow guards
to JSON replay. The product sources and server are unchanged.

## Measurements

* The Mac was an M4 Max running macOS 27.3.1 (26C91) on 2027-01-02.
  Other work was active. Processes ran serially. For each workload a
  ten-round Williams design places each entry in each position once and
  each distinct ordered pair next to each other once. Workload order
  also rotates. All ten rounds are included. An earlier pilot stopped
  when review found different snapshot sync modes. These results use
  Blood's stable snapshot write for both formats.
* Each append process starts with the same typed input decoded before
  timing. It opens the existing file without following symlinks, gets
  its size, encodes one transition, frames it, writes at that offset
  until done, requests one full stable sync (`F_FULLFSYNC`) and closes.
  The timer includes the first codec call. Blood's production JSON path
  clones the accepted batch twice. The binary writer serializes the
  input directly. This measures the implementations as built.
* The runner checks the entire file against the oracle before starting a
  fresh replay process. Each of 32 iterations opens and reads the whole
  bounded regular file, checks framing and CRCs and recovers owned state.
  The first iteration has a warm file cache but a fresh runtime. After
  each latency sample, the process consumes the tip, slot, accepted
  ballot, sequence numbers and position-weighted lengths and middle bytes
  of suffix payloads and open writes. The runner checks the accumulated
  result. This sample catches missing work but cannot prove byte equality.
  A separate full verification runs every round. Round zero additionally
  cross-reads every implementation of the same format on each workload.
* Whole-loop throughput includes result consumption, timer overhead and
  cleanup such as arena resets. Latency ends when the operation returns,
  before result consumption. First, p50 and p95 are medians of the ten
  process values using nearest ranks within each process. Throughput
  shows the median and full range of process rates. Peak RSS from
  `/usr/bin/time -l` is the median process maximum, including startup
  and input loading. [Raw CSV](comparison.csv) includes every latency
  in nanoseconds, elapsed loop times, peak RSS, hashes and positions.
  [The report](report.py) audits the schedule and recomputes file hashes,
  rates and percentiles.
* Default Go uses encoding/json/v2 and Rust uses serde_json. The `-both`
  builds use Go Sonic or Rust sonic-rs for transition encoding, journal
  decoding and suffix encoding. The [one-sided profiles](RECOVERY.md)
  remain available. No profile timers or allocation probes run in the
  comparisons.

## Allocation and checksums

Blood stores strings up to 23 bytes inline. Rust constructs owned Strings
and moves the open batch into place. Go retains pointer fields for JSON
presence checks and copies binary suffix buffers into strings. Allocation
and garbage collection can affect latency and RSS. Odin copies fields
into a per-operation arena. It reserves 256 MiB of virtual address space,
commits pages on demand and zeros used storage on reset. It retains
temporary allocations until reset. Its standard UTF-8 validator scans
ASCII a byte at a time. Every reader validates write payloads as UTF-8.

[Separate diagnostics](allocations.csv) cover 24 binary replays per
process. On rich chat, the [malloc probe](alloc.c) observed about 526
requests (9.59 MiB) per replay in Blood and 25,162 (14.46 MiB) in Rust.
It counts process-wide malloc, calloc and realloc calls, including
startup and output. It can miss internal pools or direct mappings.
Free sizes include allocator rounding. Go's runtime counters recorded
50,705 allocations (19.95 MiB) per replay and 69 GC cycles in the whole
process. A separate Odin build sampled its arena cursor just before
reset, averaging 14.26 MiB used per replay. These counters measure
different things. Neither allocated bytes nor virtual reservations
measure peak resident memory.

All four optimized executables contain ARM `crc32cx` instructions
(checked with `otool -tv`). Blood uses `std.hash.crc32c`. Go uses
`hash/crc32` with the Castagnoli table and ARM64 dispatch. Rust's crc32c
crate uses three parallel streams on sufficiently large chunks. Odin
uses one running CRC over unaligned little-endian 64-bit loads and handles
the tail byte by byte with the ARM intrinsics. The algorithms, allocation
policies and UTF-8 validators differ. The measurements do not isolate
their individual contributions or establish a language ranking.

## Full results

### app · 192 appends

JSON 53,835 bytes, binary 39,654 bytes (26.3% smaller).

| Append | Format | batches/s | Min–max | First ms | p50 ms | p95 ms | Peak MiB |
|---|---|---:|---:|---:|---:|---:|---:|
| blood | JSON | 242.3 | 61.2–289.6 | 4.204 | 3.997 | 6.143 | 2.0 |
| blood | Binary | 234.1 | 197.0–290.1 | 4.396 | 4.040 | 6.085 | 2.0 |
| go | JSON | 238.3 | 154.0–278.3 | 4.093 | 4.019 | 5.999 | 5.8 |
| go | Binary | 252.5 | 174.0–292.6 | 4.499 | 3.999 | 5.532 | 5.6 |
| go-both | JSON | 236.9 | 62.4–294.1 | 4.728 | 4.030 | 5.744 | 6.4 |
| odin | JSON | 230.1 | 162.4–312.2 | 4.073 | 4.085 | 5.803 | 2.0 |
| odin | Binary | 232.5 | 172.9–313.0 | 4.124 | 4.042 | 5.994 | 2.0 |
| rust | JSON | 231.1 | 170.6–291.2 | 3.889 | 4.049 | 6.025 | 2.2 |
| rust | Binary | 236.6 | 98.5–305.8 | 3.870 | 4.031 | 6.163 | 2.1 |
| rust-both | JSON | 234.1 | 113.2–288.9 | 4.111 | 4.040 | 6.032 | 2.3 |

| Replay | Format | files/s | Min–max | First ms | p50 ms | p95 ms | Peak MiB |
|---|---|---:|---:|---:|---:|---:|---:|
| blood | JSON | 4,373.3 | 1,413.3–4,891.5 | 0.289 | 0.209 | 0.298 | 2.2 |
| blood | Binary | 24,172.6 | 1,100.8–28,360.4 | 0.089 | 0.032 | 0.063 | 2.1 |
| go | JSON | 2,874.5 | 762.3–3,208.2 | 0.457 | 0.317 | 0.552 | 10.2 |
| go | Binary | 10,110.3 | 3,303.4–12,827.6 | 0.112 | 0.073 | 0.200 | 9.6 |
| go-both | JSON | 2,857.6 | 716.5–3,525.1 | 1.096 | 0.278 | 0.744 | 13.4 |
| odin | JSON | 4,100.1 | 819.9–4,460.0 | 0.281 | 0.227 | 0.302 | 2.0 |
| odin | Binary | 19,385.6 | 3,956.7–23,152.0 | 0.086 | 0.044 | 0.086 | 1.9 |
| rust | JSON | 4,691.9 | 1,790.9–5,583.8 | 0.271 | 0.201 | 0.285 | 2.5 |
| rust | Binary | 13,855.4 | 3,732.7–20,330.4 | 0.119 | 0.052 | 0.138 | 2.4 |
| rust-both | JSON | 4,564.9 | 3,068.7–5,022.7 | 0.886 | 0.184 | 0.273 | 2.8 |


### padded · 48 appends

JSON 6,373,673 bytes, binary 6,329,185 bytes (0.7% smaller).

| Append | Format | batches/s | Min–max | First ms | p50 ms | p95 ms | Peak MiB |
|---|---|---:|---:|---:|---:|---:|---:|
| blood | JSON | 227.2 | 177.2–288.6 | 5.075 | 4.175 | 6.177 | 17.3 |
| blood | Binary | 236.4 | 137.0–285.9 | 4.194 | 4.023 | 6.093 | 16.4 |
| go | JSON | 224.8 | 162.9–275.1 | 4.865 | 4.139 | 6.290 | 25.1 |
| go | Binary | 229.7 | 152.4–311.0 | 4.657 | 4.055 | 5.789 | 24.6 |
| go-both | JSON | 228.2 | 150.4–297.8 | 4.395 | 4.080 | 5.894 | 25.9 |
| odin | JSON | 238.4 | 169.7–289.8 | 4.513 | 4.091 | 5.757 | 16.2 |
| odin | Binary | 240.1 | 159.7–287.0 | 4.188 | 4.049 | 5.746 | 16.1 |
| rust | JSON | 228.5 | 147.5–289.2 | 4.575 | 4.092 | 6.034 | 15.0 |
| rust | Binary | 239.1 | 203.0–285.4 | 4.486 | 4.053 | 5.324 | 14.8 |
| rust-both | JSON | 243.6 | 157.6–292.7 | 4.311 | 4.015 | 5.061 | 14.9 |

| Replay | Format | files/s | Min–max | First ms | p50 ms | p95 ms | Peak MiB |
|---|---|---:|---:|---:|---:|---:|---:|
| blood | JSON | 312.9 | 212.0–350.9 | 3.716 | 2.906 | 3.955 | 23.2 |
| blood | Binary | 820.2 | 318.5–968.5 | 1.919 | 1.095 | 2.054 | 24.3 |
| go | JSON | 90.4 | 41.9–94.9 | 12.761 | 10.875 | 12.617 | 40.3 |
| go | Binary | 371.0 | 201.7–419.0 | 3.546 | 2.567 | 3.448 | 38.1 |
| go-both | JSON | 124.0 | 66.3–139.2 | 9.353 | 7.535 | 13.258 | 52.5 |
| odin | JSON | 83.9 | 37.8–88.4 | 13.810 | 11.277 | 13.546 | 26.0 |
| odin | Binary | 309.8 | 210.1–326.7 | 4.168 | 2.979 | 3.829 | 19.8 |
| rust | JSON | 255.6 | 101.6–279.9 | 4.736 | 3.676 | 4.668 | 23.3 |
| rust | Binary | 748.9 | 322.3–956.8 | 2.250 | 1.121 | 1.962 | 24.1 |
| rust-both | JSON | 465.8 | 199.3–520.7 | 3.285 | 2.041 | 2.676 | 25.6 |


### chat · 192 appends

JSON 5,545,275 bytes, binary 4,893,230 bytes (11.8% smaller).

| Append | Format | batches/s | Min–max | First ms | p50 ms | p95 ms | Peak MiB |
|---|---|---:|---:|---:|---:|---:|---:|
| blood | JSON | 222.0 | 63.4–292.7 | 4.777 | 4.098 | 6.911 | 16.0 |
| blood | Binary | 226.2 | 150.2–275.7 | 4.763 | 4.023 | 7.031 | 15.3 |
| go | JSON | 226.2 | 187.8–283.1 | 4.651 | 4.096 | 6.038 | 23.1 |
| go | Binary | 233.2 | 109.4–299.2 | 4.623 | 4.063 | 6.146 | 23.2 |
| go-both | JSON | 226.2 | 118.1–276.8 | 4.846 | 4.039 | 7.437 | 24.1 |
| odin | JSON | 218.2 | 140.4–304.2 | 5.820 | 4.132 | 6.917 | 14.0 |
| odin | Binary | 231.8 | 173.5–284.9 | 5.259 | 4.092 | 6.200 | 14.0 |
| rust | JSON | 220.0 | 181.7–274.4 | 4.511 | 4.135 | 6.488 | 13.9 |
| rust | Binary | 227.8 | 55.1–299.9 | 4.533 | 4.173 | 6.330 | 13.3 |
| rust-both | JSON | 225.7 | 90.2–274.0 | 4.228 | 4.057 | 6.525 | 14.0 |

| Replay | Format | files/s | Min–max | First ms | p50 ms | p95 ms | Peak MiB |
|---|---|---:|---:|---:|---:|---:|---:|
| blood | JSON | 53.9 | 29.1–55.0 | 19.773 | 18.348 | 19.429 | 13.6 |
| blood | Binary | 605.2 | 543.1–685.5 | 2.421 | 1.520 | 2.115 | 12.2 |
| go | JSON | 42.8 | 35.5–43.8 | 24.549 | 22.706 | 27.078 | 36.3 |
| go | Binary | 208.6 | 72.6–230.3 | 5.624 | 4.597 | 6.104 | 30.4 |
| go-both | JSON | 56.3 | 46.8–60.6 | 18.695 | 16.542 | 22.618 | 45.9 |
| odin | JSON | 35.1 | 27.1–37.7 | 29.505 | 26.771 | 36.204 | 22.1 |
| odin | Binary | 204.0 | 169.7–212.1 | 5.803 | 4.696 | 5.644 | 16.0 |
| rust | JSON | 86.0 | 63.2–87.7 | 12.859 | 11.433 | 13.006 | 15.7 |
| rust | Binary | 287.6 | 152.0–304.7 | 4.482 | 3.312 | 4.259 | 12.4 |
| rust-both | JSON | 126.0 | 58.8–130.3 | 9.569 | 7.789 | 9.011 | 26.3 |
