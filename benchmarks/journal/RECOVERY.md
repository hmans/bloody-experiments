# Where does warm R3 recovery spend its time?

For the next experiment with Odin and binary suffixes, see
[Binary voter journals](BINARY.md). The current build also needs mise for Odin.

**Blood's padded lead over default Rust came mainly from writing the
certified suffix. Its lead over default Go came mostly from decoding.**
Both leads depend on the input and codec. These are warm single-voter
results on one busy Mac on 2027-01-02. They say little about cold storage,
index rebuilds, network recovery or language performance in general.

* **Padded.** Blood took 3.55 ms per file, Rust 4.85 and Go 16.05.
  Blood and serde_json decoded in about 1.26 ms each. Suffix encoding
  took 1.03 vs 2.36 ms, despite Blood spending more on apply (0.28 vs
  0.04 ms, including its accept clone). Swapping only the Rust encoder
  brought replay to 2.80 ms and beat Blood in eight of nine rounds.
  Swapping only the decoder took 4.22 ms. Go spent 8.63 ms decoding
  and 4.20 encoding. Its decoder swap cut replay to 9.78 ms.
* **App batches.** Default Rust led Blood in seven rounds, with medians
  of 0.200 vs 0.267 ms. Blood beat default Go and two-way Go Sonic
  in every round. The absolute gaps are small and phase probes matter
  at this scale. Switching both codecs did not consistently help Rust.
* **Wide chat batches.** Default Rust beat Blood in all nine rounds
  (12.32 vs 21.39 ms), saving time on both decode and encode.
  Rust with sonic-rs took 9.01 ms. Most of that extra gain came from
  decode alone (9.62 ms total). Default Go took 26.56 ms. Go Sonic
  with both swaps edged Blood in seven rounds (20.97 ms median), but
  their ranges overlap and the within-process p50 slightly favors
  Blood. The Go decoder swap alone reached 20.66 ms. The encoder
  swap alone showed no clear improvement.
* **Same bytes on disk.** Blood took 5.42× as long for chat as for flat
  in the median paired round (4.69–10.31×). Read and framing stayed
  close. Decode rose from 1.69 to 11.69 ms and encode from 0.90 to
  8.58 ms. Both files requested about 11.1 MiB per recovery through
  the observed allocator calls. This points to string handling in the
  JSON paths. It does not isolate a particular escape or CPU instruction.
  On chat, both optimized builds used more peak RSS than their defaults.
* **Noise.** Median paired probe changes ranged from −11.7% to +19.7%
  across reader/case combinations and −3.7% to +5.2% on chat. One
  padded default Rust run averaged 20.77 ms. One chat Blood run
  averaged 44.61 ms. Neither was excluded. Use broad differences and
  the one-sided swaps to interpret the phase estimates.

## Reproduce

