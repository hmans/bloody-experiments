"""Counterbalance implementations and formats. Run after build.sh --recovery."""
import csv
import hashlib
import json
import math
from pathlib import Path
import sys
import tempfile

from check import WRITERS
from oracle import journal, recovered
from recovery import cases
from run import OUT, call, encode

JSON = WRITERS + ("go-both", "rust-both")
ENTRIES = [(lang, binary) for binary in (False, True)
           for lang in (WRITERS if binary else JSON)]
RUNS = 32


def order(rep):
    # Williams design. Each ordered pair of distinct entries is adjacent once.
    n = len(ENTRIES)
    assert n % 2 == 0
    for pos in range(n):
        offset = (pos+1)//2 if pos % 2 else -pos//2
        yield ENTRIES[(rep+offset) % n]


def measure(root):
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(("case round position lang format op bytes sha256 count elapsed_ns "
                     "ops_s first_ns p50_ns p95_ns p99_ns rss_bytes samples_ns").split())
    files = []
    for case, data in cases():
        if case == "flat":
            continue
        directory = root / case
        directory.mkdir()
        (directory / "input").write_bytes(encode(data))
        fixtures = {}
        for binary in (False, True):
            raw = journal(data, binary)
            fixtures[binary] = (raw, hashlib.sha256(raw).hexdigest(), *recovered(data, binary))
        files.append((case, directory, len(data), fixtures))

    for rep in range(len(ENTRIES)):
        start = rep % len(files)
        for case, directory, count, fixtures in files[start:] + files[:start]:
            for pos, (lang, binary) in enumerate(order(rep)):
                fmt = "bin" if binary else "json"
                prefix = "bin-" if binary else ""
                path = directory / ("r3." + fmt)
                raw, digest, state, witness = fixtures[binary]
                # Same starting snapshot and full sync for each entrant.
                path.unlink(missing_ok=True)
                call(directory, "blood", prefix + "init")
                append = call(directory, lang, prefix + "append", count, timed=True)
                assert path.read_bytes() == raw, (case, rep, lang, fmt)
                replay = call(directory, lang, prefix + "measure", RUNS, timed=True, witness=witness)
                for reader in ((WRITERS if binary else JSON) if rep == 0 else (lang,)):
                    assert call(directory, reader, prefix + "verify") == state, (case, lang, reader)
                assert path.read_bytes() == raw
                for op, (ns, rss, elapsed) in zip(("append", "replay"), (append, replay)):
                    pct = [sorted(ns)[math.ceil(len(ns)*q/100)-1] for q in (50, 95, 99)]
                    writer.writerow([case, rep, pos, lang, fmt, op, len(raw), digest, len(ns),
                                     elapsed, round(len(ns)*1e9/elapsed, 3), ns[0], *pct, rss,
                                     json.dumps(ns, separators=(",", ":"))])
                sys.stdout.flush()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable Python assertions")
    with tempfile.TemporaryDirectory(dir=OUT) as directory:
        measure(Path(directory))
