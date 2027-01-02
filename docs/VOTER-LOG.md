# R3 sequential voter log

R3V3 writes one new batch per normal vote. This replaces repeated local
suffix snapshots and removes a separate stable ring write per quorum group.
The [local checkpoint](R3.md#stable-votes-and-checkpoints) and
[quorum ring](DURABILITY.md#bounds-and-failure-behavior) still store copies
for replay. Quorum writes a compressed extent without an individual sync.
The log protects it until checkpoint or publication. Object mode already
had one normal sync and still requires S3 read-back and publication.

## Reproduce

Use the repository setup and build the UI to generate
`bloodychat/assets.blood`. Use the same Blood 0.0.30 toolchain and generated
asset file for both release servers. From this checkout on macOS arm64,
with the merge of PR #10 available locally, run the following in a fresh
scratch directory. The scripts need ten free consecutive loopback ports
starting at GEORDI_PORT. No credentials or external store are needed.

```sh
set -eu
export PATH="$PWD/.context/.blood/bin:$PATH"
mkdir -p .context/v2-src
git archive 8d60b69b9f3562a3b63ebd28f26d003abcbab688 | tar -xf - -C .context/v2-src
cp bloodychat/assets.blood .context/v2-src/bloodychat/
(cd .context/v2-src && blood build bloodstreamcli.server.main --release -o ../base)
blood build bloodstreamcli.server.main --release -o .context/candidate
python3 -B tests/voter_upgrade.py .context/base .context/candidate --legacy R3V2
python3 -B tests/voter_bench.py .context/base .context/candidate > .context/voters.jsonl
```

The opt-in upgrade test writes with the old server, stops all three
processes, recovers with the new server, appends, restarts again and
checks the entire sequence. In quorum mode it refuses all uploads so
recovery must use the old disk state. It passed for all three policies.

## Measurement

* Apple M4 Max, macOS 27.3.1, local APFS worktree. No external slow
  volume was accessible. Three separate voter processes share the same
  disk and CPU. The Python S3 emulator uses loopback with no added network
  delay or rate limit. Each trial starts with new directories and store.
* For each mode and delay, run base then candidate, then candidate then
  base. Each trial has one serial publisher, one revision-checked subject,
  224 groups of five deterministic 16 KiB hex payloads, 1,120 events and
  17.5 MiB of payload. A new TCP connection carries each commit. A single
  publisher prevents cross-request grouping. Verify all heads and the
  final physical slot. Both S3 modes cross two candidate byte rotations
  even on the voter with the 8 MiB limit. Local checkpoints trigger
  earlier rotations.
* Both release executables load the same test-only dynamic library,
  including at zero delay. Blood 0.0.30 on this target calls fcntl with
  F_FULLFSYNC or F_BARRIERFSYNC for its sync operations. The probe writes
  one byte to an unsynced trace file and sleeps 0, 5 or 15 ms before the
  real call. It counts a request once even if the runtime falls back to
  fsync. This includes durable file replacements and directory operations.
  No application code is patched. The added sleep can overshoot and does
  not model queue depth, throughput limits or network filesystem semantics.
* ACK events/s covers the publisher interval. Latencies are nearest-rank
  wall times per commit in ms, from connection through reply, including
  retries. Unknown outcomes retry the same revision and can resolve by
  conflict. The harness stops on unresolved errors. Sync counts cover
  election completion through drain and all voters reaching the final
  head, including any repairs. RSS is the largest lifetime voter peak
  in MiB from wait4, excluding clients and emulator.
* Lag counts acknowledged events ahead of actual catalog application.
  Each group is five events or 80 KiB of payload. Age measures the longest
  wait from ACK to publication. Drain is residual time after the last
  client finishes. Drained events/s includes that wait. Object mode must
  have zero lag. Local mode uses no archive.
* The two repetitions expose variability but cannot establish statistical
  significance. Each p99 is only the third slowest observation. Local
  results include the change from 256 KiB checkpoints to 6 MiB,
  rotation at checkpoints of at least 3 MiB, a longer outstanding
  accept window and the existing 64-slot cycle. The byte and transition thresholds for journal
  replacement are staggered by voter at 8, 7.5 and 7 MiB or 256, 240 and
  224 transitions. Staggering reduces simultaneous stalls. The local
  accept response budget is 300 ms. S3 accepts and heartbeat calls
  keep their 100 ms budgets.

## Paired release results

Each cell gives the mean of the two per-run measurements. Percentiles
are averaged across runs, without pooling samples. The sync column
divides the sum over three voters by three times the group count.
The detailed runs below show retries and variation.

| Mode | Delay ms | ACK events/s V2 → V3 | Change | p50 ms V2 → V3 | p95 ms V2 → V3 | p99 ms V2 → V3 | Syncs/voter/group V2 → V3 |
|---|---:|---:|---:|---:|---:|---:|---:|
| local | 0 | 202.6 → 292.4 | +44.3% | 20.51 → 12.26 | 48.56 → 35.58 | 113.72 → 95.50 | 1.61 → 1.10 |
| quorum | 0 | 164.6 → 251.1 | +52.6% | 28.21 → 18.80 | 48.81 → 30.92 | 75.09 → 40.53 | 2.02 → 1.02 |
| object | 0 | 205.1 → 167.6 | -18.2% | 18.48 → 23.35 | 42.07 → 58.70 | 104.96 → 135.35 | 1.02 → 1.01 |
| local | 5 | 136.5 → 166.0 | +21.6% | 30.52 → 20.34 | 55.45 → 85.10 | 119.72 → 231.00 | 1.62 → 1.10 |
| quorum | 5 | 91.2 → 139.4 | +52.9% | 51.65 → 24.56 | 76.20 → 74.28 | 103.85 → 251.65 | 2.02 → 1.03 |
| object | 5 | 208.6 → 206.8 | -0.8% | 22.23 → 21.84 | 33.62 → 42.23 | 51.77 → 52.55 | 1.02 → 1.01 |
| local | 15 | 73.6 → 116.2 | +57.9% | 50.94 → 29.88 | 111.17 → 63.39 | 869.48 → 415.17 | 1.64 → 1.10 |
| quorum | 15 | 48.8 → 120.1 | +146.0% | 95.98 → 37.18 | 152.80 → 69.70 | 183.72 → 110.34 | 2.02 → 1.02 |
| object | 15 | 104.6 → 46.7 | -55.4% | 43.27 → 54.62 | 80.67 → 226.44 | 108.28 → 1122.97 | 1.02 → 1.05 |

### Individual trials

V2 is the PR #10 merge. V3 is this change. Sync counts are in voter
port order. Lag gives peak events, end events and maximum age in ms.
A dash in the retry column indicates no failed attempts. U means an
unknown reply, R means a retry resolved by revision conflict, and A
means unavailable. R counts resolutions of prior errors. A dagger (†) indicates a different
leader at the end of the run.

| Mode | ms | Build | ACK/s | Drained/s | p50 / p95 / p99 ms | Syncs | RSS MiB | Lag | Drain ms | Retries |
|---|---:|---|---:|---:|---|---|---:|---|---:|---|
| local | 0 | V2 | 205.6 | 205.6 | 19.19 / 48.9 / 142.66 | 359 / 362 / 363 | 74.02 | – | 0 | – |
| local | 0 | V3 | 288.9 | 288.9 | 11.88 / 41.83 / 81.58 | 248 / 250 / 244 | 74.69 | – | 0 | – |
| local | 0 | V3 | 295.9 | 295.9 | 12.64 / 29.32 / 109.41 | 248 / 250 / 244 | 69.92 | – | 0 | – |
| local | 0 | V2 | 199.6 | 199.6 | 21.83 / 48.23 / 84.79 | 359 / 363 / 362 | 95.7 | – | 0 | – |
| local | 5 | V2 | 126.9 | 126.9 | 34.03 / 58.45 / 125.96 | 361 / 365 / 365 | 82.47 | – | 0 | 1U 1R |
| local | 5 | V3 | 146.2 | 146.2 | 21.93 / 122.24 / 302.14 | 248 / 250 / 244 | 50.94 | – | 0 | – |
| local | 5 | V3 | 185.8 | 185.8 | 18.75 / 47.97 / 159.86 | 248 / 250 / 244 | 67.09 | – | 0 | – |
| local | 5 | V2 | 146.1 | 146.1 | 27.01 / 52.45 / 113.47 | 361 / 365 / 364 | 97.73 | – | 0 | 1U 1R |
| local | 15 | V2 | 75.2 | 75.2 | 48.94 / 104.82 / 874.4 | 365 / 369 / 369 | 69.33 | – | 0 | 3U 3R |
| local | 15 | V3 | 116.3 | 116.3 | 29.73 / 60.75 / 382.23 | 248 / 250 / 244 | 70.47 | – | 0 | – |
| local | 15 | V3 | 116.0 | 116.0 | 30.04 / 66.03 / 448.11 | 248 / 250 / 244 | 58.98 | – | 0 | – |
| local | 15 | V2 | 71.9 | 71.9 | 52.93 / 117.52 / 864.56 | 365 / 369 / 369 | 67.64 | – | 0 | 3U 3R |
| quorum | 0 | V2 | 169.0 | 169.0 | 27.47 / 44.27 / 82.7 | 452 / 452 / 452 | 7.33 | 5 / 5 / 58.79 | 1.5 | – |
| quorum | 0 | V3 | 274.9 | 274.2 | 17.81 / 23.91 / 31.86 | 227 / 227 / 227 | 7.53 | 5 / 5 / 26.4 | 9.1 | – |
| quorum | 0 | V3 | 227.4 | 227.3 | 19.79 / 37.94 / 49.21 | 228 / 228 / 228 | 7.86 | 5 / 5 / 32.0 | 1.1 | – |
| quorum | 0 | V2 | 160.2 | 160.2 | 28.96 / 53.35 / 67.49 | 452 / 452 / 452 | 7.38 | 5 / 5 / 42.88 | 1.3 | – |
| object | 0 | V2 | 208.4 | 208.4 | 19.21 / 50.65 / 91.73 | 228 / 228 / 228 | 7.11 | 0 / 0 / 0 | 0 | – |
| object | 0 | V3 | 171.7 | 171.7 | 25.32 / 50.46 / 73.14 | 226 / 226 / 226 | 7.19 | 0 / 0 / 0 | 0 | – |
| object | 0 | V3 | 163.6 | 163.6 | 21.38 / 66.95 / 197.56 | 226 / 226 / 226 | 6.64 | 0 / 0 / 0 | 0 | – |
| object | 0 | V2† | 201.7 | 201.7 | 17.76 / 33.49 / 118.18 | 230 / 230 / 230 | 7.12 | 0 / 0 / 0 | 0 | 1U 1R |
| quorum | 5 | V2 | 92.4 | 92.3 | 50.08 / 79.6 / 121.02 | 452 / 452 / 452 | 7.41 | 5 / 5 / 51.14 | 1.6 | – |
| quorum | 5 | V3 | 164.7 | 164.1 | 24.43 / 64.02 / 89.29 | 228 / 228 / 228 | 6.94 | 10 / 5 / 58.83 | 21.5 | – |
| quorum | 5 | V3† | 114.2 | 114.1 | 24.69 / 84.55 / 414.0 | 233 / 233 / 232 | 7.03 | 5 / 5 / 34.96 | 8.4 | 2U 2R |
| quorum | 5 | V2 | 90.0 | 90.0 | 53.22 / 72.81 / 86.68 | 452 / 452 / 452 | 7.62 | 5 / 5 / 56.01 | 2.0 | – |
| object | 5 | V2 | 201.1 | 201.1 | 22.56 / 36.25 / 55.51 | 228 / 228 / 228 | 6.42 | 0 / 0 / 0 | 0 | – |
| object | 5 | V3 | 225.2 | 225.2 | 21.55 / 27.72 / 32.23 | 226 / 226 / 226 | 7.11 | 0 / 0 / 0 | 0 | – |
| object | 5 | V3 | 188.5 | 188.5 | 22.14 / 56.75 / 72.86 | 226 / 226 / 226 | 7.14 | 0 / 0 / 0 | 0 | – |
| object | 5 | V2 | 216.1 | 216.1 | 21.9 / 30.98 / 48.02 | 228 / 228 / 228 | 7.09 | 0 / 0 / 0 | 0 | – |
| quorum | 15 | V2 | 54.5 | 54.5 | 90.08 / 123.23 / 161.97 | 452 / 452 / 452 | 6.77 | 5 / 5 / 49.11 | 1.9 | – |
| quorum | 15 | V3 | 125.7 | 125.7 | 36.69 / 60.99 / 106.2 | 228 / 228 / 228 | 6.95 | 5 / 5 / 23.35 | 2.0 | – |
| quorum | 15 | V3 | 114.4 | 114.3 | 37.67 / 78.41 / 114.48 | 228 / 228 / 228 | 7.59 | 5 / 5 / 54.39 | 4.6 | – |
| quorum | 15 | V2 | 43.1 | 43.0 | 101.89 / 182.36 / 205.47 | 455 / 454 / 455 | 7.42 | 5 / 5 / 46.81 | 5.2 | 1U 1R 1A |
| object | 15 | V2 | 115.5 | 115.5 | 38.14 / 71.71 / 92.88 | 228 / 228 / 228 | 6.39 | 0 / 0 / 0 | 0 | – |
| object | 15 | V3† | 51.2 | 51.2 | 62.91 / 255.98 / 828.05 | 231 / 228 / 230 | 6.61 | 0 / 0 / 0 | 0 | 2A |
| object | 15 | V3† | 42.2 | 42.2 | 46.34 / 196.91 / 1417.88 | 240 / 240 / 236 | 6.75 | 0 / 0 / 0 | 0 | 1U 1R 3A |
| object | 15 | V2 | 93.7 | 93.7 | 48.41 / 89.64 / 123.68 | 228 / 228 / 228 | 7.14 | 0 / 0 / 0 | 0 | – |

## Filesystem-only memory

The 64 MiB figure in the older S3 measurements is a workload observation
for S3 voters. It does not bound filesystem-only R3. Local replay keeps
all event records. PR #10 also retained every batch in a second vector
for repair. Both structures grew with history. V3 now keeps one 64-bit
end position per group and reconstructs just the batch a peer requests.
At 224 groups this removes a second logical 17.5 MiB of payload from
the history index and adds 1,792 bytes of offsets before vector overhead.
That calculation describes live data, not a predicted RSS difference.

The journal itself is capped at 8 MiB on disk, up from 4 MiB. An append
constructs one transition. It does not load the journal. Startup reads
up to 8 MiB and also decodes the suffix. During ingestion, memory includes
the current batch, pending checkpoint records, the stream WAL tail,
compression scratch space and temporary copies during checkpoint and
replacement. The pending suffix can cross 6 MiB by one batch. The stream
tail can hold up to 63 groups. Allocator behavior and timing affect the
high-water mark. Restart can also materialize the full stream. These
figures measure live ingestion, without restart.

To vary only history length, use the same release pair and local workload
with no added delay. Run with N equal to 32, 224 and 448. Each entry below
is the maximum lifetime RSS over the three voter processes in each trial.

```sh
for n in 32 224 448; do
  python3 -B tests/voter_bench.py .context/base .context/candidate --modes local --delays 0 --writes "$n"
done
```

| Groups | Payload MiB | #10 peak RSS MiB per run | V3 peak RSS MiB per run | Mean peak change MiB |
|---:|---:|---:|---:|---:|
| 32 | 2.5 | 30.16 / 28.06 | 15.33 / 14.98 | -13.95 |
| 224 | 17.5 | 74.02 / 95.7 | 74.69 / 69.92 | -12.55 |
| 448 | 35 | 107.86 / 154.12 | 61.92 / 111.55 | -44.26 |

Both builds exceeded 64 MiB with local history. Mean peak RSS decreased
at all three lengths. Peak RSS can still rise above 100 MiB with 35 MiB of
payload. The broad range at 448 groups makes a precise attribution of
RSS to individual allocations unreliable. The 8 MiB disk journal alone
cannot account for the retained logical payload or give a process bound.
S3 uses disposable disk indexes in place of local replay history. Its
largest primary V3 peaks were 7.86 MiB for quorum and 7.19 MiB for object.

## Interpreting the tails

Each policy still requires a stable majority. When a peer is slow the
leader can use the other voter. If it has no timely majority, it must
stop serving writes and recover the outcome under another ballot. This
can cost much longer than one injected delay. The top five commits per
trial and the initial versus final leader check are also in the JSON
output. A matching final leader does not rule out an intervening election.

In local pilot runs, two followers sealing segments together caused
retries. With staggered checkpoints but a 100 ms response window, the
two 15 ms trials still had slow responses at group 172 in both runs,
immediately after a follower checkpoint. This is consistent with the
follower still finishing that work. The final implementation combines
large checkpoints with rotation and waits up to 300 ms for pending
local replies. A missing socket or an explicit rejection still returns
early. This trades up to 200 ms of extra waiting on a stalled last peer
against the cost of a new election. It cannot remove compression,
replacement or directory sync stalls from the single server loop.

* **Local** improved mean throughput and p50 at all three delays. The
  six V3 trials needed no retries. V2 had eight unknown outcomes, all
  resolved. At 5 ms, V3 p95 and p99 rose despite that improvement. The
  slowest V3 commit took 432 ms versus 803 ms on V2. The 15 ms p99 fell
  from 869 to 415 ms. Long individual pauses remain a limitation.
* **Quorum** approximately halved syncs. At 5 ms, one V3 run ended with
  a different leader and two resolved unknown replies. Its p99 was
  414 ms, raising the two-run average above V2. V3 lag peaked at ten
  events (160 KiB), with at most 21.5 ms of residual drain in these
  primary runs. A real slow link can exhaust the 64-group bound.
* **Object** already performed one sync per normal accept. It saved
  little sync work. At 15 ms both V3 runs changed leaders. One commit
  took 5.88 seconds including retries. Both suffered severe regressions
  in throughput and p99. All acknowledged groups were published, with
  zero lag. None of the three policies had unresolved writes.

## Additional S3 trials

The first zero-delay S3 runs shared the machine with some local compiler
and test activity. We repeated the zero and 5 ms S3 pairs and the 15 ms
object pair separately after other tests finished. The original runs
remain above. These checks use the same release files, probe and workload.

Quorum again improved throughput. Its 5 ms p99 still rose slightly.
Object throughput was 6% lower at zero delay, 26% higher at 5 ms and
3% lower at 15 ms. The severe 15 ms stalls did not recur. The variation
across pairs and the small difference in object sync counts give no
evidence of a consistent object-mode speedup. The experiments cannot
separate host contention, scheduling and storage delays.

| Mode | Delay ms | ACK events/s V2 → V3 | Change | p50 ms V2 → V3 | p95 ms V2 → V3 | p99 ms V2 → V3 | Syncs/voter/group V2 → V3 |
|---|---:|---:|---:|---:|---:|---:|---:|
| quorum | 0 | 141.4 → 202.7 | +43.4% | 33.44 → 22.10 | 54.69 → 43.32 | 71.81 → 65.78 | 2.02 → 1.02 |
| object | 0 | 248.0 → 232.6 | -6.2% | 17.77 → 18.97 | 33.31 → 39.73 | 56.25 → 57.88 | 1.02 → 1.01 |
| quorum | 5 | 109.8 → 203.9 | +85.7% | 44.36 → 20.92 | 61.01 → 41.26 | 73.45 → 76.31 | 2.02 → 1.02 |
| object | 5 | 186.2 → 234.2 | +25.8% | 22.61 → 19.62 | 48.62 → 31.88 | 72.56 → 40.67 | 1.02 → 1.01 |
| object | 15 | 141.8 → 137.5 | -3.0% | 32.15 → 33.18 | 51.47 → 53.20 | 82.60 → 71.30 | 1.02 → 1.01 |

### Repeat trials

V2 is the PR #10 merge. V3 is this change. Sync counts are in voter
port order. Lag gives peak events, end events and maximum age in ms.
A dash in the retry column indicates no failed attempts. U means an
unknown reply, R means a retry resolved by revision conflict, and A
means unavailable. R counts resolutions of prior errors. A dagger (†) indicates a different
leader at the end of the run.

| Mode | ms | Build | ACK/s | Drained/s | p50 / p95 / p99 ms | Syncs | RSS MiB | Lag | Drain ms | Retries |
|---|---:|---|---:|---:|---|---|---:|---|---:|---|
| quorum | 0 | V2 | 127.7 | 127.6 | 36.78 / 59.74 / 80.88 | 452 / 452 / 452 | 7.38 | 5 / 5 / 48.31 | 2.4 | – |
| quorum | 0 | V3 | 236.1 | 236.0 | 19.49 / 31.09 / 36.6 | 228 / 228 / 227 | 7.56 | 5 / 5 / 21.91 | 2.6 | – |
| quorum | 0 | V3 | 169.3 | 169.2 | 24.72 / 55.55 / 94.95 | 227 / 227 / 228 | 7.03 | 10 / 5 / 66.6 | 2.1 | – |
| quorum | 0 | V2 | 155.1 | 155.1 | 30.09 / 49.64 / 62.74 | 452 / 452 / 452 | 7.3 | 5 / 5 / 26.12 | 1.6 | – |
| object | 0 | V2 | 231.3 | 231.3 | 19.74 / 32.5 / 62.49 | 228 / 228 / 228 | 7.02 | 0 / 0 / 0 | 0 | – |
| object | 0 | V3 | 206.0 | 206.0 | 20.76 / 47.67 / 70.86 | 226 / 226 / 226 | 6.45 | 0 / 0 / 0 | 0 | – |
| object | 0 | V3 | 259.2 | 259.2 | 17.18 / 31.79 / 44.91 | 226 / 226 / 226 | 7.0 | 0 / 0 / 0 | 0 | – |
| object | 0 | V2 | 264.7 | 264.7 | 15.81 / 34.13 / 50.01 | 228 / 228 / 228 | 6.42 | 0 / 0 / 0 | 0 | – |
| quorum | 5 | V2 | 108.1 | 108.1 | 44.86 / 62.78 / 81.33 | 452 / 452 / 452 | 6.78 | 5 / 5 / 30.04 | 1.7 | – |
| quorum | 5 | V3 | 199.7 | 199.7 | 21.59 / 42.2 / 75.7 | 228 / 228 / 228 | 6.88 | 5 / 5 / 40.43 | 1.3 | – |
| quorum | 5 | V3 | 208.2 | 208.1 | 20.25 / 40.32 / 76.91 | 228 / 228 / 228 | 6.89 | 5 / 5 / 44.2 | 1.6 | – |
| quorum | 5 | V2 | 111.6 | 111.6 | 43.87 / 59.24 / 65.57 | 452 / 452 / 452 | 7.42 | 5 / 5 / 4.98 | 1.0 | – |
| object | 5 | V2 | 209.1 | 209.1 | 20.43 / 42.56 / 66.01 | 228 / 228 / 228 | 7.09 | 0 / 0 / 0 | 0 | – |
| object | 5 | V3 | 248.1 | 248.1 | 19.41 / 26.99 / 34.12 | 226 / 226 / 226 | 7.17 | 0 / 0 / 0 | 0 | – |
| object | 5 | V3 | 220.4 | 220.4 | 19.82 / 36.76 / 47.22 | 226 / 226 / 226 | 6.47 | 0 / 0 / 0 | 0 | – |
| object | 5 | V2 | 163.4 | 163.4 | 24.78 / 54.67 / 79.11 | 228 / 228 / 228 | 7.02 | 0 / 0 / 0 | 0 | – |
| object | 15 | V2 | 140.2 | 140.2 | 31.38 / 55.94 / 108.91 | 228 / 228 / 228 | 7.03 | 0 / 0 / 0 | 0 | – |
| object | 15 | V3 | 140.1 | 140.1 | 32.68 / 50.1 / 71.0 | 226 / 226 / 226 | 7.19 | 0 / 0 / 0 | 0 | – |
| object | 15 | V3 | 134.9 | 134.9 | 33.68 / 56.31 / 71.6 | 226 / 226 / 226 | 6.56 | 0 / 0 / 0 | 0 | – |
| object | 15 | V2 | 143.4 | 143.4 | 32.92 / 47.01 / 56.29 | 228 / 228 / 228 | 6.41 | 0 / 0 / 0 | 0 | – |
