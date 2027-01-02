"""Opt-in 10M-stream experiment. Run from the workspace root on macOS/APFS."""
import argparse
import fcntl
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import time

import history

COUNT = 10_000_000
BLOCK = 4096
PAYLOAD = 1_000_000
F_PUNCHHOLE = 99  # Darwin sys/fcntl.h, fpunchhole_t


def space(gib):
    if shutil.disk_usage(".context").free < gib * 1024**3:
        raise RuntimeError(f"Need {gib} GiB free")


def extend(root, count):
    """Append the fixture's second phase, reclaiming whole zero pages."""
    log = Path(root, "bloodstone.log")
    with log.open("r+b", buffering=0) as fd, Path(root, "markers").open("rb") as markers:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        end = fd.seek(0, 2)
        for i in range(count // 1000 * 6):
            if i % 128 == 0:
                space(48)
            header = markers.read(32)
            magic, offset, first, size = struct.unpack_from("<4sQQI", header)
            if (magic, offset, first) != (b"BST1", end, count+i+1) or not PAYLOAD < size < PAYLOAD+256:
                raise RuntimeError("invalid fixture marker")
            metadata = markers.read(size-PAYLOAD)
            if len(metadata) != size-PAYLOAD or fd.write(header+metadata) != 32+len(metadata):
                raise RuntimeError("short marker")
            end += 32+size
            fd.truncate(end)
            start = (fd.tell()+BLOCK-1)//BLOCK*BLOCK
            fcntl.fcntl(fd, F_PUNCHHOLE, struct.pack("=IIqq", 0, 0, start, end//BLOCK*BLOCK-start))
            fd.seek(end)
        if markers.read(1):
            raise RuntimeError("unexpected extra markers")
        fcntl.fcntl(fd, fcntl.F_FULLFSYNC)


def show(log):
    stat = log.stat()
    print(f"bytes {stat.st_size} allocated {stat.st_blocks*512}", flush=True)
    return stat.st_size


def second_phase(root, lookup=False, maintenance=False):
    log = Path(root, "bloodstone.log")
    start = time.monotonic()
    extend(root, COUNT)
    print(f"extend {time.monotonic()-start:.3f}s", flush=True)
    size = show(log)
    if size < 100_000_000_000:
        raise RuntimeError("undersized log")
    history.run(root, "checkpoint")
    if maintenance:
        space(48)
        history.run(root, "catchup")
        if show(log) != size:
            raise RuntimeError("index changed history")
        for mode in ("maintenance", "tuned", "room", "overflow", "new-room"):
            space(48)
            history.run(root, mode)
            final = show(log)
            if final <= size:
                raise RuntimeError("no new transactions")
            verify = "maint-verify" if mode == "maintenance" else mode + "-verify"
            history.run(root, verify)
            if show(log) != final:
                raise RuntimeError("verification changed history")
            size = final
        show(Path(root, "bloodstone.pages"))
        return
    if lookup:
        space(48)
        history.run(root, "index")
        for name in ("bloodstone.pages", "bloodstone.idx"):
            print(name, flush=True)
            show(Path(root, name))
        history.run(root, "paired")
        history.run(root, "random")
        if show(log) != size:
            raise RuntimeError("index or lookup changed fixture")
        history.run(root, "auto")
        final = show(log)
        history.run(root, "auto-verify")
        if final <= size or show(log) != final:
            raise RuntimeError("unexpected verification length")
        return
    for _ in range(5):
        history.run(root, "fast")
    if show(log) != size:
        raise RuntimeError("recovery changed fixture")
    history.run(root, "scale-write")
    final = show(log)
    history.run(root, "scale-verify")
    if final <= size or show(log) != final:
        raise RuntimeError("unexpected verification length")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--maintenance", action="store_true", help="measure background maintenance and overflow")
    modes.add_argument("--lookup", action="store_true", help="measure aggregate reads and checkpoint pauses")
    args = parser.parse_args()
    if sys.platform != "darwin":
        sys.exit("This sparse fixture uses Darwin F_PUNCHHOLE")
    space(90)
    for name in ("stonefixture", "stonehistory"):
        subprocess.run([".context/.blood/bin/blood", "build", f"bloodstreamcli.{name}.main",
                        "--release", "-o", f".context/{name}"], check=True)
    history.COUNT = COUNT
    with tempfile.TemporaryDirectory(dir=".context") as root:
        start = time.monotonic()
        subprocess.run([".context/stonefixture", root, str(COUNT)], check=True)
        print(f"build {time.monotonic()-start:.3f}s", flush=True)
        log = Path(root, "bloodstone.log")
        dense = show(log)
        if not args.lookup and not args.maintenance:
            history.run(root, "dense")
        if show(log) != dense:
            raise RuntimeError("verification changed dense fixture")
        second_phase(root, args.lookup, args.maintenance)
