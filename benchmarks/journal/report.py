"""Check the rotation, file hashes, raw sample counts and statistics. Print Markdown."""
import csv
import hashlib
import itertools
import json
import math
from statistics import median
import sys

from compare import ENTRIES, RUNS, order
from oracle import journal
from recovery import cases


def audit(rows):
    fixtures = {}
    counts = {}
    for case, data in cases():
        if case == "flat":
            continue
        counts[case] = len(data)
        for binary in (False, True):
            raw = journal(data, binary)
            fixtures[case, binary] = (len(raw), hashlib.sha256(raw).hexdigest())
    groups = {}
    names = list(counts)
    pairs = []
    for rep in range(len(ENTRIES)):
        seq = list(order(rep))
        pairs.extend(zip(seq, seq[1:]))
        start = rep % len(names)
        for case in names[start:] + names[:start]:
            for pos, (lang, binary) in enumerate(seq):
                for op in ("append", "replay"):
                    r = next(rows)
                    fmt = "bin" if binary else "json"
                    assert (case, rep, pos, lang, fmt, op) == (
                        r["case"], int(r["round"]), int(r["position"]), r["lang"], r["format"], r["op"])
                    assert (int(r["bytes"]), r["sha256"]) == fixtures[case, binary]
                    ns = json.loads(r["samples_ns"])
                    n = counts[case] if op == "append" else RUNS
                    assert len(ns) == int(r["count"]) == n
                    assert ns[0] == int(r["first_ns"]) and min(ns) > 0
                    elapsed = int(r["elapsed_ns"])
                    assert elapsed >= sum(ns) and int(r["rss_bytes"]) > 0
                    assert round(n*1e9/elapsed, 3) == float(r["ops_s"])
                    for q in (50, 95, 99):
                        assert sorted(ns)[math.ceil(n*q/100)-1] == int(r[f"p{q}_ns"])
                    groups.setdefault((case, lang, binary, op), []).append(r)
    assert next(rows, None) is None
    assert sorted(pairs) == sorted(itertools.permutations(ENTRIES, 2))
    for group in groups.values():
        assert sorted(int(r["position"]) for r in group) == list(range(len(ENTRIES)))
    return counts, fixtures, groups


def table(rows):
    counts, fixtures, groups = audit(rows)
    for case, n in counts.items():
        size = [fixtures[case, b][0] for b in (False, True)]
        print(f"\n### {case} · {n} appends\n")
        print(f"JSON {size[0]:,} bytes, binary {size[1]:,} bytes ({1-size[1]/size[0]:.1%} smaller).\n")
        for op, unit in (("append", "batches"), ("replay", "files")):
            print(f"| {op.title()} | Format | {unit}/s | Min–max | First ms | p50 ms | p95 ms | Peak MiB |")
            print("|---|---|---:|---:|---:|---:|---:|---:|")
            for lang, binary in sorted(ENTRIES):
                group = groups[case, lang, binary, op]
                rates = [float(r["ops_s"]) for r in group]
                ms = [median(int(r[key+"_ns"]) for r in group)/1e6 for key in ("first", "p50", "p95")]
                rss = median(int(r["rss_bytes"]) for r in group)/2**20
                fmt = "Binary" if binary else "JSON"
                print(f"| {lang} | {fmt} | {median(rates):,.1f} | {min(rates):,.1f}–{max(rates):,.1f} | "
                      + "".join(f"{t:.3f} | " for t in ms) + f"{rss:.1f} |")
            print()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable Python assertions")
    table(csv.DictReader(sys.stdin))
