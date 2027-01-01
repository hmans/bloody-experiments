"""Run the same Bloodflow cases on the single-port Bloodstream server."""
import sys, tempfile, subprocess, time, socket
from pathlib import Path
from contextlib import contextmanager
HERE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(HERE/'bloodflow'))
import bench as b
import test as checks

@contextmanager
def combined():
    with tempfile.TemporaryDirectory(dir=HERE/'.context') as root:
        with subprocess.Popen([HERE/'bin/bloodstream-server',root,str(b.PORT)],stdout=subprocess.PIPE) as proc:
            try:
                assert b'Bloodstream ready' in proc.stdout.readline()
                yield proc
            finally:
                proc.terminate()
                proc.wait()

if __name__=='__main__':
    with combined():
        if '--bench' in sys.argv:
            b.throughput(128,1)
        else:
            for fn in (checks.delivery,checks.cache_edits,checks.requests,checks.groups,checks.concurrent,checks.malformed,checks.stalled,checks.limits):
                fn()
                print(fn.__name__,'passed')
