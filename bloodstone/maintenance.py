"""Small opt-in POSIX lifecycle and interruption checks. Run at repo root."""
import fcntl
import os
import select
from pathlib import Path
import subprocess
import tempfile
import time

binary = ".context/maintenance"
subprocess.run([".context/.blood/bin/blood", "build", "bloodstreamcli.stonehistory.main",
                "--release", "-o", binary], check=True)

with tempfile.TemporaryDirectory(dir=".context") as directory:
    root = Path(directory)
    log = root / "bloodstone.log"
    idx = root / "bloodstone.idx"
    pages = root / "bloodstone.pages"

    def args(mode):
        return [binary, directory, mode, "2304"]

    def run(mode):
        subprocess.run(args(mode), timeout=30, check=True)

    run("grow")
    run("grow-verify")
    initial = log.read_bytes()
    run("abort")
    run("cancel")
    run("grow-verify")
    # Deny verified page staging and disposable checkpoint staging separately.
    if os.geteuid() != 0:
        root.chmod(0o555)
        try:
            with subprocess.Popen(args("deferred"), stdout=subprocess.PIPE, bufsize=0) as child:
                try:
                    output = b""
                    deadline = time.monotonic() + 10
                    while b"deferred\n" not in output:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0 or not select.select([child.stdout], [], [], remaining)[0]:
                            raise TimeoutError("no deferred checkpoint report")
                        chunk = os.read(child.stdout.fileno(), 1024)
                        if not chunk:
                            raise RuntimeError("child exited before deferral")
                        output += chunk
                    root.chmod(0o700)
                    (root / "resume").touch()
                    assert child.wait(timeout=10) == 0
                finally:
                    if child.poll() is None:
                        child.kill()
        finally:
            root.chmod(0o700)
    else:
        print("Skipping permission fault as root")
    run("catchup")
    pages.unlink()
    stage = Path(str(pages) + ".next")
    stage.mkdir()
    (stage / "occupied").touch()
    run("fault")
    (stage / "occupied").unlink()
    stage.rmdir()
    run("cancel-build")
    run("grow-verify")

    # Force real rebuilds and terminate before either rename. Never
    # access the directory through a second store while it is locked.
    for path in [pages, idx]:
        if path == pages:
            pages.unlink()
        stage = Path(str(path) + ".next")
        with subprocess.Popen(args("catchup")) as child:
            deadline = time.monotonic() + 10
            while not stage.exists() and child.poll() is None and time.monotonic() < deadline:
                time.sleep(0.0002)
            try:
                assert stage.exists()
                with log.open("rb") as fd:
                    try:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        pass
                    else:
                        raise AssertionError("lost journal lock while staging")
            finally:
                child.kill()
                assert child.wait() < 0
        assert stage.exists()
        run("grow-verify")
        run("catchup")
        run("grow-verify")
    assert log.read_bytes() == initial
    print("verified growth, denial, stop, restart, exclusive staging and process kills")
