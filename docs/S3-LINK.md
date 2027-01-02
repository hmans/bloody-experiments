# Publisher isolation on a shared object storage link

Use an idle machine after [setup](../README.md). These are opt-in local
measurements. The commands use Python 3.11+, no credentials or Moto,
and loopback ports `GEORDI_PORT + 6` through `+ 9` (base 21860 by default).
Run one command at a time from the repository root.

```sh
(cd bloodychat/ui && npm run build)
mkdir -p bin
.context/.blood/bin/blood build bloodstreamcli.server.main --release -o bin/release
```

```sh
python3 -B tests/s3_link_test.py
```

```sh
python3 -Bu tests/s3_latency.py bin/release --writes 128 --link 0 0 0 > .context/baseline.jsonl
```

```sh
python3 -Bu tests/s3_latency.py bin/release --writes 128 --link 5 2 8 --priority 4 > .context/weighted.jsonl
```

```sh
python3 -Bu tests/s3_latency.py bin/release --writes 128 --link 5 2 16 > .context/mid.jsonl
```

## Model

Repeat `--link RTT_MS JITTER_MS MIB_PER_SECOND` to replace the default
profiles (0 0 0 and 5 2 16). Zero bandwidth means unlimited.
The emulator splits one sampled round trip equally before and after
the store operation. Uniform jitter adds
between minus and plus the specified amount to that round trip.
SHA-256 maps the seed, HTTP method, key and occurrence to the sample.
Slot keys use the slot number and distinguish published reads from
read-back before publication. Pack keys use the boundary and file type, without the content checksum.
Catalog requests use the current last slot.
The same input trace gets the same delays. Concurrent ordering, worker
catalog reads, retries, leader elections and wall time can still vary.

One thread handles each HTTP request. A single shared link charges actual
compressed PUT bytes (even for 412), GET response bytes and only the
returned slice of a closed byte range. Headers and TCP overhead are free.
Upload and download compete. When a transfer starts or ends, advance a
virtual byte counter at link speed divided by the sum of active weights.
A transfer completes after its length divided by its weight in virtual
bytes. One transfer can use the whole pipe. With `--priority 4`, one
slot transfer and one pack transfer get 80% and 20% while both are active.
This models a gateway that can classify by path. Worker loose reads and
catalog operations get the same weight as publishers. All real voter
code, verification reads, deadlines and durability rules stay unchanged.

The emulator buffers whole bodies. It delays completion instead of pacing
packets. It charges the selected response even if the client disconnects.
There is no TLS, loss model, service queue, independent per-client cap
or provider calibration. In-memory objects and client inputs grow with
the write count outside the voters. Use a disposable machine for large runs.

No network waits hold the store lock. A GET keeps
matching immutable bytes and ETag. Conditional writes compare after
upload, even after a timeout. Incomplete uploads cannot commit.
Shutdown joins handlers before discarding the bucket. If the simulated
link still has pending work after five seconds, the driver cancels it and
fails the run. A late immutable
create after deletion can leave an orphan. The driver checks the loose
suffix again after shutdown. The standalone tests force concurrent creates,
a stale timed-out overwrite behind a winning CAS, and a lost reply after
application. For full restore and crash coverage see the [S3 tests](S3.md).

## Trial protocol

Each case starts a fresh three-voter cluster and bucket. Two closed-loop
publishers send 64 conditional commits each in the commands above,
96 each by default. Each has one subject. Each commit contains
five seeded 65,536-byte hex records and occupies one slot. See the [publisher workload](S3.md)
for retry rules. Set an even total with `--writes` (minimum 128).
Each pair uses one seed, starting at `--seed 37`. Increase by one each
round. The default `--rounds 2` runs off/on then on/off. Priority adds
a third case with packing enabled. Reverse the order on alternate rounds
and rotate the middle case every two rounds. Use six rounds for every
three-case permutation.

JSON lines preserve slot-ordered RPC samples in ms including retries,
nearest-rank p50/p95/p99, commits/s including encoding, and lifetime
wait4 RSS in MiB per voter. Each run must stay below 64 MiB per voter.
The driver checks every returned slot position and the catalog count.
It snapshots packed slots, backlog (including the protected tip), and
storage counters at write completion. Request and delay counters count
admissions. Object and byte counters count operations at the store.
The `shared_bytes` counter measures bytes served while at least two body
transfers shared the modeled link. It excludes propagation delay.
Drain polls every 5 ms until cleanup clears and at most 64 loose slots
remain. The output includes final loose and pack counts, rate through
drain and counters through shutdown. A failed trial emits a failure
record and stops the campaign.

## Local results

macOS arm64, Blood 0.0.30 release, Python 3.14.7, base `9e3ac64`.
These are the complete 128-commit runs after review. Each row is a
new cluster. Zero means no added delay or cap. Both capped links use
5 ms round trips with ±2 ms uniform jitter. Equal and 4× both enable
packing. The latter weights every path outside `/packs/` four times as
high. Read the rows in execution order.

