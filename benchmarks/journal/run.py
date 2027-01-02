"""Local macOS arm64 voter-journal experiment. All scratch data stays under .context."""
import csv
import itertools
import json
import math
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile

OUT = Path(__file__).resolve().parents[2] / ".context/journal"
LANGS = ("blood", "go", "rust")
CASES = [(192, 1, 96), (128, 8, 1024), (48, 32, 4096)]
LIMIT = 8 << 20


def encode(obj):
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode()


def batches(n, width, size):
    def item(i, j):
        msg = f'{{"sender":{i},"seq":{j},"text":"message {i}/{j} '
        return dict(subject=f"room.{(i+j)%37}.message",
                    payload=msg.ljust(size-2, "x") + '"}')
    return [[item(i, j) for j in range(width)] for i in range(n)]


def call(root, lang, mode, runs=1, *, fail=False, probe=None, timed=False, witness=None):
    if mode == "bin-verify":
        (root / "state").unlink(missing_ok=True)
    cmd = [OUT / lang, mode, root, str(runs)]
    if timed:
        cmd = ["/usr/bin/time", "-l", *cmd]
    opts = {}
    if probe is not None:
        with (root / "trace").open("wb") as fd:
            opts.update(pass_fds=(fd.fileno(),), env=dict(
                os.environ, DYLD_INSERT_LIBRARIES=str(OUT / "probe.dylib"),
                R3_TRACE_FD=str(fd.fileno()), R3_DELAY_US="0", **probe))
            p = subprocess.run(cmd, capture_output=True, **opts)
    else:
        p = subprocess.run(cmd, capture_output=True)
    if fail:
        assert p.returncode > 0 and not p.stdout, (cmd, p)
        if lang.startswith("blood"):
            assert p.returncode == 1 and b"blood failure:" in p.stderr, (cmd, p)
        return
    if p.returncode:
        raise RuntimeError((cmd, p.stderr[:500]))
    if timed:
        lines = p.stdout.splitlines()
        if witness is not None:
            assert int(lines.pop(0)) == witness * runs, (lang, mode, lines, witness)
        elapsed, samples = lines
        ns = json.loads(samples)
        rss = int(re.search(rb"(\d+)\s+maximum resident", p.stderr)[1])
        assert len(ns) == runs and min(ns) > 0
        assert int(elapsed) >= sum(ns)
        return ns, rss, int(elapsed)
    if mode == "bin-verify":
        return (root / "state").read_bytes(), int(p.stdout)
    if mode == "verify":
        state, tip = p.stdout.splitlines()
        return json.loads(state), int(tip)


def expected(snapshot, data):
    if not data:
        return snapshot, 0
    records = [dict(sequence=i+1, subject="r3.batch", payload=encode(b).decode())
               for i, b in enumerate(data[:-1])]
    return dict(snapshot, accepted=3, slot=len(data), value=data[-1], suffix=records), len(data)


def benchmark(root):
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow("case round position lang op bytes count ops_s p50_us p95_us p99_us rss_bytes".split())
    for case, spec in enumerate(CASES):
        data = batches(*spec)
        (root / "input").write_bytes(encode(data))
        reference = None
        for rep, order in enumerate(itertools.permutations(LANGS)):
            for position, lang in enumerate(order):
                call(root, "blood", "init")
                append = call(root, lang, "append", len(data), timed=True)
                read = call(root, lang, "replay", 100, timed=True)
                raw = (root / "r3.json").read_bytes()
                if reference is None:
                    reference = raw
                    size = struct.unpack_from("<Q", raw, 12)[0]
                    state = expected(json.loads(raw[28:28+size]), data)
                assert raw == reference
                assert call(root, lang, "verify") == state
                if lang != "blood":
                    assert call(root, "blood", "verify") == state
                for op, (ns, rss, elapsed) in zip(("append", "replay"), (append, read)):
                    ns.sort()
                    pct = [round(ns[math.ceil(len(ns)*q/100)-1]/1000, 3) for q in (50,95,99)]
                    writer.writerow([case, rep, position, lang, op, len(raw), len(ns),
                                     round(len(ns)*1e9/elapsed, 3), *pct, rss])
                sys.stdout.flush()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=OUT) as directory:
        benchmark(Path(directory))
