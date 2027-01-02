# Bloodstone

An embedded Blood event store with one file owner and concurrent writers on a local filesystem. The
library depends only on the standard library and needs the Fs capability.
It has no server, subscriptions, remote storage or replication.

## Try it

Run from the repository root with the [workspace prerequisites](../README.md#setup).
Blood loads all members, so a fresh checkout also needs BloodyChat's generated asset function.

```sh
./setup.sh --blood-only
(cd bloodychat/ui && npm ci && npm run build)
export PATH="$PWD/.context/.blood/bin:$PATH"
mkdir -p .context/lobby
blood run bloodstreamcli.stone.main -- .context/lobby
```

[The example](../cli/stone.blood) creates a room at position 1. One join
transaction updates the room and the user at positions 2 and 3. Run it
again to retry the same requests, or append `inspect` to print the room
and user revisions without submitting commands.

## Embed

Add `Dep { name: "bloodstone", caps: [.Fs] }` in a workspace that includes
this package. Open an existing directory, defer `bloodstone.close(move db)`
and serialize calls on the handle. Open creates `bloodstone.log` if absent.
A nonblocking exclusive advisory lock lasts until close. Use a private,
durable directory. Never replace, delete or modify the file behind the store.

- `revision(mut db,id)` returns zero for an absent aggregate. Each event
  advances its own aggregate revision and the global position by one.
- `commit(mut db,request)` checks one expectation per affected ID against
  the state before any event. Additional IDs act as read-only guards.
  Repeated events for one ID share a single expectation. A stale revision
  returns `Conflict` with the ID and actual revision. No bytes are appended.
- Give every command a unique key. Retry the identical ordered request to get
  its original inclusive position range, even after restart or later commits.
  Different content under the same key fails with `Error.ReusedKey`.
- `load_all(mut db,id,event_limit)` returns records in revision order or
  `Error.Limit`, never a partial history. To bound memory to one transaction,
  call `history(mut db,id)`, then `load(mut db,mut h)` until empty. Pages
  visit newest transactions first and preserve event order within each page.
- Start at `bloodstone.start()`. Each `replay(mut db,cursor)` returns a
  complete batch with its next cursor, or None at the current end. Keep
  that cursor to resume after later commits. Use cursors only with the
  same log. The prototype has no persistent cursor format.

## Concurrent writers

If you already have requests in order, use `commit_group(mut db,requests)`
for up to 64 transactions. It returns one `Outcome` per request in order.
An accepted request advances the state for subsequent checks, including
read-only guards and retries. A stale or rejected request has no effect.
Each transaction keeps its own BST1 frame and atomicity. A crash can leave
a complete prefix of the group.

For independent callers, create a `queue()` and one `client(q)` per worker.
Create all clients before releasing any. Move the clients to worker threads
and run the following call on the store owner.

```blood
let stats = bloodstone.serve(mut db,move q,64) { => }?
```

Each worker calls `submit(c,move request)` and defers `release(move c)`.
It gets `Accepted(receipt)`, `Stale(conflict)` or `Rejected(error)`.
The last release closes admission. The owner drains pending requests and
returns counts of requests, groups and stable syncs. Call `shutdown(move q)`
if setup fails before starting the owner. The [release driver](../cli/stonehistory.blood)
shows thread startup and cleanup.

The default `queue(32,8388608)` limits admission to 32 slots and 8 MiB.
Slot capacity is clamped to 1–64. Each reservation charges the exact BST1
body plus its 32-byte header. An individual request larger than the budget
returns `Rejected(.Limit)`. Other producers wait for bytes before sending.
Processing or discarding the request releases its reservation, including
on owner failure. Under byte pressure native tasks check cancellation at
10 ms intervals. No polling delay applies when permits are available.

FIFO order starts at channel admission. Waiting producers still own their
buffers. Bound producer count and allocation sizes separately. The byte
limit covers encoded size, excluding spare vector capacity, allocation
overhead, thread stacks, pending replies and transient encoding buffers.
Direct `commit_group` callers own their request vectors and bypass the queue.
There is no process-wide RSS guarantee.

The owner waits for the first request, then uses nonblocking receives.
It stops at the supplied limit (1–64), an empty queue, or after crossing
2 MiB of new frames (at most one frame of overshoot). It writes each
frame as it goes and retains only pending replies. No timer delays a
lone writer. A group of only retries and rejections needs no sync.
The empty callback above is an optional place to instrument each sync.
The benchmark inserts a delay here and still performs the real sync.
On owner failure, waiting clients receive `Error.Closed`. Treat their
outcomes as unknown and follow the recovery instructions below.

## Storage and failure model

One immutable prefix, one binary frame per transaction. A 32-byte BST1
header covers file offset, first position, body length and body CRC32C
with a separate header CRC32C. The body stores the request and previous
bucket offsets. IDs, keys and opaque type names are 1–256 UTF-8 bytes.
Payloads are arbitrary bytes. A request has 1–256 events, up to 256
expectations and at most 1 MiB of encoded body, including links.

The owner loops over short writes. It updates private offsets provisionally
so later checks can read earlier frames. Only after `Fs.sync(.Stable)`
succeeds can callers see new positions or receive replies. An I/O failure
poisons the handle and prevents access to provisional offsets.
Open checks the entire prefix, including
preconditions, deduplication and links. It removes an incomplete final
append with a consistent header prefix, syncs the file and flushes its
directory. Complete corrupt frames stop recovery. Checksums detect
accidental damage. The format cannot distinguish suffix loss from an
earlier valid end, authenticate records or repair media damage. A torn
sector with invalid checksums can require manual recovery.

A detected journal I/O or frame integrity failure blocks further use of the handle.
Treat failed writes and syncs as **outcome unknown**. On a healthy filesystem
after a process crash, reopen and retry the original key. A complete
unacknowledged frame may survive. Durability assumes the storage stack
honors stable sync and preserves the acknowledged prefix. **Writeback EIO
is outside this guarantee.** Stop, repair the storage and recover from a
known durable copy before resuming. Cached bytes can remain readable after
a failed flush. A successful reopen and sync alone cannot certify them.

Two dense tables each hold 65,536 bucket offsets. Two Bloom filters
skip definite misses. Possible matches always use the original chain and
full IDs or keys. Full recovery selects 2 MiB per filter below 2 GiB of
journal data and 16 MiB at or above that threshold, for 5 or 33 MiB total index
storage. Recovery and replay retain bounded frames. Long chains cost extra
reads and worst-case rebuild time is quadratic. There is no compaction.

## Checkpoints

Use `checkpoint(mut db)` on the exclusive owner when it is idle, for
example after `serve` returns. It syncs the journal, writes and stable-syncs
`bloodstone.idx.next`, renames it over `bloodstone.idx` and syncs the
directory. These names are reserved. Keep the directory path stable for
the lifetime of the handle. Failure poisons the handle. An interrupted
publication can leave an older checkpoint or an ignored temporary file.
The journal format and commit acknowledgement rules are unchanged.

Publication runs synchronously on the owner. A store
grown from empty promotes its small filters on the first checkpoint at
or above 2 GiB. This one-time rebuild checks the entire log under the
writer lock with tail repair disabled. Later checkpoints stream the
current index in 64 KiB blocks. Schedule checkpoints to bound the number
of new frames to scan at startup.

- `open(root)` still validates **every frame** and rebuilds both indexes.
  Call this and then checkpoint to replace a stale or damaged cache.
- `open_fast(root)` opts into **trusting the immutable checkpointed
  prefix**. `restored_position(db)` returns the last position restored from
  cache, or zero after a full rebuild. Both opens take the exclusive lock.
  Neither will create a missing journal beside an existing checkpoint.
- Fast open checks the BSC1 or BSC2 layout, size, offset bounds, device and inode,
  and a CRC32C over the header and both indexes. It checks change and
  modification timestamps for a same-length journal. It validates the
  first and last checkpointed BST1 frames, matches their XXH64 fingerprints
  and checks the final frame's end and last position. Missing, foreign or
  invalid cache data falls back to full recovery. Actual I/O errors, damaged
  boundary frames and a valid matching checkpoint beyond EOF fail closed.
- Fast recovery validates every suffix frame, including links, idempotency
  and preconditions. Both paths can repair an incomplete final append and
  sync before returning. Longer suffixes increase startup cost.

**Integrity limit.** With a suffix, timestamps can change.
Fast open cannot detect arbitrary changes to interior frames or distinguish
all instances of inode reuse. These checks do not authenticate the log.
Reading an old frame still checks its CRC, but an incorrect cached lookup
could skip the affected frame. Use full open if immutability is uncertain.
After replacing or restoring a log, discard both sidecar files while the
store is stopped, then perform a full open before using checkpoints again.
This does not replace the storage-error recovery procedure above.

### Automatic publication and failure handling

Call `automatic_checkpoints(mut db)` once per handle to enable publication
after 65,536 new events or 256 MiB of new journal data, whichever comes
first. Pass custom event and byte thresholds as the second and third
arguments. Zero disables one threshold. Passing two zeros disables both.
The default for a newly opened handle is off. A fast reopen counts the
uncheckpointed suffix. Full open has no trusted checkpoint and starts
counting at position zero.

All three write paths check the thresholds after a successful stable
journal sync and before returning receipts. No group splits, timer or
background task are involved. A duplicate-only or rejected group does
not trigger maintenance. A checkpoint pauses the owner, so callers may
also wait for work triggered by another group. `automatic_count(db)`
counts successful automatic publications on this handle. Manual and
automatic publication both reset the thresholds.

- **Temporary cache resource failure.** After a successful journal sync,
  out-of-space, permission or path conflicts confined to staging
  `bloodstone.idx.next` can leave the journal and prior checkpoint
  intact. The owner returns the durable receipts, cleans up a partial
  temporary file where possible and pauses automatic publication.
  `checkpoint_deferred(db)` reports the I/O kind. Fix the resource
  problem and call `checkpoint(mut db)` to catch up, or reconfigure
  automatic checkpoints to retry on a subsequent write. A restart can
  recover from the older checkpoint plus the longer suffix.
- **Other failures.** Journal or integrity errors, ambiguous staging
  errors such as EIO, rename failures and directory sync failures poison
  the owner. Even if the journal sync succeeded, the current group gets
  no receipts. Direct calls fail, `serve` returns the error, and waiting
  producers get `Error.Closed`. The transactions may already be durable.
  Discard the handle and follow the storage recovery instructions above
  before retrying the same keys. Manual checkpoint errors remain fatal.

### Aggregate lookup pages

Call `build_lookup(mut db)` on the exclusive owner to scan the current
journal once and publish `bloodstone.pages` with a BSC2 checkpoint.
Reserve this filename and `bloodstone.pages.next` for the store.
This is an explicit blocking operation. Full open still checks the
entire journal and ignores the pages. Use `open_fast` to restore them.
BSC1 checkpoints and existing BST1 journals remain readable.

**Only the indexed prefix is accelerated.** `lookup_bytes(db)` reports
its end offset. Newer links are scanned normally, even after later
automatic or manual checkpoints. Those checkpoints carry forward the
same directory. Rebuild the pages separately when suffix scans become
expensive. A missing, truncated, corrupt or overfull page falls back to
the original chain. A full open followed by a checkpoint without another
lookup build publishes BSC1 without the directory.

Each page holds a bounded list of ID fingerprints and frame offsets for
one bucket, including read-only expectations. The checkpoint protects
the occupied count and CRC for each page. The reader verifies the page
and locates its exact cursor link before skipping unrelated frames.
Candidate frames still undergo checksum and full identifier checks.
Optimistic checks, deduplication and recovery always use journal chains.
Loads also skip definite Bloom misses and stop at a matching expectation
of revision zero. Pass `true` as the final argument to `history` or
`load_all` for the original exhaustive chain traversal.

## Verify and measure

See [paired lookup and automatic checkpoint results](LOOKUP.md).

See [the 100 GB checkpoint experiment](SCALE.md) and
[the 10 GB history and group commit results](HISTORY.md) for the
opt-in large run with 1, 8 and 64 writers.

```sh
.context/.blood/bin/blood test -k stone --release --guard
python3 bloodstone/crash.py
python3 bloodstone/bench.py
```

The regular workspace tests use memory and simulated disks. The local POSIX
test checks a competing file lock, every cut in the join frame and process
kills after the first acknowledgement. It also kills a grouped fixture
builder and checks the recovered prefix. It checks recovery before retry.
Process kills do not simulate power loss.

The [release driver](../cli/stonebench.blood) writes 64 payload bytes per
event to one or two aggregates, rotating IDs every 16 transactions. The
[runner](bench.py) warms each shape on a separate log, then alternates order
over four trials with fresh directories. Each trial writes 1,024 transactions,
reopens in a new process, checks conflicts on the last expectation, reconstructs
16-event histories and verifies replay against the original requests and
positions. It times 100 fresh-process opens including recovery and sync.
Filesystem caches stay warm. Operation timings exclude process startup,
request construction and verification. Throughput is the reciprocal of mean
operation time. Each column reports the median of trial statistics with
nearest-rank percentiles. Peak process RSS comes from wait4 and includes
the driver and sample vectors for writes and verification. Open-only workers
do not retain timing samples. Disk values are maxima across trials.

### Historical local baseline before group commit

Apple M4 Max, macOS 27.3.1, Blood 0.0.30 release, local disk. Width is the
number of aggregates per transaction. Replay counts whole transactions.
Load counts one full 16-event reconstruction.

| Width | Operation | Ops/s | p50 µs | p95 µs | p99 µs |
|---:|---|---:|---:|---:|---:|
| 1 | Commit | 241 | 4007 | 4992 | 7882 |
| 2 | Commit | 239 | 4009 | 6226 | 9607 |
| 1 | Conflict | 736624 | 1.25 | 1.65 | 1.88 |
| 2 | Conflict | 444430 | 2.00 | 2.92 | 3.38 |
| 1 | Load | 46233 | 20.17 | 31.75 | 45.27 |
| 2 | Load | 38640 | 21.33 | 39.65 | 78.79 |
| 1 | Replay | 852384 | 1.10 | 1.29 | 1.58 |
| 2 | Replay | 634517 | 1.29 | 1.75 | 5.50 |
| 1 | Reopen | 167 | 5597 | 9669 | 11147 |
| 2 | Reopen | 131 | 6662 | 11648 | 14330 |

| Width | Log bytes | Allocated bytes | Write MiB | Verify MiB | Reopen MiB |
|---:|---:|---:|---:|---:|---:|
| 1 | 185962 | 200704 | 1.95 | 1.92 | 1.86 |
| 2 | 312618 | 339968 | 1.94 | 1.91 | 1.89 |

The four trials ranged from 238 to 274 single-aggregate commits/s and
225 to 245 two-aggregate commits/s. Both have a median near 4 ms per
durable commit. These measurements depend on the machine and storage.

For a separate size check, run the following command.

```sh
python3 bloodstone/bench.py --count 8192 --trials 1
```

| Width | Log bytes | Reopen peak MiB | p50 ms | p95 ms | p99 ms |
|---:|---:|---:|---:|---:|---:|
| 1 | 1510890 | 2.44 | 17.66 | 26.84 | 29.34 |
| 2 | 2539562 | 2.45 | 24.56 | 31.15 | 37.53 |

This single larger trial illustrates rebuild cost. The unit tests force
bucket collisions separately.
