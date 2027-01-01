# Bloodflow, Bloodstream and BloodyChat

- [Bloodflow](docs/BLOODFLOW.md) routes live messages to interested subscribers.
  Run it [standalone](bloodflow/README.md) or on the Bloodstream port.
- [Bloodstream](bloodstream/README.md) stores and replays durable events.
  The combined server is `bin/bloodstream-server`.
- [BloodyChat](bloodychat/README.md) uses Bloodstream for chat history and
  Bloodflow for presence and typing. Run `bin/bloodychat` for the network app.

See [S3 tiering and recovery](docs/S3.md) for a complete three-disk wipe with live BloodyChat clients.

See [the R3 demo](docs/R3.md) for three replicas, two web servers and interactive leader failover.

## Setup

Use a POSIX shell, curl, Git, a C toolchain, Node.js 22.12+ with npm,
and Python 3.11+ with venv and pip. Tested on macOS arm64. Run from
the repository root. Setup installs Blood 0.0.30 under `.context`,
Moto in `.venv`, the locked UI dependencies in `bloodychat/ui` and
the Playwright Chromium headless shell. To use installed Google Chrome
instead, export `CHROME_CHANNEL=chrome` before setup and verification.

```sh
./setup.sh
./build.sh
```

The first build needs network access for the locked Blood packages.
It bundles the Svelte UI into both chat executables, checks and tests
the workspace and builds the standalone brokers and pipeline client.
Run the build before invoking Blood directly to generate the UI assets.

## Try two processes

Use the same base port in each terminal. Set `GEORDI_PORT` to change
the default of 21860. Stop the demos before running the tests.

Start Bloodstream first. Give it a new directory or a stopped embedded BloodyChat
directory. Keep the directory when you restart Bloodstream.

```sh
mkdir -p .context/bloodstream-data
./bin/bloodstream-server .context/bloodstream-data "$((${GEORDI_PORT:-21860} + 1))"
```

In a second terminal, start BloodyChat. Open the URL it prints. Omit
`web` to use the newline-delimited [chat API](bloodychat/README.md).

```sh
./bin/bloodychat web "127.0.0.1:$((${GEORDI_PORT:-21860} + 1))" "${GEORDI_PORT:-21860}"
```

