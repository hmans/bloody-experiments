# BloodyChat

Run `./chat` for standalone or `./chat 3` for three independent web replicas
with embedded Bloodstone. See [the launch and failover guide](CLUSTER.md)
for persistence, read and write guarantees, and browser tests.

## Earlier Bloodstream modes

See [the two-process demo](../README.md) to run Bloodstream as a standalone server.

A single-process Blood chat server with an embedded Bloodstream event stream.
Run the test from the repository root. The test starts a temporary server,
races two clients, kills it, then checks the rebuilt room in a new process.

```sh
python3 bloodychat/demo.py
```

For a persistent local session, run this in the foreground. Stop with Ctrl-C.
Start again with the same directory to rebuild the projections.

```sh
mkdir -p .context/chat-data
bloodychat/bloodychat .context/chat-data "${GEORDI_PORT:-21860}"
```

In another terminal, try a conversation in a fresh directory.

```sh
cd bloodychat
python3 - <<'PY'
from demo import call
print(call("create"))
print(call("join", "bob", expected=2))
print(call("post", "bob", expected=3, id="one", body="Hello from Blood!"))
print(call("read"))
PY
```

## Embedded Svelte app

Start a local web session from the repository root. Use the printed
127.0.0.1 address, as the server checks the exact Host and Origin.
Stop with Ctrl-C. Use a second browser profile for another name.

```sh
mkdir -p .context/chat-data
bloodychat/bloodychat web .context/chat-data "${GEORDI_PORT:-21860}"
```

The first user on a fresh stream creates general. Anyone on the machine
can use any name. Rooms are public to join. Use synthetic data only.
The app sends commands over HTTP and receives live updates over WebSocket.
It renders messages as plain text. The current name and room persist in browser local storage.
Room events stay in the data directory. Web and TCP modes are alternatives.
Do not start two processes using the same data directory.

The executable serves HTML, JavaScript and CSS from built-in gzip data.
There are no runtime dependencies on Node, the build tree or a CDN.
Run the full suite after setup.

```sh
./verify.sh
```

The build links the Svelte runtime and license notices into app.js.
See ui/build.mjs and ui/App.svelte. The browser test copies the
executable to a temporary directory, compares response bytes with the
production build, exercises two browser contexts and restarts the server.

## Live updates

The browser opens /live on the same origin. It sends one masked JSON text
frame with actor and room. Switching rooms opens a new subscription.
The server sends a snapshot on subscription or membership changes.
Only room members receive message contents. A successful post pushes
the new message immediately. Room creation updates the room list.
A rejected write or duplicate post produces no notification.

The server checks nonblocking sockets every 100 ms for subscriptions,
control frames and pending writes. It sends a ping every 15 seconds and
drops silent clients after 45 seconds. The browser does not poll the API.
It reconnects with backoff and applies a fresh snapshot after a disconnect.

The server allows 128 peers and limits pending data to 4 MiB per peer.
For snapshots over 512 KiB it sends a resync notice. The browser reads the
room list and current room once over HTTP before processing later frames.
To repeat the large-room regression after verification, run

```sh
cd bloodychat/ui
node large-room.mjs
```

## TCP wire format

Send one UTF-8 JSON object and a newline per TCP connection on loopback.
Read one JSON line. Requests are limited to 16 KiB including the newline.
The server handles one client at a time with a one-second deadline in each
direction. A timed-out response can be incomplete. Use the same ID to retry
a post. Use only synthetic data. Anyone on the machine can claim any name.

- Each command has op, actor and room. Names and post IDs use 1 to 64 ASCII
  letters, digits, underscores or hyphens.
- create writes Created and Joined in one batch. Anyone may join an existing
  room. A member can post, read the complete room history or leave.
- Writes take expected, the last global sequence in this room. It defaults
  to zero. A conflict returns the current revision. Read again before deciding
  whether to retry. Other rooms can create gaps in the sequence.
- post requires a nonblank body up to 4096 bytes and a stable id per actor and
  room. A repeated ID with different content is rejected.
- read returns revision, members and messages. Reads are pull-based.
  Only web mode has live push. Neither mode has authentication, TLS or replication.

The local process holds a directory lock. Startup replays all events into memory.
Only the event log persists. The server uses local storage. The network build also supports [R3 recovery from S3](../docs/S3.md) through Bloodstream. The original reaction experiment still runs with no arguments.

## Room activity

Online means that a member has this room open. The header counts each name
once across tabs and servers. Open Members to see who is online. The
embedded build shows local users only. The network build opens a separate
Bloodflow socket to the first seed and cycles through the list on failure.
Identical lists prefer the same node. The [R3 demo](../docs/R3.md) selects
different followers. A Bloodflow outage leaves local activity and chat running.
One reachable R3 address supplies the other two at startup. Bloodstream can
use any node. On leader loss the server replaces the Bloodstream connections
and replays missing events while browser sockets stay open. Chat needs a
quorum. [R3 web posts](../docs/R3.md#a-leader-change-during-a-post) wait for
recovery for up to 4.5 seconds and reuse the same ID and expected revision.
If recovery takes longer, check the room before retrying with the same ID.
Other commands can return 503 during recovery.

The browser adds `"signals":true` to its initial watch frame and sends
`{"typing":true}` or `{"typing":false}` on the same socket. It sends no draft
text. The server takes the actor and room from the watch and checks current
membership. A pause of 2.2 seconds, a cleared draft, blur or send stops
typing. The server also expires typing after three seconds without renewal.
The sender does not see their own indicator.

Bloodflow carries full per-server room state on `hb.presence.<room>` after a
change and every second. Each web server subscribes to active rooms. Above
64 active rooms it switches to `hb.presence.*` to fit the subscription cap.
The server sends changed state to members over WebSocket in a `presence`
frame. Its `core` field identifies the current Bloodflow port. These updates
never enter Bloodstream. They can arrive out of order relative to chat events.

After three seconds without a Bloodflow PONG the server switches nodes. Remote
state expires after four seconds without an update, including after a web
server crash. A vanished browser with an open socket can remain online for
45 seconds. The source ID is the web listener port. This assumes one host
with loopback listeners. Names and Bloodflow senders are unauthenticated.