The three attempt counts are unavailable replies, unknown replies and
retries resolved by conflict (a subset). Races count catalog 412s.
Shared is MiB served under contention. P/D/B counts catalog-packed slots,
deleted objects and remaining unpacked slots when publishing ended.
Drain is additional wall time in ms. Peak is the largest voter RSS in MiB.

| MiB/s | Seed | Packing | p50/p95/p99 ms | Commits/s | Attempts | Races | Shared | P/D/B | Drain | Peak |
|---:|---:|---|---|---:|---|---:|---:|---|---:|---:|
| 0 | 37 | off | 58.0/155.7/233.2 | 27.51 | 0/0/0 | 0 | 0.0 | 0/0/128 | 0 | 9.88 |
| 0 | 37 | equal | 99.1/174.8/5812.4 | 10.49 | 1/1/1 | 1 | 0.0 | 72/72/56 | 12 | 20.92 |
| 0 | 38 | equal | 58.4/116.7/134.1 | 30.27 | 0/0/0 | 2 | 0.0 | 72/60/56 | 63 | 19.39 |
| 0 | 38 | off | 53.4/98.6/193.0 | 32.33 | 0/0/0 | 0 | 0.0 | 0/0/128 | 0 | 10.67 |
| 8 | 37 | off | 216.1/315.7/330.4 | 8.82 | 0/0/0 | 0 | 0.0 | 0/0/128 | 0 | 10.03 |
| 8 | 37 | equal | 228.2/300.4/340.6 | 8.58 | 0/0/0 | 8 | 27.9 | 48/48/80 | 2493 | 22.08 |
| 8 | 37 | 4× | 239.4/378.5/583.0 | 7.72 | 0/0/0 | 4 | 21.0 | 48/48/80 | 2263 | 21.55 |
| 8 | 38 | 4× | 266.5/1846.0/2649.0 | 4.25 | 10/4/4 | 6 | 22.6 | 60/60/68 | 1334 | 19.61 |
| 8 | 38 | equal | 252.5/2018.6/4251.6 | 4.79 | 4/4/4 | 8 | 23.9 | 60/60/68 | 1311 | 19.11 |
| 8 | 38 | off | 188.5/639.8/2376.4 | 6.77 | 3/3/3 | 0 | 0.0 | 0/0/128 | 0 | 9.75 |
| 16 | 37 | off | 139.0/2003.9/3111.5 | 6.73 | 4/4/4 | 0 | 0.0 | 0/0/128 | 0 | 9.38 |
| 16 | 37 | equal | 145.9/262.6/1032.1 | 11.25 | 1/1/1 | 8 | 19.4 | 60/60/68 | 1008 | 20.95 |
| 16 | 38 | equal | 143.8/229.4/944.5 | 11.96 | 1/1/1 | 8 | 21.5 | 60/48/68 | 1067 | 22.16 |
| 16 | 38 | off | 140.8/197.8/260.2 | 13.37 | 0/0/0 | 0 | 0.0 | 0/0/128 | 0 | 9.67 |

All 1,792 logical commits completed. Each packing run finished six
packs, deleted 72 loose objects and retained 56. The 8 MiB/s weighted
run with seed 38 recorded one disconnected storage client. Peak voter
RSS across the campaign was 22.16 MiB.

- Equal sharing at 8 MiB/s reduced throughput by 2.7% and 29.2% versus
  off. Median latency rose 5.6% and 34.0%. The worker published 48 and
  60 slots during ingestion and needed 2.49 and 1.31 seconds to finish.
  The short run demonstrates progress but cannot establish a steady
  backlog bound.
- The 4× policy reduced contention bytes and catalog races versus equal
  sharing. It also cut throughput by 10.0% and 11.3%. p99 rose in one
  pair and fell in the other. The worker made the same progress during
  publishing in both comparisons. Keep equal sharing as the control.
  These data do not support changing the voters or recommending priority.
- The 16 MiB/s pairs disagree on throughput and tail direction. Even
  without link shaping, one retry coincided with a multi-second tail.
  The shared development host had variable load. Scheduler delays, local
  storage, elections and retries can dominate these small samples.
  At 128 commits, p99 is the second slowest observation. Two reversed
  orders balance which case runs first, but equal sharing always runs
  in the middle of the three-case trial. Repeat on an idle host with
  more rounds before setting a latency target.

Earlier exploratory runs used 192 commits. They also showed unstable
tails and opposite throughput effects of priority across seeds. Those
runs used content-dependent pack jitter before review, so they are
excluded from the table.

### Timing check

At 40 ms RTT, zero jitter and 1 MiB/s the standalone HTTP test measured
291.8 ms for a 256 KiB PUT, 110.9 ms for a 64 KiB Range GET and 542.7 ms
for two simultaneous 256 KiB GETs together. The model predicts 290,
102.5 and 540 ms respectively. The wall-clock check allows 150 ms extra
for local overhead. Separate virtual-time checks verify the exact equal
and weighted splits. A barrier requires concurrent HTTP handlers.
