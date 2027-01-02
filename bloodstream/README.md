# Bloodstream storage prototype

See [the two-process demo](../README.md) to run Bloodstream as a standalone server.

After setup and build, run these from the repository root. Each starts
and stops a loopback S3 emulator.

```sh
.venv/bin/python bloodstream/demo.py
.venv/bin/python bloodstream/bench.py
```

## Restore contract

Reserve one directory and one dedicated object prefix per stream. Use one
writer across both. Never reuse a prefix for a new stream. The demo uses
unsigned HTTP for synthetic data on loopback only.

- Use create once, then recover on normal restarts. The v2 format requires
  a fresh stream. It cannot open the earlier JSON segment format.
- Use append for local durability. A write error can leave the outcome
  uncertain. Reopen and check the last sequence before retrying.
- Use append_tiered for synchronous upload and eviction at each seal.
  RetryNeeded means the append committed locally. Retry archive only.
  Pending means the active tail still needs a checkpoint.
- Call archive to checkpoint all records, including a partial tail.
  First it uploads and reads back new segments. Next it replaces
  checkpoint.json with one PUT and compares a fresh GET. It commits
  the local index before removing the sealed files. A failed PUT or
  read-back can leave extra objects or a newer checkpoint. Retry from
  the same writer. Retain all referenced remote objects.
- After disk loss, stop the old writer. Run bloodstream restore EMPTY_DIRECTORY
  BUCKET_URL with the original prefix. Recovery verifies every segment
  against the remote index before installing manifest.json and the active
  WAL. It reads all archived bytes once, one segment at a time. Sealed data
  stays remote. The next local append continues after the checkpoint.
  Anything written after that checkpoint requires another backup.
- The demo deletes only its own temporary data. It checks bad checkpoints,
  missing objects, nonempty restore destinations, exact replay and new writes.

## Storage

Each WAL frame has little-endian length, CRC32C, sequence, subject length,
UTF-8 subject and payload. The writer syncs each ordinary append. On seal it
commits the final record in the durable segment, creates the next WAL and
atomically switches the index before removing the old WAL. A crash can leave
unused files. Partial or damaged frames fail closed. No automatic repair.

Each segment contains independently gzip-compressed blocks of up to 16
records. The manifest indexes sequence bounds, subjects, offsets, sizes and
checksums. Replay merges adjacent matching blocks and uses HTTP byte ranges
or positional local reads. Read counters exclude the tail. Replay returns
a vector and fails if a required range cannot be verified.

Router.subscribe and drain provide live inboxes. Filters accept one token
(*) or one or more trailing tokens (>). Use respond and request for RPC.
Router.publish_to appends locally before live delivery.

## Benchmarks

See baseline.txt and results.txt for all five samples and medians. Each
trial runs fresh processes against a separate prefix. Times in milliseconds
include startup and output. The workload appends 257 small, repetitive
records with 64 per segment and one record in the tail. Segment bytes
exclude the manifest and WAL. Filtered replay selects 65 red records.
The old archive omits the active tail. The new one includes it.
These measurements do not predict production throughput or WAN latency.

This prototype has no authentication, writer fencing, replication, background
workers or NATS wire protocol. Keep segments and checkpoints below the HTTP
response limit. There is one current checkpoint and no version rollback.

## Typed streams and batches


Wrap a stream with typed<T>(stream). T implements Routed, std.Json and
std.Clone. The topic method derives one concrete subject per event.
Open replays the full history, including remote blocks, and checks decoding
and routing. Keep the schema and subject mapping stable across restarts.
The typed wrapper caches the full history and per-subject heads in memory.

Use revision(filter) to get the last matching global sequence, or zero. Pass
that value to commit(filter, expected, batch). A conflict reports expected
and actual. Recompute the decision against the new state. Every event must
match the same filter. An empty batch or invalid scope fails before writes.
A tail-only commit atomically replaces the active WAL. Larger batches stage
all segments and a new WAL, then publish one manifest. After a commit I/O
error, reopen before writing. An obsolete WAL can remain after a cleanup
failure. Individual records have consecutive sequences. Filtered reads and
inclusive start offsets can return part of a committed batch.

Run python3 typed_bench.py from this directory after the root build. It compares
257 events written individually and in groups of up to 16. The harness
alternates order, verifies identical replay and includes process startup.
See typed-results.txt for samples and batch-results.txt for the raw benchmark
after introducing atomic replacement. Earlier results.txt predates batching.

Creation refuses existing WAL or segment files without a manifest. If the
very first initialization stopped after creating an empty 1.wal, start in
a new directory. Preserve files from an existing stream for recovery.

## Offline R3 simulation

Use Blood 0.0.30 with the workspace dependencies already cached. Run from
the repository root. The default unit suite runs seeds 0 through 7 plus
four fixed recovery tests. To run just these tests offline, use

```sh
BLOOD_OFFLINE=1 .context/.blood/bin/blood test -k 'R3 '
```

Replay one schedule by seed on the same revision and toolchain

```sh
BLOOD_OFFLINE=1 .context/.blood/bin/blood test -k 'R3 simulation' --seed 9712 --show-output
```

The opt-in campaign runs 10,000 seeds with 100 randomized events each

