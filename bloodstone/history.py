"""Opt-in release benchmark. Run from the workspace root after setup and UI build."""
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

BINARY = ".context/stonehistory"
COUNT = 1_000_000


def percentiles(raw, precision=3):
    times = sorted(json.loads(raw))
    return " ".join(f"{times[math.ceil(p * len(times)) - 1] / 1e6:.{precision}f}" for p in (0.50, 0.99))


def report(line):
    fields = line.split()
    if fields[0] == "case":
        _, slow, writers, limit, elapsed, groups, syncs, samples = line.split(maxsplit=7)
        rate = len(json.loads(samples)) * 1e9 / int(elapsed)
        print(f"slow={slow} writers={writers} limit={limit} {rate:.1f}/s "
              f"p50/p99 ms {percentiles(samples)} max ms {max(json.loads(samples))/1e6:.3f} groups={groups} syncs={syncs}", flush=True)
    elif fields[0] == "sample":
        print("load p50/p99 ms", percentiles(line.split(maxsplit=2)[2]))
    elif fields[0] == "pauses":
        samples = line.split(maxsplit=1)[1]
        print(f"checkpoint pauses {len(json.loads(samples))} p50/p99 ms {percentiles(samples)} "
              f"max ms {max(json.loads(samples))/1e6:.3f}", flush=True)
    elif fields[0] == "read":
        _, kind, mode, samples = line.split(maxsplit=3)
        print(f"{kind} {mode} n={len(json.loads(samples))} p50/p99 ms {percentiles(samples, 6)}", flush=True)
    elif fields[0] in ("trial", "drain", "verified", "restored", "publications"):
        print(line.strip())
    else:
        print(fields[0], f"{int(fields[1]) / 1e9:.3f}s", flush=True)


def run(root, mode):
    print(mode, flush=True)
    with subprocess.Popen([BINARY, root, mode, str(COUNT)], stdout=subprocess.PIPE, text=True) as child:
        for line in child.stdout:
            report(line)
        _, status, usage = os.wait4(child.pid, 0)
        child.returncode = os.waitstatus_to_exitcode(status)
        if child.returncode:
            raise RuntimeError((mode, child.returncode))
        peak = usage.ru_maxrss / (1048576 if sys.platform == "darwin" else 1024)
        print(f"peak {peak:.2f} MiB", flush=True)


if __name__ == "__main__":
    if shutil.disk_usage(".context").free < 12 * 1024**3:
        sys.exit("Need 12 GiB free for the fixture and build")
    subprocess.run([".context/.blood/bin/blood", "build", "bloodstreamcli.stonehistory.main",
                    "--release", "-o", BINARY], check=True)
    with tempfile.TemporaryDirectory(dir=".context") as root:
        log = Path(root, "bloodstone.log")
        run(root, "build")
        size = log.stat().st_size
        print(f"bytes {size} allocated {log.stat().st_blocks * 512}")
        if size < 10_000_000_000:
            raise RuntimeError("undersized fixture")
        run(root, "initial")
        if log.stat().st_size != size:
            raise RuntimeError("verification changed the fixture")
        run(root, "bench")
        final = log.stat().st_size
        run(root, "open")
        run(root, "verify")
        if final <= size or log.stat().st_size != final:
            raise RuntimeError("unexpected log length")
        run(root, "sustain")
        extended = log.stat().st_size
        run(root, "extended")
        if extended <= final or log.stat().st_size != extended:
            raise RuntimeError("unexpected sustained run length")
