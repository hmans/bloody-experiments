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
