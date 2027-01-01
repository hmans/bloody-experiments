# Bloodflow

A standalone, single-process Blood broker for ephemeral messages. The
bloodflow package has no external package dependencies. The executable
uses the system library on macOS. The [shared Blood source](./) also powers the
[combined server](../docs/BLOODFLOW.md). The standalone binary has no peers.
The binary protocol is independent of NATS.

## Run

From the repository root, build both binaries and run the Blood and TCP tests
with the local Blood 0.0.30 toolchain and Python 3.

```sh
./verify.sh
```

Start the server on loopback. Stop it with Ctrl+C. The tests and benchmarks
start and stop their own broker. Leave this port free for them.

```sh
bloodflow/bloodflow "$((${GEORDI_PORT:-21860}+8))"
```

Use only trusted local clients. Any local process can subscribe, publish,
or spoof a reply. There is no authentication or encryption.

## Wire format

Use one persistent TCP connection. Integers are unsigned and big-endian.
Each frame starts with a 32-bit count of all bytes after that count.
Next come the opcode, subject length and auxiliary length (one byte each),
a 32-bit ID, the subject bytes, auxiliary bytes and remaining payload.

| Opcode | Subject | Auxiliary | ID | Payload |
| --- | --- | --- | --- | --- |
| 1 PUB | literal | optional reply subject | 0 | 0 to 1 MiB |
| 2 SUB | pattern | optional queue name | unique nonzero subscription ID on this socket | empty |
| 3 UNSUB | empty | empty | active subscription ID | empty |
| 4 PING | empty | empty | caller token | empty |
| 5 MSG from server | literal | optional reply subject | subscription ID | binary |
| 6 PONG from server | empty | empty | echoed token | empty |

No greeting or version negotiation. Malformed input, invalid IDs and
unsupported operations close the socket. See [bench.py](bench.py) for the
wire helpers and [test.py](test.py) for a request/reply example.

- Names use 1 to 255 printable ASCII bytes without spaces. Use 1 to 16
  nonempty dot-separated tokens. Only patterns allow a whole-token
  `*` (one token) and a final `>` (one or more tokens).
- Each matching plain subscription receives a copy, including on the sender.
  Each matching (pattern, queue name) pair selects one member in rotation.
  Distinct overlapping patterns in the same queue can each deliver a copy.
- The broker preserves order from each publisher. There is no ordering
  contract across publishers. Delivery is at most once per subscription.
  A disconnect can discard pending data. There is no replay or persistence.
- Send SUB then PING and wait for PONG before publishing from another socket.
  PONG confirms processing of previous frames on this socket only. After an
  UNSUB barrier no later message uses that subscription ID until reuse.
  Wait for PONG before disconnecting a publisher. A half-close can lose output.
- For RPC, subscribe to a fresh client-specific inbox pattern, publish a
  request with a unique reply subject matching that pattern and correlate
  replies by subject. Responders publish to the supplied reply subject.
  Clients set timeouts and discard late replies. No responder means silence.
- Each broker accepts 64 clients and 64 subscriptions per client. Keep unread
  output below 4 MiB per client including framing. A larger pending queue
  disconnects that client, including queue workers. Partial input and output
  with no progress time out after about five seconds. Idle sockets stay open.

## Implementation and measurements

[main.blood](main.blood) uses one readiness loop with nonblocking sockets.
It drains complete frames from each 64 KiB read and batches subscriber output.
[route.blood](route.blood) indexes exact subjects by name.
The wildcard trie follows literal and single-token edges. A terminal
`>` requires another token. The last match survives reads. Wildcard
results are cached for up to 2,048 subjects or 16,384 targets. Exact edits
repair moved positions. Wildcard edits and peer removal invalidate the
index for a lazy rebuild. See [measurements](../benchmarks/opt/RESULTS.md).
Queue membership selection still runs on each publication.

Run the suite for one executable or run three fresh starts per build.
Use separate invocations because they share a port.

```sh
python3 -B bloodflow/bench.py
```

```sh
CORE=bloodflow-small python3 -B bloodflow/bench.py
```

```sh
bloodflow/sustained.sh
```

[Original standalone results](RESULTS.md) · [Combined and current standalone results](../benchmarks/joined/RESULTS.md)
