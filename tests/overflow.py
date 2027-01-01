"""Run after the other cluster tests."""
from mesh_test import dial, run, wait, stats, pub, msg, sub, read, barrier
import signal
import time

def overflow(c):
    c.leader(0)
    a,d,e=c.ports
    with dial(a) as p, dial(e) as slow, dial(e) as witness:
        barrier(slow,sub(b'bulk'))
        barrier(witness,sub(b'witness'))
        wait(p,3,2)
        c.nodes[e].send_signal(signal.SIGSTOP)
        try:
            t=time.monotonic()
            packet=pub(b'bulk',b'x'*65536)*8
            for i in range(64):
                barrier(p,packet)
                if stats(p,3)[0]==-1: break
            elapsed=time.monotonic()-t
            assert elapsed<2 and stats(p,3)[0]==-1
            print('Dropped after',round(elapsed,3),'seconds,', (i+1)/2,'MiB offered')
        finally:
            c.nodes[e].send_signal(signal.SIGCONT)
        slow.close()
        wait(p,3,1)
        barrier(p,pub(b'witness',b'after'))
        expected=msg(b'witness',b'after')
        assert read(witness,len(expected))==expected
        barrier(witness)
        print('Route resynchronized, live subscriber received one copy')
run(overflow)