```sh
BLOOD_OFFLINE=1 BLOOD_TEST_TIMEOUT_MS=600000 .context/.blood/bin/blood test -k 'R3 simulation' --seeds 0:10000 --show-output
```

[The test](simulation_tests.blood) runs three brokers in one process. Each
has a separate directory on one virtual disk. A private peer transport
delivers requests to the production voter. Accept replies go through
framing and the production vote reader on in-memory `std.sim` socket pairs.
The production server still uses its existing socket calls. No test starts
a server or uses host sockets.

- Each seed first elects a leader, isolates it, checks minority refusal,
  elects a replacement, loses both accept replies and restarts all voters.
- Each random event advances virtual time and selects a broker turn, link
  change, late delivery, single restart or whole-disk crash. A turn can
  send several messages. Each eligible request independently has a 10%
  chance of loss, 10% chance of delay and 10% chance of reply loss.
  Delayed requests can arrive out of order after the caller gives up.
- The oracle remembers learned groups and matching majority accepts across
  restarts. It checks slot agreement, sequence numbers and intact pairs
  of writes. A successful group decision counts as an acknowledgement.
  Recovery must retain the remembered prefix and append a fresh marker
  within 200 rounds of 50 ms each. Each seed tests all three voters,
  a restart with one voter excluded by seed, then all three again.
- The fixed cases cover checkpoint overlap at slot 64, repair beyond the
  32-slot contact limit, a disk cut between a promise write and sync,
  a first campaign against a higher promise and a healthy pair with
  an advanced follower that answers only status probes.
  One cut leaves a full zero-filled frame and must stop recovery. Another
  preserves a recoverable journal. A positive control shortens one broker's
  visible prefix and checks that the convergence predicate rejects it.

The scheduler serializes broker turns. It does not model concurrent handlers,
host TCP timing, external client reply delivery, real disks or S3 fencing.
The event count excludes setup, recovery rounds and individual messages.

### Recovery latency for seed 9712

Each `recovery_ns` line gives the seed, marker, time to the first successful
marker decision and time to convergence in virtual nanoseconds. Both clocks
start before the first 50 ms scheduler step with a reliable majority. Marker
106 starts when random loss and isolation end, 107 when a freshly restarted
pair can communicate and 108 when the third voter rejoins. Convergence
requires every participating broker to contain the marker and the full
remembered prefix. These times depend on the simulated polling interval.

For seed 9712 the replay above prints

```text
recovery_ns 9712 106 750000000 900000000
recovery_ns 9712 107 600000000 750000000
recovery_ns 9712 108 50000000 450000000
```

On `3f7296d`, the first decision took 5.25 s and convergence took
5.40 s. Voter 2 kept raising its ballot with a shorter learned prefix.
Its promise then forced more advanced candidates to abandon their rounds.
The new candidate uses the highest follower promise from its existing
status probes when it selects a ballot. It still persists its promise
before prepare and needs a matching peer vote. A follower with a longer
prefix cannot block an election by answering only status probes.

A local trace matched all 100 event times, selected voters and actions
for this seed. At healing the learned lengths were 11, 8 and 12 on both
runs. Promises changed from 44, 46 and 44 to 56, 58 and 56. Both later
recovery phases took the same time as before. The ten-second progress
check remains a test limit. These measurements give no timing guarantee.

### Local campaign results

Both runs used seeds 0 through 9999 with 100 random events each. All
30,000 recovery phases per run passed the agreement, acknowledged prefix
and progress checks. Values are virtual milliseconds, baseline
(`3f7296d`) → new, with nearest-rank percentiles.

| Phase and measure | Median | p95 | p99 | Maximum |
| --- | ---: | ---: | ---: | ---: |
| Heal, decision | 450 → 150 | 2450 → 750 | 3050 → 900 | 5250 → 950 |
| Heal, convergence | 650 → 350 | 2600 → 900 | 3200 → 1050 | 5400 → 1350 |
| Restart pair, decision | 600 → 600 | 750 → 750 | 900 → 900 | 900 → 900 |
| Restart pair, convergence | 750 → 750 | 900 → 900 | 1050 → 1050 | 1050 → 1050 |
| Rejoin, decision | 50 → 50 | 50 → 50 | 50 → 50 | 50 → 50 |
| Rejoin, convergence | 450 → 450 | 450 → 450 | 450 → 450 | 450 → 450 |

- After healing, all decisions took less than one second. Convergence
  took at least one second on 175 seeds, down from 2666. The 21 cases
  at or above four seconds disappeared. Seeds 48, 342, 3233, 3751,
  4341, 6560, 8879 and 9665 took the full 1350 ms.
- Decisions were faster on 5268 seeds and slower on 1873 (up to 900 ms
  slower). Convergence was faster on 5543 and slower on 2061. The
  largest increase was seed 3233, from 200 to 1350 ms. Both decisions
  took 50 ms. The scheduler draws events and RPC faults from one tape.
  Different RPC counts can change later events for the same seed. For
  3233 the traces diverged at event 34 (counting from zero).
- Restarted pairs were faster on 187 seeds and slower on 297 (up to
  300 ms slower). Pair convergence reached 1050 ms on 259 seeds, up
  from 180. All rejoin timings were unchanged.
