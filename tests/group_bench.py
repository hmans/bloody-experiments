"""Closed-loop publishers, one connection and one 128-byte event per commit."""
import math
import statistics
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
import r3_test as t


def measure(c, count, rounds):
    leader = c.leader(0)
    if "--degraded" in sys.argv:
        c.stop(next(p for p in c.nodes if p != leader))
    barrier = threading.Barrier(count + 1)

    def publish(i):
        subject = f'bench.p{i}'
        prev = 0
        samples = []
        barrier.wait()
        for j in range(rounds):
            payload = f'{i}/{j}'.ljust(128, '.')
            start = time.perf_counter()
            ack = t.rpc(leader, 'commit', filter=subject, expected=prev,
                        batch=[dict(subject=subject, payload=payload)])
            samples.append((time.perf_counter() - start) * 1000)
            assert ack['status'] == 'ok' and ack['first'] == ack['head'] > prev, ack
            prev = ack['head']
        return samples

    with ThreadPoolExecutor(count) as pool:
        jobs = [pool.submit(publish, i) for i in range(count)]
        start = time.perf_counter()
        barrier.wait()
        times = sorted(x for job in jobs for x in job.result())
        duration = time.perf_counter() - start
    n = count * rounds
    assert c.leader(n) == leader
    slots = t.rpc(leader, 'status')['slot'] - 1
    seen = [0] * count
    cursor = 0
    while cursor < n:
        page = t.rpc(leader, 'replay', start=cursor+1)['records']
        assert page
        for record in page:
            i = int(record['subject'].split('.p')[1])
            cursor += 1
            assert record['sequence'] == cursor and record['payload'] == f'{i}/{seen[i]}'.ljust(128, '.')
            seen[i] += 1
    assert seen == [rounds] * count
    print(f'{count:3} {n:6} {n/duration:8.1f} {n/slots:6.2f} {statistics.median(times):7.2f} '
          f'{times[math.ceil(.95*n)-1]:7.2f} {times[math.ceil(.99*n)-1]:7.2f} {max(times):7.2f}', flush=True)


if __name__ == '__main__':
    print('pub events      ops/s  group     p50     p95     p99     max')
    for count in ([int(x) for x in sys.argv if x.isdigit()] or [1, 4, 16, 32, 64, 128]):
        rounds = max(256 // count, 1 if '--short' in sys.argv else 128)
        t.run(lambda c: measure(c, count, rounds))
