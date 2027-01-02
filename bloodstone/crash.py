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
