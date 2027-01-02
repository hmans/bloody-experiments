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

The queue holds 32 validated requests by default. `queue(capacity)` clamps
the slot count to 1–64. A full queue blocks producers. FIFO order starts
at admission. Blocked producers retain their requests and can wait longer
than other producers. Bound worker count and request sizes in the caller.
At maximum transaction size, 64 slots alone can hold roughly 64 MiB of
encoded bodies, before allocation overhead, indexes and worker memory.
The [RSS measurements](HISTORY.md) apply only to the tested workload.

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

A detected I/O or frame integrity failure blocks further use of the handle.
Treat failed writes and syncs as **outcome unknown**. On a healthy filesystem
after a process crash, reopen and retry the original key. A complete
unacknowledged frame may survive. Durability assumes the storage stack
honors stable sync and preserves the acknowledged prefix. **Writeback EIO
is outside this guarantee.** Stop, repair the storage and recover from a
known durable copy before resuming. Cached bytes can remain readable after
a failed flush. A successful reopen and sync alone cannot certify them.

Two dense tables each hold 65,536 bucket offsets. Separate 2 MiB Bloom
filters skip definite misses on revision and key checks. Recovery rebuilds
all 5 MiB from the journal. Possible matches always use the original chain.
Full IDs and keys resolve collisions in backward chains on disk. Recovery and replay retain bounded
frames, independent of total log size. The chronological helper additionally
holds up to the caller's event limit. Long chains cost extra reads. Checking
all prior keys during rebuild can take quadratic time in the worst case.
There is no compaction, snapshot or format migration.

## Verify and measure

See [the 10 GB history and group commit results](HISTORY.md) for the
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
