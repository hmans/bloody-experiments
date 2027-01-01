# Bloodflow on the Bloodstream port

Start [one server](../README.md) or [three R3 nodes](R3.md) as before. Each
server accepts [Bloodflow binary frames](../bloodflow/README.md#wire-format) and
Bloodstream v1 JSON on the same loopback port. Choose one protocol per TCP
connection. Send the first frame immediately. A silent socket blocks new
connections for up to 1 s on R1 or 100 ms on R3. A long storage operation
can delay a new connection. Established Bloodflow sockets use their own thread.

The Bloodstream listener reads the length and first body byte in accept order.
A Bloodflow opcode transfers the socket and those five bytes through a bounded
128-entry channel. The Bloodflow thread checks it at least once per idle poll
(1 ms). It has room for 64 clients and additional route connections. A
full channel closes the arriving Bloodflow connection. Both loops share a
process lifetime. A fatal storage error closes Bloodflow connections too.

PUB is ephemeral. It never advances the Bloodstream head. Bloodstream commits
produce the existing durable acknowledgements and subscription hints.
BloodyChat uses a separate socket for
[room presence and typing](../bloodychat/README.md#room-activity). No automatic bridge or duplicate publish
is performed. BloodyChat still uses Bloodstream for chat.

## Routing

Each R3 server uses the configured membership list. The higher numbered
member of each pair connects to the lower. The first frame in each direction
identifies the version, ordered ports and 1-based member number. This is
a consistency check only. Any local process can impersonate a peer.
Use only a trusted machine. The standalone executable and R1 have no peers.

- All nodes must use mesh v2. Earlier route handshakes are rejected.
  The client protocol is unchanged. Each link gets a snapshot of local
  interest. A node advertises each distinct (pattern, queue) once. A plain
  subscription changes remote interest only on the first join or last leave.
  Opcode 8 carries a four-byte big-endian absolute weight after the queue.
  Plain weight is one. Queue weight counts local members. Opcode 9 withdraws
  the ID when the last member leaves. IDs are unique per group lifetime.
  Closing a route discards its interest. Remote interest stays one hop away.
- The publisher's node matches the subject against local and remote
  interest. It sends one plain copy per interested peer. The receiving
  peer matches local plain subscribers and never forwards the copy.
- Each matching (pattern, queue) pair selects one worker across all known
  members. Each publisher rotates among local members and remote turns,
  one turn per remote worker. The destination rotates among live members
  of the selected group. Late frames for an expired ID are dropped.
- Interest converges asynchronously. PONG confirms processing only at
  the connected node. Wait for remote readiness before sending important
  traffic. An inbox subscription sent immediately before its request travels
  on the same ordered link as that request.
- Bloodflow routing does not require the leader or quorum. Heartbeats run about
  once per second. A frozen peer can attract and lose messages for about
  three seconds. A full 4 MiB output queue closes the link. Retries run
  every 250 ms with a 5 ms connect budget. Interest is restored after the
  handshake. Publications during a gap are lost. There is no alternate
  path or replay.
- For diagnostics, send an empty frame with opcode 16 and the peer number
  as its ID. Opcode 17 returns ID zero for a missing link, otherwise one
  plus the number of distinct remote interests. Subject and auxiliary fields
  contain decimal counts of outbound and inbound publication frames for
  that link. Heartbeats and subscription changes are excluded. Counters
  reset after reconnect. See [the test helper](../tests/mesh_test.py).

## Verification

Run the commands separately from the repository root. They use the same
workspace ports. The full suite includes a deliberate WAL replacement
failure and expects the affected process to stop with an I/O error.

```sh
./verify.sh
```

Run `./build.sh` first. The benchmark compares the current standalone and combined servers.

```sh
python3 -B tests/mesh_bench.py
```

```sh
python3 -B tests/mesh_bench.py --stress
```

```sh
python3 -B tests/mesh_bench.py --stress --reverse
```

[Measured sizes and throughput](../benchmarks/joined/RESULTS.md)
