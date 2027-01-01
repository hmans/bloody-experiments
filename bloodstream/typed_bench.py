"""Measure identical durable typed writes with 1 or 16 events per commit."""
from pathlib import Path
from statistics import median
import subprocess
import tempfile
from time import perf_counter

here = Path(__file__).resolve().parent
samples = {"one": [], "grouped": []}
for n in range(5):
    runs = []
    for mode in (list(samples) if n % 2 == 0 else list(reversed(samples))):
        with tempfile.TemporaryDirectory(dir=here.parent / ".context") as root:
            def cli(action):
                return subprocess.check_output([here / "bloodstream", action, root, "unused"], timeout=45)
            start = perf_counter()
            cli(mode)
            samples[mode].append(round(1000 * (perf_counter()-start), 2))
            replay = cli("read")
            assert len(replay.splitlines()) == 258
            runs.append(replay)
    assert runs[0] == runs[1]
for mode, ms in samples.items():
    print(mode, "median ms", median(ms), ms)
