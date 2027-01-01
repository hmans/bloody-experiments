"""Fresh processes, five independent streams, end-to-end wall time in ms."""
from collections import defaultdict
from statistics import median
from time import perf_counter_ns
from demo import HERE, PORT, URL, BUCKET, setup, ThreadedMotoServer
import subprocess
import tempfile
from pathlib import Path
import sys

binary = HERE / (sys.argv[1] if len(sys.argv) > 1 else 'bloodstream')
samples = defaultdict(list)

def trial(base, i):
    root = base / "data"
    root.mkdir()
    def run(label, cmd):
        start = perf_counter_ns()
        out = subprocess.check_output([binary, cmd, root, f'{URL}/{BUCKET}/run{i}'], timeout=30)
        samples[label].append((perf_counter_ns()-start)/1e6)
        return out.splitlines()[:-1]
    run("append", "bench")
    samples['segment bytes'].append(sum(p.stat().st_size for p in root.glob('*.seg')))
    expected = run("hot", "read")
    assert len(expected) == 257
    run("archive", "archive")
    assert run("cold", "read") == expected
    assert run("filtered", "filtered") == [r for r in expected if b'evt.red.' in r]
    if binary.name != 'baseline':
        root = base / "empty"
        root.mkdir()
        run("restore", "restore")
        assert run("restored read", "read") == expected

server = ThreadedMotoServer(ip_address="127.0.0.1", port=PORT, verbose=False)
server.start()
try:
    setup()
    for i in range(5):
        with tempfile.TemporaryDirectory(dir=HERE.parent / ".context") as tmp:
            trial(Path(tmp), i)
    for k, v in samples.items():
        print(f'{k:16} {median(v):9.2f}', [round(x,2) for x in v])
finally:
    server.stop()