On the same Apple M4 Max as [the original experiment](README.md), macOS
27.3.1 (26C91), Python 3.14.7, Blood 0.0.30 (#76630ce8, release), Go
1.27.4 and Rust 1.99.0 (Cargo release). Run from the repository root with
these toolchains and Xcode command line tools. The local suite uses Darwin
arm64 interposition and stays outside CI.

```sh
./setup.sh --blood-only
benchmarks/journal/build.sh --recovery
python3 benchmarks/journal/recovery.py --check
python3 benchmarks/journal/recovery.py > .context/recovery.csv
python3 benchmarks/journal/summarize.py < .context/recovery.csv
```

The [raw results](recovery.csv) contain all 324 comparisons, including slow
runs. The summary checks the full schedule, file identities and phase sums.
A development pilot stopped when review changed the build and schedule.
It used fixed case order and linked Sonic into default Go. The entire
measurement series below uses the revised design.

## Workloads

[The generator](recovery.py) creates one file per case with the Blood
writer from PR #13. All readers open the same path for that case. The
harness checks the file bytes after each comparison. Each file has an
R3V3 snapshot and one R3D3 transition per batch. Ballot 3 accepts each
batch and certifies its predecessor. Tips are synthetic counters.

* **app** follows [decide](../../bloodychat/chat.blood) in eight rooms.
  Each creator joins in the same batch, a second actor joins, members
  alternate 21 short posts with distinct IDs, then one leaves. This gives
  192 batches and 200 facts. Posts include multiple scripts, emoji,
  newlines, quotes and backslashes. Seed 42.
* **padded** repeats PR #13 case 2, 48 batches × 32 messages of 4,096
  bytes, mostly ASCII padding. The file is 6,373,673 bytes.
* **chat** stresses string processing with 192 × 64 events. Seed 13
  selects room, actor and multilingual text, with random hex IDs.
  Some posts add reply metadata, mentions and attachment objects with a
  base64 preview of 384 pseudorandom bytes. Payloads span 98–1,752 bytes
  (median 184, p95 947). These extensions and wide batches are synthetic.
  This stream does not enforce room membership.
* **flat** takes chat and replaces each payload with ASCII x characters,
  matching each *encoded* string length, subjects, batch sizes, frame
  boundaries and total bytes. Decoded strings become longer. The control
  changes escapes, Unicode and entropy together. The number of backslash
  bytes in encoded payload strings goes from 487,192 to zero.

The actual journal decoder sees a nested array of typed writes, each
with a subject and a **string** payload. As in [the app journal](../../bloodychat/journal.blood),
the event JSON sits inside that string. Metadata and attachments are real
objects and arrays in the inner JSON only. Recovery unescapes the payload
and escapes it again for the suffix. It never parses the event, decodes a
preview or projects room state. Flat strings are legal R3 payloads.

## Equivalent work and differences

Blood uses production [read_votes](../../bloodstream/votes.blood). Go uses
encoding/json/v2 and Rust uses serde_json 1.0.158. The suffixes
`-decode`, `-encode` and `-both` select the journal decoder, the certified
batch encoder, or both from Go Sonic v1.16.0 or Rust sonic-rs 0.5.13.
The module and Cargo locks pin dependencies. Default builds exclude both
optimized libraries. Go checks the native Sonic backend, enables case
sensitivity, string copying and validation, and explicitly checks UTF-8
because Sonic can replace invalid bytes. Rust uses safe typed deserialization
into owned Strings. All paths return an owned vote, encoded suffix strings
and a separate tip. Blood clones accepted writes, Rust moves them and Go
retains references to decoded values. Go also copies encoded bytes into
strings. These costs stay in the comparison.

Before timing, every plain and profiled binary must match Python's complete
expected vote, including each ordered suffix payload byte for byte, the
open accept and separate tip. Production `verify-local` also checks a
fresh copy against expected record, subject and payload byte counts.
The [fault suite](check.py) runs the nine plain readers on cross-writer
files, torn tails, bad checksums, malformed JSON, missing fields, invalid
UTF-8, symlinks, bounds and illegal transitions with valid checksums.
Go now checks required snapshot record fields too. One tested divergence
remains. Go Sonic decoding accepts duplicate tip keys and takes the last
value. All other decoders reject the frame. The test records this explicitly.
The comparators target current generated R3V3/R3D3 files. They have no
legacy support or guarantee of parser parity on arbitrary input.

## Reading the numbers

Nine serial rounds rotate all nine readers through every position once
per case. Case order rotates too (two or three visits per position).
Each comparison starts separate plain, profiled and allocation processes.
Plain runs first in five rounds and second in four. Allocation runs last.
Each process reads the file 24 times with a warm filesystem cache. No
cache eviction, CPU pinning or isolation from other work on this host.

* **Plain** is the median of nine loop times divided by 24, in ms per
  recovery. Range is min–max. **× Blood** is the median within-round
  time ratio, lower is faster. First and p50 summarize the first and
  median individual replay in each process. They include first-use
  codec setup inside replay, including possible JIT work. Process launch
  and final printing are outside the loop. The loop includes between-read
  cleanup. Peak RSS covers the entire plain process.
* **Read** includes open, stat and bounded reading. **Frame** covers header
  checks and CRC32C. **Decode** constructs typed snapshots and deltas.
  **Apply** includes voting rules, state updates and Go's explicit field
  checks. Derived decoders do some validation during decode. **Encode**
  covers suffix JSON generation, subtracted from apply. **Other** is
  the remaining profiled loop time, including uncharged destruction,
  loop and timer costs and deferred close in Go and Rust. Blood closes
  during read. Allocation, destruction, scheduling and GC can also occur
  inside phases.
* Phase columns are independent medians in ms per replay. The
  [instrumented Blood copy](instrument.py) adds clocks to the staged
  reader. Go build tags and Rust features switch the clocks on. **Δ %**
  is the median paired change in total time from plain to profiled.
  Separate processes can give negative deltas. Use these as a check on
  timing noise and probe effects. Phase sums need not match plain time.
* **Allocation diagnostics** are separate from timing. Counts and MiB
  divide totals by 24. For Blood and Rust the [dyld probe](alloc.c)
  counts process-wide malloc/calloc/realloc requests and free/realloc
  releases. MiB in is requested size, MiB out is allocator-rounded
  malloc_size, which can exceed requests. Startup, printing and runtime
  activity count. Internal arena operations and direct mappings can be
  invisible. Go uses runtime.MemStats deltas around the loop through
  elapsed-time printing. MiB in is TotalAlloc growth and MiB out deducts
  the change in HeapAlloc. GC cycles are per process. These are different
  accounting systems. Compare within a runtime and avoid inferring live
  memory or time spent allocating from these totals.

## Results

### app (53,835 bytes)

| Reader | Plain ms | Range | × Blood | First | p50 | Read | Frame | Decode | Apply | Encode | Other | Δ % | RSS MiB |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| blood | 0.267 | 0.207–0.455 | 1.00 | 0.324 | 0.217 | 0.044 | 0.008 | 0.138 | 0.017 | 0.059 | 0.009 | +16.9 | 2.2 |
| go | 0.356 | 0.321–1.465 | 1.56 | 0.449 | 0.314 | 0.034 | 0.007 | 0.214 | 0.019 | 0.098 | 0.022 | +1.9 | 9.9 |
| rust | 0.200 | 0.182–0.352 | 0.76 | 0.305 | 0.179 | 0.027 | 0.006 | 0.122 | 0.017 | 0.041 | 0.020 | +13.3 | 2.5 |
| go-both | 0.346 | 0.302–0.655 | 1.39 | 0.492 | 0.267 | 0.048 | 0.007 | 0.168 | 0.023 | 0.122 | 0.024 | +10.9 | 12.1 |
| rust-both | 0.253 | 0.181–0.355 | 0.83 | 0.408 | 0.172 | 0.026 | 0.011 | 0.116 | 0.016 | 0.057 | 0.020 | +16.2 | 2.8 |
| go-decode | 0.328 | 0.289–0.654 | 1.26 | 0.443 | 0.248 | 0.035 | 0.007 | 0.172 | 0.022 | 0.098 | 0.023 | +14.6 | 11.3 |
| rust-decode | 0.180 | 0.163–0.299 | 0.65 | 0.242 | 0.159 | 0.030 | 0.011 | 0.102 | 0.016 | 0.042 | 0.018 | +19.7 | 2.5 |
| go-encode | 0.401 | 0.358–1.851 | 1.67 | 0.533 | 0.335 | 0.058 | 0.008 | 0.254 | 0.024 | 0.127 | 0.023 | +10.9 | 10.9 |
| rust-encode | 0.251 | 0.191–0.776 | 0.92 | 0.313 | 0.189 | 0.030 | 0.006 | 0.124 | 0.016 | 0.054 | 0.019 | -5.0 | 2.7 |

### padded (6,373,673 bytes)

| Reader | Plain ms | Range | × Blood | First | p50 | Read | Frame | Decode | Apply | Encode | Other | Δ % | RSS MiB |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| blood | 3.546 | 2.770–8.386 | 1.00 | 4.308 | 3.454 | 0.563 | 0.345 | 1.264 | 0.276 | 1.026 | 0.008 | +7.9 | 20.5 |
| go | 16.047 | 12.087–22.014 | 4.72 | 16.144 | 15.559 | 1.093 | 0.800 | 8.630 | 0.044 | 4.201 | 0.019 | -0.3 | 40.0 |
| rust | 4.849 | 4.253–20.774 | 1.42 | 5.745 | 4.248 | 0.625 | 0.403 | 1.267 | 0.040 | 2.361 | 0.014 | -7.4 | 22.0 |
| go-both | 10.396 | 7.537–15.898 | 2.82 | 11.584 | 9.514 | 1.212 | 0.834 | 5.037 | 0.054 | 4.221 | 0.026 | -5.2 | 49.6 |
| rust-both | 2.649 | 2.268–4.901 | 0.68 | 3.873 | 2.165 | 0.516 | 0.371 | 0.985 | 0.032 | 0.554 | 0.011 | -4.1 | 24.7 |
| go-decode | 9.784 | 8.975–18.628 | 2.94 | 10.416 | 9.187 | 1.060 | 0.760 | 3.981 | 0.049 | 3.954 | 0.020 | -0.7 | 51.3 |
| rust-decode | 4.219 | 3.941–5.635 | 1.12 | 4.779 | 4.097 | 0.560 | 0.384 | 1.055 | 0.037 | 2.130 | 0.012 | +2.2 | 22.2 |
| go-encode | 13.786 | 11.627–27.887 | 3.97 | 18.311 | 12.774 | 0.907 | 0.718 | 7.223 | 0.042 | 3.019 | 0.017 | -11.7 | 44.7 |
| rust-encode | 2.803 | 2.302–3.743 | 0.83 | 5.189 | 2.613 | 0.594 | 0.396 | 1.180 | 0.035 | 0.586 | 0.011 | -0.2 | 23.3 |

### chat (5,545,275 bytes)

| Reader | Plain ms | Range | × Blood | First | p50 | Read | Frame | Decode | Apply | Encode | Other | Δ % | RSS MiB |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| blood | 21.385 | 18.756–44.606 | 1.00 | 26.070 | 20.027 | 0.582 | 0.374 | 11.692 | 0.529 | 8.584 | 0.033 | -0.8 | 13.6 |
| go | 26.559 | 24.210–29.891 | 1.14 | 32.310 | 25.657 | 1.002 | 0.641 | 16.737 | 0.092 | 7.890 | 0.035 | +0.4 | 36.7 |
| rust | 12.322 | 11.110–15.812 | 0.54 | 14.069 | 11.898 | 0.542 | 0.381 | 8.010 | 0.327 | 3.855 | 0.038 | +1.3 | 15.5 |
| go-both | 20.965 | 16.794–27.276 | 0.84 | 21.766 | 20.378 | 1.025 | 0.695 | 10.678 | 0.094 | 8.469 | 0.038 | +5.2 | 47.2 |
| rust-both | 9.010 | 7.863–9.678 | 0.39 | 9.665 | 8.636 | 0.573 | 0.386 | 4.673 | 0.355 | 3.182 | 0.031 | +1.9 | 23.2 |
| go-decode | 20.656 | 16.728–25.330 | 0.97 | 21.877 | 19.454 | 1.114 | 0.713 | 11.275 | 0.087 | 9.447 | 0.040 | +2.6 | 46.2 |
| rust-decode | 9.623 | 8.574–11.187 | 0.41 | 10.938 | 9.127 | 0.581 | 0.400 | 4.414 | 0.328 | 3.843 | 0.038 | +0.3 | 15.4 |
| go-encode | 28.686 | 23.850–43.511 | 1.21 | 37.327 | 25.852 | 0.901 | 0.657 | 16.504 | 0.092 | 8.210 | 0.035 | -1.2 | 38.5 |
| rust-encode | 13.079 | 11.109–21.171 | 0.56 | 12.281 | 12.266 | 0.498 | 0.376 | 8.907 | 0.390 | 3.478 | 0.031 | -3.7 | 23.5 |

### flat (5,545,275 bytes)

| Reader | Plain ms | Range | × Blood | First | p50 | Read | Frame | Decode | Apply | Encode | Other | Δ % | RSS MiB |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| blood | 3.934 | 3.459–4.594 | 1.00 | 5.719 | 3.611 | 0.584 | 0.351 | 1.685 | 0.434 | 0.904 | 0.024 | -1.8 | 13.5 |
| go | 13.038 | 10.863–24.061 | 3.14 | 18.157 | 11.696 | 1.001 | 0.705 | 7.221 | 0.094 | 5.711 | 0.037 | -5.5 | 34.7 |
| rust | 6.151 | 5.307–7.875 | 1.53 | 6.859 | 5.986 | 0.538 | 0.392 | 2.046 | 0.303 | 2.547 | 0.038 | -3.0 | 21.6 |
| go-both | 12.267 | 10.463–18.604 | 2.95 | 13.466 | 11.363 | 0.965 | 0.769 | 6.588 | 0.103 | 4.834 | 0.050 | -1.3 | 47.4 |
| rust-both | 3.557 | 3.333–4.262 | 0.93 | 4.318 | 3.211 | 0.528 | 0.407 | 1.508 | 0.316 | 0.857 | 0.029 | +1.1 | 25.5 |
| go-decode | 11.844 | 10.342–21.764 | 2.95 | 13.642 | 11.081 | 1.036 | 0.705 | 6.375 | 0.096 | 5.389 | 0.036 | +4.4 | 47.7 |
| rust-decode | 5.799 | 4.962–7.476 | 1.47 | 8.629 | 5.215 | 0.669 | 0.423 | 1.644 | 0.365 | 2.793 | 0.035 | +3.0 | 20.6 |
| go-encode | 13.218 | 10.246–20.115 | 3.50 | 14.664 | 12.300 | 0.978 | 0.659 | 6.029 | 0.097 | 4.130 | 0.035 | -4.4 | 35.7 |
| rust-encode | 4.176 | 3.533–4.701 | 1.02 | 5.136 | 3.754 | 0.509 | 0.359 | 2.030 | 0.308 | 0.820 | 0.031 | +0.7 | 23.9 |

### Allocation diagnostics

| Case | Reader | Allocations | MiB in | Releases | MiB out | GC cycles/process |
|---|---|---:|---:|---:|---:|---:|
| app | blood | 100 | 0.10 | 99 | 0.12 | — |
| app | go | 2,901 | 0.23 | 1,749 | 0.13 | 1 |
| app | rust | 2,192 | 0.28 | 2,190 | 0.30 | — |
| app | go-both | 3,710 | 0.57 | 3,061 | 0.23 | 3 |
| app | rust-both | 2,392 | 0.43 | 2,390 | 0.47 | — |
| padded | blood | 2,744 | 22.57 | 2,743 | 25.84 | — |
| padded | go | 7,048 | 33.12 | 6,945 | 32.38 | 86 |
| padded | rust | 3,937 | 36.39 | 3,935 | 39.40 | — |
| padded | go-both | 6,933 | 34.88 | 6,852 | 33.92 | 65 |
| padded | rust-both | 4,083 | 29.25 | 4,081 | 31.65 | — |
| chat | blood | 926 | 11.08 | 925 | 11.66 | — |
| chat | go | 61,646 | 27.58 | 60,952 | 26.93 | 87 |
| chat | rust | 29,104 | 24.19 | 29,102 | 25.15 | — |
| chat | go-both | 52,102 | 31.53 | 51,362 | 30.54 | 71 |
| chat | rust-both | 28,796 | 27.44 | 28,794 | 30.21 | — |
| flat | blood | 962 | 11.07 | 960 | 11.65 | — |
| flat | go | 48,909 | 22.82 | 48,187 | 22.20 | 72 |
| flat | rust | 27,350 | 25.78 | 27,348 | 28.07 | — |
| flat | go-both | 52,102 | 31.75 | 51,342 | 30.73 | 70 |
| flat | rust-both | 27,104 | 27.76 | 27,102 | 30.49 | — |
