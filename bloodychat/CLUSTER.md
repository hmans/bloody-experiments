# BloodyChat with embedded Bloodstone

Each process serves the Svelte UI, HTTP commands and WebSockets. The same
Blood executable owns its local database, votes and repairs peers. It
runs without a broker, external database, object store or Node.js runtime.

## Try it

Run from the repo root on a trusted machine. The first launch needs
the [build prerequisites](../README.md#setup) and network access to the
locked dependencies. The launcher installs Blood locally if needed,
bundles the UI and builds `bin/bloodychat-node` when absent. Set
`REBUILD=1` after source changes. The launcher uses Python 3 for process
management. Run the binary directly to skip the launcher.

For one persistent node run

```sh
./chat
```

For three independent voting replicas run

```sh
./chat 3
```

1. Open a printed **127.0.0.1** URL. The first name creates general.
   Use another browser profile at a second URL, enter another name
   and join general. Type without sending, then post. The other page
   shows presence, typing and messages.
2. In another terminal run the status command below. It reads role,
   promised ballot and committed event position from each peer.
   Status is diagnostic and can change immediately.
3. For a live failover, keep the browsers on the two followers. Stop
   the current leader using its PID from the launcher. Wait for a new
   leader, send more messages and restart the stopped replica. Its own
   journal catches up. Run status again and compare all positions.
4. Stop each foreground command with Ctrl-C. Repeat the original launch
   to reopen the same stores. The supervisor leaves surviving nodes up
   when a child exits. It does not silently restart a failed voter.

```sh
./chat 3 --status
```

For example, restart replica 0 if that was the one stopped.

```sh
./chat 3 --only 0
```

The launcher uses `GEORDI_PORT`, falling back to 21860. The three
web ports start at that base. Peer ports start at base + 3. Use
`--port` and `--data` consistently across commands. Stop standalone
before using the same port for a cluster. Defaults are
`.context/bloodychat-1` and `.context/bloodychat-3`. Use a permanent
private location outside the checkout for data that must outlive it.
Give each mode a fresh directory. Earlier Bloodstream histories are
separate and have no automatic importer.

## Direct operation

The standalone binary accepts a directory and web port.

```sh
bin/bloodychat-node .context/direct-chat "${GEORDI_PORT:-21860}"
```

For a cluster, supply the following arguments in order.

```text
bin/bloodychat-node init DIR WEB_PORT INDEX PEER_PORTS GENERATION
bin/bloodychat-node node DIR WEB_PORT INDEX PEER_PORTS GENERATION
```

Use one stable ordered comma-separated list of three distinct TCP
ports, a unique index 0–2, a different private directory per index
and a common fresh random generation such as 32 hex characters.
Run init once per empty directory before starting the three node
processes. Only the launcher reads its configuration file. Nodes
exchange votes, transactions and presence over loopback TCP. They
never open another voter's files. A restart needs its original
directory, identity, generation and peer list. Never clone, roll
back or reprovision a voter in a live group, even after losing its
disk. Replacement and membership changes are unsupported.

## What survives a crash

- Standalone uses Bloodstone stable commits. Cluster mode adapts the
  [R3 election policy](../bloodstream/replica.blood) to a
  [Bloodstone peer loop](../bloodstone/peer.blood) and
  [durable voter](../bloodstone/replication.blood). One slot holds
  one complete BST1 request. The checksummed vote file retains the
  promise, accepted request, generation, membership, index and chosen
  prefix. Each durable replacement syncs the file and directory.
  The derived tips file stores 24 bytes per slot plus the empty tip.
- The leader proposes only after a fresh majority heartbeat. It checks
  full keys and aggregate revisions, saves its acceptance, then needs
  one matching stable peer acceptance. It appends and syncs the chosen
  transaction before retiring that accept. A final majority heartbeat
  confirms the new prefix. A forwarding node waits for local installation
  before returning a successful receipt.
- An election needs two matching prefix promises. It carries the
  highest accepted value forward before admitting traffic. A higher
  promise forces ballot renewal. Lagging voters receive original
  transactions including guards in bounded rounds. A restart fully
  validates the journal, reconstructs the prefix index, checks the
  vote and reconciles at most one exact outstanding promotion. A partial
  final append can be repaired. Unexplained loss or disagreement fails
  closed. The standalone open refuses voter directories.
- Content and roster are separate aggregates. Room creation writes both
  atomically. All changes check both revisions. The visible room
  revision remains the global position of its most recent event.
  Posts use a stable room, actor and message ID key. After a lost
  reply the surviving web process checks the original request against
  a quorum-confirmed prefix before deciding whether to submit again.
  With an unavailable majority the API returns 503. If the result was
  ambiguous, check the room and preserve the original ID. A disconnected
  client on the dead process must reconnect to a live URL.
- Each web process replays committed batches into its local projection
  and uses the same event callbacks for WebSocket updates. Fresh reads
  and subscription processing require a majority barrier. A failed
  barrier pauses updates and signals the browser. The UI can still
  display previously received data. Typing and presence use expiring
  heartbeat data and stay out of the journal. Drafts remain in the
  browser. These signals can lag or disappear.
- A room retains 128 recent messages on the server. **Load earlier
  messages** seeks by the first displayed transaction's key and position.
  The server scans prior links in slices of at most 16 frames per mutex
  acquisition. Initial key lookup can still walk a hash bucket. Older
  duplicate IDs are checked on disk. Rooms, membership, per-socket
  buffers and client-side scrollback still consume memory. Full replay
  and the derived index rebuild grow with history.

This is a fixed three-process crash-recovery prototype on one host.
It tolerates one unavailable process. It cannot cover loss of the host.
It assumes a private, trusted loopback network, correct non-malicious
peers and disks that honor stable sync. Generations prevent accidental
mixing. They do not authenticate peers. Local users can claim names.
There is no TLS, account security or Byzantine fault tolerance. Use
synthetic data. Stop after storage EIO and recover from known durable
media. Keep the local journals and votes together. The
[Bloodstone storage model](../bloodstone/README.md) applies.
The replicated path serializes proposals and uses several real syncs.
Single-node group commit benchmark rates do not apply to it.

## Reproduce the checks

After setup and build, stop the interactive demo to free the six ports.
These local tests use temporary directories and Chromium.

```sh
node bloodychat/ui/cluster.mjs
python3 tests/embedded_failover.py
```

The first test runs the actual release executable. It checks standalone
persistence, paging, duplicate IDs, concurrent OCC, cross-replica live
updates, typing, lost quorum, catch-up, independent identical journals
and cold restart. It freezes the leader, sends one browser post through
a follower, then kills the leader while the request is outstanding.

The second test instruments a disposable source copy. It verifies
durable majority acceptance, blocks resubmission, kills the leader
before local publication, then checks one HTTP POST, one message per
browser, no socket reconnects and durable recovery. It also interrupts
a proposal before acceptance, at minority acceptance, after BST1 sync
and before the reply. A live partition raises an isolated voter's
promise and tests stale-read refusal before and after the majority
advances. Healing the link must restore all three, and every pair must
remain able to elect a leader.

On macOS arm64 with Blood 0.0.30 the release executable was 1,198,316
bytes. One observed kill-to-delivery interval was 686 ms in the release
test and 787 ms at the majority fault point in the instrumented build.
These individual observations do not guarantee latency. In a separate wait4 check,
reopen one room with one post, append 140 more 256-byte posts through
rotating web ports, then check the 128-message window and an older retry.
Peak process RSS was 38.47 MiB standalone and 38.36–38.50 MiB per voter.
Browser memory is separate. This small-room run establishes no global
memory ceiling.