In a third terminal, start a second BloodyChat with its own web port.
[Room presence and typing](bloodychat/README.md#room-activity) travel over
Bloodflow. Use [the R3 demo](docs/R3.md) to route them between different nodes.

```sh
./bin/bloodychat web "127.0.0.1:$((${GEORDI_PORT:-21860} + 1))" "$((${GEORDI_PORT:-21860} + 2))"
```

Open the two printed URLs in separate tabs. Enter different names, join the
same room and send a message from each tab.

All listeners bind to IPv4 loopback. **Any local process can read, write or
archive the stream.** There is no authentication or TLS. Use disposable data.
Stop each process with Ctrl-C.

## Ownership and recovery

Bloodstream locks the directory and owns one durable stream. It caches the full
history and last sequence per subject in memory. BloodyChat owns the typed
chat projection, embedded Svelte UI and WebSocket connections. It reads
history in pages after it subscribes and before it opens its web listener.
Each web instance drains subscription updates before commands and on the
100 ms WebSocket tick. Idle instances send no replay requests. A busy server
can take longer to catch up because replay runs on the request thread.
The optional TCP chat interface checks the head before each command instead.

Each write checks its room revision in Bloodstream. Unrelated rooms can advance
independently. After a successful commit or a conflict, the instance reads
through the returned stream head. It applies local and remote facts in order,
checks membership at each step and pushes updates to its own browsers.
Reads can briefly lag. A retry with the same actor, room, post ID and body
returns duplicate if the member's message already exists.

In R1, when the subscription breaks or a commit result is uncertain, BloodyChat
disconnects browsers, resubscribes and rebuilds from sequence 1. It never
resends an uncertain write. Keep the same Bloodstream directory and endpoint.
In [R3](docs/R3.md), BloodyChat keeps browsers connected and resumes from
the last applied sequence through any replica. It can repeat an R3 web
post after replay with the same ID and original room revision. Use the same cluster on
every restart. There is no stream identity check. Start Bloodstream first on
initial launch. A local storage or integrity failure can stop Bloodstream.

## Bloodstream TCP v1

Use one request per connection except for subscriptions and [R3 publishers](docs/R3.md#persistent-publishers).
Prefix each UTF-8 JSON request and reply
with its byte length as a big-endian unsigned 32-bit integer. The limit is
1 MiB. The server closes the connection on malformed framing. Valid replies
include v, status and head. Status can be ok, invalid, conflict or unavailable.

```json
{"v":1,"op":"info"}
{"v":1,"op":"subscribe"}
{"v":1,"op":"commit","filter":"room.lab.>","expected":0,"cursor":0,"batch":[{"subject":"room.lab.note","payload":"hello"}]}
{"v":1,"op":"replay","start":1}
{"v":1,"op":"archive"}
```

Use the raw example in a separate directory. BloodyChat expects encoded chat
facts. Commit compares expected to the last matching sequence (zero if none)
and optionally cursor to the stream head. All 1–128 records must match the
filter. Subjects and filters are limited to 256 bytes and payloads to 65536
bytes each. Success returns first and head for the atomic batch. Replay
starts at the inclusive sequence and returns up to 64 records per page.
Continue at the last returned sequence plus one. Pages can split batches.

A successful subscribe reply gives the current head and keeps the connection
open. For each later commit, Bloodstream pushes one unframed big-endian unsigned
64-bit head. No payloads travel on this connection. The client sends nothing
more. Use separate replay requests from the next missing sequence through
the announced head. Later pages can report a newer head. Wait for the next
hint before applying that suffix. Bloodstream accepts up to 32 subscribers. A
short or blocked write closes only that subscriber. On EOF discard partial
bytes, resubscribe and check the new head.

In R1, pass an optional bucket URL after the Bloodstream port to enable explicit archive
with an unsigned HTTP S3 emulator. Archive verifies remote objects before
eviction. Keep the same URL on restart. Archived segments require the bucket
at startup. An upload connection or HTTP failure returns unavailable and
leaves local data available for a retry. Requests run serially. A slow upload
can exceed BloodyChat's 2.5 second deadline and force replay. An idle client
can delay the queue by one second. See [storage](bloodstream/README.md) for the
separate empty-disk restore experiment.

## Verification

With ten consecutive ports free, run the build, storage and
chat tests, fault injection, Moto archive test and both Playwright modes.
The split test uses two web processes and pauses one across 70 posts, a
leave and a final post. It checks ordered delivery and membership isolation.

```sh
./verify.sh
```


Verification rebuilds the workspace and runs standalone, mesh, routing,
embedded and split chat, browser, failover, fault injection, S3, group
commit and pipeline tests. It uses disposable loopback services. The
mesh test deliberately triggers a storage I/O failure. Run additional
checks one at a time. For individual Python tests that import the
storage demo or compile a fault server, set the environment first.

```sh
export PATH="$PWD/.venv/bin:$PWD/.context/.blood/bin:$PATH"
export PYTHONPATH="$PWD"
python3 tests/mesh_test.py
python3 tests/overflow.py
```

See [benchmarks](benchmarks/README.md) for historical results and drivers.

## Continuous integration

[CI](.github/workflows/ci.yml) runs on pull requests and pushes to main
on a macOS 26 arm64 runner. It uses read-only repository access and
discards checkout credentials. Tests use loopback processes, temporary
data and Moto for S3. They need no secrets or external accounts.

The job runs setup, builds once and runs the same integration tests as
`./verify.sh`, including route overflow. This covers the UI build, Blood checks, lint, unit tests, all seven
executables and the integration tests above. Performance benchmarks and
optional prolonged outage tests are separate from CI.

CI runs six groups in parallel on a single runner. Each gets ten ports
starting at 21860, 21870, 21880, 21890, 21900 or 21910 and uses disposable data.
The default local `./verify.sh` runs the groups serially on ten ports.
CI caches the Blood toolchain and packages, Chromium, and npm and pip
downloads. Exact cache keys include the workflow, setup and dependency files.
Each run creates a fresh virtual environment and builds from source.

CI pins the actions, Node.js and Python in the workflow. Setup pins Blood
and uses the npm lockfile, including Playwright and its Chromium revision.
To reproduce the CI Python dependency set on macOS arm64, use the workflow's
Python version and a fresh virtual environment. Run from the repository root.

```sh
PIP_CONSTRAINT="$PWD/.github/ci-constraints.txt" ./setup.sh
./build.sh
ulimit -n 4096
./tests/integration.sh --parallel
```

When updating Moto, regenerate the constraints with
`.venv/bin/python -m pip freeze` after a clean setup on that runner platform.
