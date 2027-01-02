"""Local supervisor only. Voters communicate over TCP and own separate files."""
import argparse
import json
import os
import socket
import struct
from pathlib import Path
import secrets
import signal
import sys
import subprocess
import time

base = Path(__file__).resolve().parents[1]
binary = base / "bin/bloodychat-node"
parser = argparse.ArgumentParser(description="Run one or three embedded BloodyChat nodes")
parser.add_argument("count", nargs="?", type=int, choices=[1, 3], default=1)
parser.add_argument("--data", type=Path)
parser.add_argument("--port", type=int, default=int(os.environ.get("GEORDI_PORT", 21860)))
mode = parser.add_mutually_exclusive_group()
mode.add_argument("--status", action="store_true", help="probe an existing three-node cluster")
mode.add_argument("--only", type=int, choices=range(3), help="restart one existing replica")
args = parser.parse_args()
inspect = args.status or args.only is not None
if inspect and args.count != 3:
    parser.error("--status and --only require a three-node cluster")
port = args.port
if port < 1 or port + (5 if args.count == 3 else 0) > 65535:
    parser.error("port range is invalid")
root = (args.data or base / ".context" / f"bloodychat-{args.count}").resolve()
if inspect and not (root / "cluster").is_file():
    parser.error("no existing cluster in this directory")
missing = []
for path in [root, *root.parents]:
    if path.exists():
        break
    missing.append(path)
for path in reversed(missing):
    path.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
print(f"Data in {root}", flush=True)
if args.count == 1:
    if (root / "cluster").exists():
        parser.error("use a separate directory for standalone")
    os.execv(binary, [str(binary), str(root), str(port)])

peers = ",".join(str(port + 3 + i) for i in range(3))
config = root / "cluster"
fresh = not config.exists()
if fresh:
    if any(root.iterdir()):
        parser.error("initialization requires an empty directory")
    with config.open("x") as f:
        f.write(f"{peers} {secrets.token_hex(16)}\n")
        f.flush()
        os.fsync(f.fileno())
saved, generation = config.read_text().split()
if saved != peers:
    parser.error(f"this group uses peer ports {saved}, restore the original --port")


def command(op, i):
    return [binary, op, root / str(i), str(port + i), str(i), peers, generation]


if args.status:
    group = f"BST-R3-1/{generation}/" + "/".join("127.0.0.1:" + p for p in peers.split(","))
    query = json.dumps(dict(group=group, op="status", from_id=0)).encode()
    for i in range(3):
        prefix = f"Replica {i} http://127.0.0.1:{port+i}/"
        try:
            with socket.create_connection(("127.0.0.1", port+3+i), timeout=1) as sock:
                sock.sendall(struct.pack(">I", len(query)) + query)
                with sock.makefile("rb") as stream:
                    size, = struct.unpack(">I", stream.read(4))
                    if not 0 < size < 4096:
                        raise ValueError()
                    state = json.loads(stream.read(size))
                    if state["group"] != group or state["from_id"] != i:
                        raise ValueError()
                    print(prefix, state["op"], "ballot", state["ballot"], "position", state["tip"]["position"])
        except (OSError, ValueError, KeyError, TypeError, struct.error):
            print(prefix, "unavailable")
    sys.exit(0)

if fresh:
    for i in range(3):
        subprocess.run(command("init", i), check=True)
for i in range(3):
    for name in ("bloodstone.vote", "bloodstone.log"):
        if not (root / str(i) / name).is_file():
            parser.error(f"missing voter {i} {name}, refusing to recreate a voter")

if args.only is not None:
    os.execv(binary, command("node", args.only))

children = []
signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
try:
    for i in range(3):
        child = subprocess.Popen(command("node", i))
        children.append(child)
        print(f"Replica {i} pid {child.pid} web {port+i} peer {port+3+i}", flush=True)
    while children:
        time.sleep(0.25)
        for child in list(children):
            if child.poll() is not None:
                children.remove(child)
                print(f"Replica pid {child.pid} stopped ({child.returncode})", flush=True)
    raise SystemExit(1)
except KeyboardInterrupt:
    pass
finally:
    for child in children:
        child.terminate()
    for child in children:
        child.wait()
