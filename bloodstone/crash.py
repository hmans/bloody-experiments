"""Local POSIX checks for the real file lock and process death during append."""
import fcntl
from pathlib import Path
import subprocess
import tempfile
import time

binary = ".context/stone"
subprocess.run([".context/.blood/bin/blood", "build", "bloodstreamcli.stone.main",
                "--release", "-o", binary], check=True)


def demo(root):
    return subprocess.run([binary, root], check=True, capture_output=True).stdout


def inspect(root):
    return subprocess.run([binary, root, "inspect"], check=True, capture_output=True).stdout


with tempfile.TemporaryDirectory(dir=".context") as directory:
    root = Path(directory)
    log = root / "bloodstone.log"
    expected = demo(root)
    complete = log.read_bytes()
    first = 32 + int.from_bytes(complete[20:24], "little")
    assert first < len(complete)
    with log.open("rb") as fd:
        fcntl.flock(fd, fcntl.LOCK_EX)
        assert subprocess.run([binary, root], capture_output=True, timeout=5).returncode != 0
    assert demo(root) == expected
    for cut in range(first, len(complete)):
        log.write_bytes(complete[:cut])
        assert inspect(root) == b"1 0\n" and log.read_bytes() == complete[:first]
        assert demo(root) == expected and log.read_bytes() == complete
    killed = 0
    for i in range(24):
        log.unlink()
        with subprocess.Popen([binary, root], stdout=subprocess.PIPE) as child:
            assert child.stdout.readline() == b"Created at 1\n"
            while child.poll() is None:
                if log.exists() and log.stat().st_size >= (first if i % 2 else len(complete)):
                    child.kill()
                    break
                time.sleep(0.0002)
            killed += child.wait() < 0
        state = inspect(root)
        assert state in (b"1 0\n", b"2 1\n")
        assert log.read_bytes() == (complete[:first] if state == b"1 0\n" else complete)
        assert demo(root) == expected and log.read_bytes() == complete
    assert killed
    print(f"lock, {len(complete)-first} torn tails, {killed} process kills passed")

# Kill the release fixture builder while it appends groups of 64 BST1
# frames. Count complete frames independently, then check every record
# and verify that open removes only an incomplete suffix.
history = ".context/crash-history"
subprocess.run([".context/.blood/bin/blood", "build", "bloodstreamcli.stonehistory.main",
                "--release", "-o", history], check=True)
with tempfile.TemporaryDirectory(dir=".context") as directory:
    log = Path(directory, "bloodstone.log")
    with subprocess.Popen([history, directory, "build", "8192"], stdout=subprocess.PIPE) as child:
        while child.poll() is None:
            if log.exists() and log.stat().st_size >= 10_000_000:
                child.kill()
                break
            time.sleep(0.0002)
        assert child.wait() < 0
    size = log.stat().st_size
    count = end = 0
    with log.open("rb") as fd:
        while end + 32 <= size:
            fd.seek(end)
            header = fd.read(32)
            assert header[:4] == b"BST1"
            next_end = end + 32 + int.from_bytes(header[20:24], "little")
            if next_end > size:
                break
            count += 1
            end = next_end
    subprocess.run([history, directory, "initial", str(count)], check=True, capture_output=True)
    assert log.stat().st_size == end
    print(f"group append kill recovered {count} complete transactions")
