"""Run from the workspace root after setup and the UI build."""
import argparse
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile

parser = argparse.ArgumentParser()
parser.add_argument("--count", type=int, default=1024)
parser.add_argument("--trials", type=int, default=4)
args = parser.parse_args()
binary = ".context/stonebench"
subprocess.run([".context/.blood/bin/blood", "build", "bloodstreamcli.stonebench.main",
                "--release", "-o", binary], check=True)


def run(root, mode, n, width):
    with tempfile.TemporaryFile(dir=".context") as output:
        child = subprocess.Popen([binary, root, mode, str(n), str(width)], stdout=output)
        _, status, usage = os.wait4(child.pid, 0)
        child.returncode = os.waitstatus_to_exitcode(status)
        if child.returncode:
            raise RuntimeError((mode, child.returncode))
        output.seek(0)
        data = {k.decode(): json.loads(v) for k, v in (line.split(maxsplit=1) for line in output)}
        return data, usage.ru_maxrss / (1048576 if sys.platform == "darwin" else 1024)


def trial(width, n):
    with tempfile.TemporaryDirectory(dir=".context") as root:
        data, write = run(root, "write", n, width)
        log = Path(root, "bloodstone.log")
        size = log.stat().st_size
        reads, read = run(root, "verify", n, width)
        data.update(reads)
        peaks = []
        for _ in range(99):
            sample, peak = run(root, "open", n, width)
            data["reopen"].extend(sample["reopen"])
            peaks.append(peak)
        if log.stat().st_size != size:
            raise RuntimeError("verification changed log length")
        return data, (size, log.stat().st_blocks * 512, write, read, max(peaks))


def summarize(values):
    seq = sorted(values)
    return [1e9 / statistics.mean(seq)] + [seq[math.ceil(p * len(seq)) - 1] / 1000
                                          for p in (0.50, 0.95, 0.99)]


runs = {1: [], 2: []}
for width in runs:
    trial(width, 32)
for i in range(args.trials):
    for width in ((1, 2) if i % 2 == 0 else (2, 1)):
        data, stats = trial(width, args.count)
        runs[width].append((data, stats))
        print(f"trial {i+1} width {width} writes/s {summarize(data['write'])[0]:.1f}", flush=True)

for width, trials in runs.items():
    sizes, allocated, writes, reads, opens = zip(*(stats for _, stats in trials))
    print(f"width {width}, {args.count} transactions, {len(trials)} trials")
    print(f"bytes {max(sizes)} allocated {max(allocated)}, peak MiB write {max(writes):.2f}"
          f" verify {max(reads):.2f} reopen {max(opens):.2f}")
    print("operation   ops/s     p50 us     p95 us     p99 us")
    for op in trials[0][0]:
        rows = [summarize(data[op]) for data, _ in trials]
        print(f"{op:9}", *(f"{statistics.median(column):10.2f}" for column in zip(*rows)))
