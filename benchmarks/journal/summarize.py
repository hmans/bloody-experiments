"""Audit the complete rotation and print per-process medians as Markdown."""
import csv
from statistics import median
import sys

from recovery import READERS, RUNS, cases

phases = "read_ns frame_ns decode_ns apply_ns encode_ns".split()


def summarize(rows):
    names = [name for name, _ in cases()]
    grouped = {}
    digests = {}
    for rep in range(len(READERS)):
        offset = rep % len(names)
        for name in names[offset:] + names[:offset]:
            for pos, reader in enumerate(READERS[rep:] + READERS[:rep]):
                row = next(rows)
                assert (row["case"], row["reader"], int(row["position"]), int(row["round"])) == (
                    name, reader, pos, rep)
                assert row["first"] == ("profile" if rep % 2 else "plain")
                assert int(row["runs"]) == RUNS
                file = (row["bytes"], row["sha256"])
                assert digests.setdefault(name, file) == file
                values = {k: float(v) for k, v in row.items()
                          if k not in ("case", "reader", "sha256", "first")}
                values["other"] = values["profile_ns"] - sum(values[k] for k in phases)
                assert values["other"] >= 0
                grouped.setdefault((name, reader), []).append(values)
    assert next(rows, None) is None
    assert digests["chat"][0] == digests["flat"][0]
    for name in names:
        print(f"\n### {name} ({int(digests[name][0]):,} bytes)\n")
        print("| Reader | Plain ms | Range | × Blood | First | p50 | Read | Frame | Decode | Apply | Encode | Other | Δ % | RSS MiB |")
        print("|---|" + "---:|" * 13)
        for reader in READERS:
            trials = grouped[name, reader]
            baseline = grouped[name, "blood"]

            def ms(key):
                return median(r[key] for r in trials) / RUNS / 1e6

            times = [r["plain_ns"] / RUNS / 1e6 for r in trials]
            ratio = median(r["plain_ns"]/b["plain_ns"] for r, b in zip(trials, baseline))
            delta = median(100*(r["profile_ns"]/r["plain_ns"]-1) for r in trials)
            cells = [reader, f"{median(times):.3f}", f"{min(times):.3f}–{max(times):.3f}",
                     f"{ratio:.2f}", *(f"{ms(k)*RUNS:.3f}" for k in ("first_ns", "p50_ns")),
                     *(f"{ms(k):.3f}" for k in [*phases, "other"]), f"{delta:+.1f}",
                     f"{median(r['rss'] for r in trials)/2**20:.1f}"]
            print("| " + " | ".join(cells) + " |")
    print("\n### Allocation diagnostics\n")
    print("| Case | Reader | Allocations | MiB in | Releases | MiB out | GC cycles/process |")
    print("|---|---|---:|---:|---:|---:|---:|")
    for name in names:
        for reader in READERS[:5]:
            trials = grouped[name, reader]
            counts = [median(r[k] for r in trials)/RUNS for k in ("allocs", "allocated", "frees", "freed")]
            gc = int(median(r["gc"] for r in trials)) if reader.startswith("go") else "—"
            print(f"| {name} | {reader} | {counts[0]:,.0f} | {counts[1]/2**20:.2f} | "
                  f"{counts[2]:,.0f} | {counts[3]/2**20:.2f} | {gc} |")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable Python assertions")
    summarize(csv.DictReader(sys.stdin))
